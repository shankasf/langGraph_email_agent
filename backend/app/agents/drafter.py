from __future__ import annotations

import logging

from langchain_openai import ChatOpenAI
from langgraph.types import Command
from pydantic import BaseModel, Field

from ..config import get_settings
from ..gmail.client import thread_has_outgoing_from_me
from ..memory.store import get_user_prefs, has_replied_to_thread
from .state import EmailAgentState

logger = logging.getLogger(__name__)


class _DraftSchema(BaseModel):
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


_llm = None


def _get_llm():
    global _llm
    if _llm is None:
        s = get_settings()
        _llm = ChatOpenAI(model=s.openai_draft_model, temperature=0.4).with_structured_output(_DraftSchema)
    return _llm


def _already_replied(thread_id: str) -> bool:
    if not thread_id:
        return False
    try:
        if has_replied_to_thread(thread_id):
            return True
    except Exception as e:  # store outages shouldn't block drafting
        logger.warning("drafter: store check failed: %s", e)
    try:
        return thread_has_outgoing_from_me(thread_id)
    except Exception as e:
        logger.warning("drafter: gmail thread check failed: %s", e)
        return False


def drafter_node(state: EmailAgentState) -> Command:
    thread_id = state.get("thread_id", "")
    if _already_replied(thread_id):
        logger.info("drafter: skipping, already replied thread_id=%s", thread_id)
        return Command(
            update={"status": "skipped", "skip_reason": "already replied to thread"},
            goto="__end__",
        )

    prefs = get_user_prefs() or {}
    tone_pref = prefs.get("tone") or "professional-warm"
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
        f"--- end ---\n\n"
        f"Draft the reply now."
    )

    result: _DraftSchema = _get_llm().invoke(
        [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": user_prompt}]
    )
    draft = result.model_dump()
    if not draft["subject"].lower().startswith("re:"):
        draft["subject"] = f"Re: {state.get('subject', '').strip()}"

    logger.info("drafter: produced draft email_id=%s tone=%s", state.get("email_id"), draft["tone"])
    return Command(update={"draft": draft, "status": "drafted"}, goto="supervisor")
