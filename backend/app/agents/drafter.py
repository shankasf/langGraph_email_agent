from __future__ import annotations
# PEP 563 — lazy annotations.

import logging
# Logger for drafter lifecycle events (skip / produce).

from langchain_openai import ChatOpenAI
# Same OpenAI wrapper used elsewhere in this package.
from langgraph.types import Command
# `Command` = atomic state-update + routing return type for nodes.
from pydantic import BaseModel, Field
# Pydantic v2 BaseModel + Field for structured-output schema.

from ..config import get_settings
from ..gmail.client import thread_has_outgoing_from_me
# Inter-package import — checks Gmail itself for an outgoing reply on this
# thread (defensive in case the local Store is stale).
from ..memory.store import get_user_prefs, has_replied_to_thread
# Long-term memory accessors: user preferences (tone/signature) and the
# "already replied" record we wrote after sending.
from .state import EmailAgentState

logger = logging.getLogger(__name__)


class _DraftSchema(BaseModel):
    # Structured-output schema. Plain text only — explicitly disallow
    # markdown/HTML so we don't have to scrub it later.
    subject: str = Field(description="Reply subject, prefixed with 'Re: ' when appropriate.")
    body: str = Field(description="Plain-text reply body. No markdown, no HTML.")
    tone: str = Field(description="Short tag like 'professional-warm' or 'concise-formal'.")
    rationale: str = Field(description="One sentence describing what the draft accomplishes.")


_SYSTEM = """You are an expert email assistant drafting a reply on behalf of the user.

Rules:
- Address the sender's actual ask. Do not invent facts not present in the email.
- Match the sender's register (formal stays formal; casual stays casual).
- Be concise. No filler ("I hope this email finds you well"). No excessive apologies.
- Plain text only. No markdown. No emoji unless the original used them.
- If the sender asked specific questions, answer or acknowledge each one.
- If information is missing to give a real answer, ask one focused clarifying question.
- End with the user's signature if provided.

Return structured fields only."""
# System prompt: hard rules first, then defaults, ending with the
# "structured fields only" hint to keep the model on the schema.


_llm = None
# Lazy singleton.


def _get_llm():
    global _llm
    if _llm is None:
        s = get_settings()
        _llm = ChatOpenAI(model=s.openai_draft_model, temperature=0.4).with_structured_output(_DraftSchema)
        # `temperature=0.4` is a deliberate middle ground: low enough to be
        # consistent, high enough that two reruns produce subtly different
        # phrasings rather than identical text.
    return _llm


def _already_replied(thread_id: str) -> bool:
    # Two-source check: Store first (cheap, local), Gmail second (truth,
    # but a network round-trip). Skipping double-replies is critical UX.
    if not thread_id:
        return False
        # Defensive guard — drafter shouldn't run without a thread, but if
        # it does, treat as "not replied" and let the rest of the graph
        # complete and surface the failure.
    try:
        if has_replied_to_thread(thread_id):
            return True
    except Exception as e:  # store outages shouldn't block drafting
        logger.warning("drafter: store check failed: %s", e)
        # Fall through to Gmail check.
    try:
        return thread_has_outgoing_from_me(thread_id)
    except Exception as e:
        logger.warning("drafter: gmail thread check failed: %s", e)
        return False
        # Both checks failed — bias toward drafting; human still approves.


def drafter_node(state: EmailAgentState) -> Command:
    # LangGraph node — returns a Command with state update + next node.
    thread_id = state.get("thread_id", "")
    if _already_replied(thread_id):
        logger.info("drafter: skipping, already replied thread_id=%s", thread_id)
        return Command(
            update={"status": "skipped", "skip_reason": "already replied to thread"},
            goto="__end__",
            # Special LangGraph node name meaning "terminate the run".
        )

    prefs = get_user_prefs() or {}
    # `or {}` — `get_user_prefs` may return None when no record exists yet.
    tone_pref = prefs.get("tone") or "professional-warm"
    # Default tone if user never set one.
    signature = prefs.get("signature") or ""

    triage = state.get("triage") or {}
    user_prompt = (
        f"Preferred tone: {tone_pref}\n"
        f"Signature to append (verbatim, if non-empty):\n{signature}\n\n"
        f"--- Original email ---\n"
        f"From: {state.get('from_addr', '')}\n"
        f"Subject: {state.get('subject', '')}\n"
        f"Priority: {triage.get('priority', 'Normal')} ({triage.get('reason', '')})\n\n"
        f"{(state.get('body') or '')[:6000]}\n"
        # 6k char cap — more than triage needs (a draft uses fuller
        # context) but still bounded for cost.
        f"--- end ---\n\n"
        f"Draft the reply now."
    )

    result: _DraftSchema = _get_llm().invoke(
        [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": user_prompt}]
    )
    draft = result.model_dump()
    if not draft["subject"].lower().startswith("re:"):
        draft["subject"] = f"Re: {state.get('subject', '').strip()}"
        # Belt-and-suspenders: the prompt requests Re: prefix, but the LLM
        # sometimes forgets. We normalize here so downstream code can rely on it.

    logger.info("drafter: produced draft email_id=%s tone=%s", state.get("email_id"), draft["tone"])
    return Command(update={"draft": draft, "status": "drafted"}, goto="supervisor")
    # Hand control back to the supervisor — it decides whether to route to
    # critic (next stop) or end the run.
