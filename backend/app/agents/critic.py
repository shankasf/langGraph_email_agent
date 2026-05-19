from __future__ import annotations
# PEP 563 lazy annotations.

import logging

from langchain_openai import ChatOpenAI
# Same OpenAI wrapper used elsewhere.
from langgraph.types import Command
# Node return type — atomic update + routing.
from pydantic import BaseModel, Field
# Pydantic v2 schema model + field metadata.

from ..config import get_settings
from .state import EmailAgentState

logger = logging.getLogger(__name__)


class _CriticSchema(BaseModel):
    # Schema the LLM must populate. Private (`_`) — only used inside this module.
    score: float = Field(ge=0.0, le=1.0, description="Overall quality, 0..1.")
    # `ge`/`le` enforces the bound at parse time — protects against the LLM
    # returning 1.5 or -0.3.
    issues: list[str] = Field(default_factory=list, description="Empty if the draft is clean.")
    # `default_factory=list` is the safe way to default to an empty list —
    # using `default=[]` would share the same list across all instances
    # (classic mutable-default pitfall).
    approved_by_critic: bool = Field(
        description="True iff score >= 0.75 and no critical issues."
    )


_SYSTEM = """You are a strict reviewer of email drafts.

Evaluate the draft against the original email for:
- Tone match (does it match the sender's register and the requested tone?)
- Factual grounding (no claims, dates, numbers, names, or commitments that are not supported by the original email or absent context)
- Coverage (does it address every question/ask the sender raised?)
- Professionalism and clarity (no rambling, no awkward phrasing, no unintended rudeness)

Be ruthless about hallucinations — flag any specific commitment, time, dollar amount, or named entity that the draft introduces without basis. Minor stylistic preferences are NOT issues.

Score 0..1. Set approved_by_critic = true only if score >= 0.75 AND there are no critical (factual or coverage) issues."""
# Triple-quoted system prompt biased toward catching hallucinations —
# the most dangerous failure mode for an email assistant.


_llm = None
# Lazy singleton holder.


def _get_llm():
    global _llm
    if _llm is None:
        s = get_settings()
        _llm = ChatOpenAI(model=s.openai_model, temperature=0).with_structured_output(_CriticSchema)
        # `temperature=0` for repeatable critique decisions.
    return _llm


def critic_node(state: EmailAgentState) -> Command:
    # Node: scores the existing draft against the original email.
    draft = state.get("draft") or {}
    # `or {}` — defensive: the supervisor should never route here without a
    # draft, but if it did, we'd still want a clean failure rather than a
    # NoneType crash.
    user_prompt = (
        f"--- Original email ---\n"
        f"From: {state.get('from_addr', '')}\n"
        f"Subject: {state.get('subject', '')}\n\n"
        f"{(state.get('body') or '')[:6000]}\n"
        # 6k cap matches drafter — keeps prompts comparable in cost.
        f"--- Draft reply ---\n"
        f"Subject: {draft.get('subject', '')}\n\n"
        f"{draft.get('body', '')}\n"
        f"--- end ---\n\n"
        f"Review the draft."
    )
    result: _CriticSchema = _get_llm().invoke(
        [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": user_prompt}]
    )
    critic = result.model_dump()
    # Hard-enforce the approval rule even if the LLM disagrees with itself.
    critic["approved_by_critic"] = bool(critic["score"] >= 0.75 and not critic["issues"])
    # Belt-and-suspenders: we re-derive the bool locally instead of trusting
    # the LLM. Even with a strict prompt the model sometimes flips this.
    # `not critic["issues"]` — empty list is falsy; any issue → no approval.
    logger.info(
        "critic: email_id=%s score=%.2f approved=%s issues=%d",
        # `%.2f` formats the score to 2 decimal places in the log.
        state.get("email_id"),
        critic["score"],
        critic["approved_by_critic"],
        len(critic["issues"]),
    )
    return Command(update={"critic": critic}, goto="supervisor")
    # Hand back to the supervisor which decides: approved → human;
    # not approved + retries left → drafter again; else → end.
