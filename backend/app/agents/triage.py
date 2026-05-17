from __future__ import annotations

import logging
from typing import Literal

from langchain_openai import ChatOpenAI
from langgraph.types import Command
from pydantic import BaseModel, Field

from ..config import get_settings
from .state import EmailAgentState

logger = logging.getLogger(__name__)

Category = Literal["work", "personal", "promo", "notification", "transactional", "other"]
Priority = Literal["Urgent", "High", "Normal", "Low"]


class _TriageSchema(BaseModel):
    category: Category
    priority: Priority
    needs_reply: bool
    reason: str = Field(description="One short sentence justifying the priority.")
    confidence: float = Field(ge=0.0, le=1.0)


_SYSTEM = """You are an email triage classifier.

Classify the email and assign a priority. Be strict about needs_reply:
- TRUE only when the sender expects a direct response (a question, an ask, a request, an invitation needing RSVP).
- FALSE for newsletters, marketing/promotional content, automated notifications, receipts, shipping updates, and bulk announcements — even if they say "reply" or include CTA buttons.

Priority guide:
- Urgent: needs a reply today (deadline today, time-sensitive blocker, customer escalation).
- High: needs a reply within 24h (important but not same-day-critical).
- Normal: this week is fine.
- Low: FYI, optional, easily ignored.

Output the structured fields. Keep `reason` to one short sentence."""


_llm = None


def _get_llm():
    global _llm
    if _llm is None:
        s = get_settings()
        _llm = ChatOpenAI(model=s.openai_model, temperature=0).with_structured_output(_TriageSchema)
    return _llm


def triage_node(state: EmailAgentState) -> Command:
    user_prompt = (
        f"From: {state.get('from_addr', '')}\n"
        f"Subject: {state.get('subject', '')}\n\n"
        f"{(state.get('body') or '')[:4000]}"
    )
    result: _TriageSchema = _get_llm().invoke(
        [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": user_prompt}]
    )
    triage = result.model_dump()
    logger.info(
        "triage: email_id=%s priority=%s needs_reply=%s",
        state.get("email_id"),
        triage["priority"],
        triage["needs_reply"],
    )
    return Command(update={"triage": triage, "status": "triaged"}, goto="supervisor")
