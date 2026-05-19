from __future__ import annotations
# PEP 563 — lazy annotations.

import logging
# Standard logging for emitting per-email triage results.
from typing import Literal
# `Literal` constrains a value to a closed set of strings. Used here to
# declare the enum-like Category/Priority shapes the LLM must produce.

from langchain_openai import ChatOpenAI
# `ChatOpenAI` is the LangChain wrapper around OpenAI's chat completions
# endpoint. We use `.with_structured_output(...)` below to get back a typed
# Pydantic object instead of free-form text.
from langgraph.types import Command
# `Command` is LangGraph's way for a node to *atomically* update state and
# choose the next node — returning it instead of plain dict is what makes
# this a router-aware node.
from pydantic import BaseModel, Field
# `BaseModel` is the v2 base class; `Field` attaches validation metadata
# such as ge/le bounds on the confidence score.

from ..config import get_settings
from .state import EmailAgentState
# Sibling-module import for the typed state — keeps the function signature
# self-documenting.

logger = logging.getLogger(__name__)

Category = Literal["work", "personal", "promo", "notification", "transactional", "other"]
# Closed set of categories. Anything outside this raises a Pydantic
# validation error at parse time, so the LLM can't quietly invent new ones.
Priority = Literal["Urgent", "High", "Normal", "Low"]
# Same idea for priorities — mirrors the dashboard's index buckets.


class _TriageSchema(BaseModel):
    # Pydantic model used as the LLM's structured-output schema. Leading
    # underscore: private to this module — callers go through `triage_node`.
    category: Category
    # Field types use the Literal aliases above so OpenAI's structured-output
    # validation enforces them server-side.
    priority: Priority
    needs_reply: bool
    reason: str = Field(description="One short sentence justifying the priority.")
    # `description` is passed through to the JSON schema OpenAI sees, so it
    # acts as inline guidance for the model.
    confidence: float = Field(ge=0.0, le=1.0)
    # `ge`/`le` are inclusive bounds — Pydantic rejects values outside.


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
# Module-level system prompt. Triple-quoted string with detailed rules so
# the model has tight definitions; reducing prompt entropy improves
# consistency across runs.


_llm = None
# Module-level lazy-singleton holder for the configured LLM. None until
# first call.


def _get_llm():
    global _llm
    # Allow rebinding the module global.
    if _llm is None:
        s = get_settings()
        _llm = ChatOpenAI(model=s.openai_model, temperature=0).with_structured_output(_TriageSchema)
        # `temperature=0` for determinism in classification.
        # `.with_structured_output(_TriageSchema)` returns a runnable that
        # parses the LLM's JSON response into a `_TriageSchema` Pydantic
        # instance — failures propagate as validation errors.
    return _llm


def triage_node(state: EmailAgentState) -> Command:
    # LangGraph node signature: takes the state dict, returns a Command
    # describing the state update + the next node to route to.
    user_prompt = (
        f"From: {state.get('from_addr', '')}\n"
        # `state.get(key, default)` is safe — node may run before some keys
        # are populated.
        f"Subject: {state.get('subject', '')}\n\n"
        f"{(state.get('body') or '')[:4000]}"
        # Truncate the body to 4k chars: keeps prompt small/cheap, and
        # triage doesn't need the whole message to classify it.
    )
    result: _TriageSchema = _get_llm().invoke(
        [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": user_prompt}]
    )
    # Type annotation on `result` documents the intent — the runnable
    # actually returns this exact type because of `with_structured_output`.
    triage = result.model_dump()
    # `.model_dump()` is Pydantic v2's `dict()` replacement; emits a
    # serializable dict matching the schema.
    logger.info(
        "triage: email_id=%s priority=%s needs_reply=%s",
        # Lazy formatting — args are interpolated only if INFO is enabled.
        state.get("email_id"),
        triage["priority"],
        triage["needs_reply"],
    )
    return Command(update={"triage": triage, "status": "triaged"}, goto="supervisor")
    # `Command(update=..., goto=...)`: LangGraph applies the update dict to
    # state via the registered reducers, then jumps to the named node.
