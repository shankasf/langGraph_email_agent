from __future__ import annotations

import logging
from typing import Literal

from langgraph.types import Command

from .state import EmailAgentState

logger = logging.getLogger(__name__)

_MAX_CRITIC_ATTEMPTS = 2

SupervisorTarget = Literal["triage", "drafter", "critic", "human", "__end__"]


def supervisor_node(state: EmailAgentState) -> Command[SupervisorTarget]:
    triage = state.get("triage")
    draft = state.get("draft")
    critic = state.get("critic")
    sent_message_id = state.get("sent_message_id")

    if not triage:
        return Command(goto="triage")

    if not triage.get("needs_reply", False):
        logger.info("supervisor: skipping email_id=%s (needs_reply=False)", state.get("email_id"))
        return Command(
            update={"status": "skipped", "skip_reason": "triage: no reply expected"},
            goto="__end__",
        )

    if not draft:
        return Command(goto="drafter")

    if not critic:
        return Command(goto="critic")

    approved = bool(critic.get("approved_by_critic"))
    attempts = int(state.get("critic_attempts", 0) or 0)

    if approved and not sent_message_id:
        return Command(goto="human")

    if not approved and attempts < _MAX_CRITIC_ATTEMPTS:
        logger.info(
            "supervisor: critic rejected (attempt %s), looping to drafter for email_id=%s",
            attempts + 1,
            state.get("email_id"),
        )
        return Command(
            update={
                "critic_attempts": attempts + 1,
                # Drop the existing draft so the supervisor routes there next.
                "draft": None,
            },
            goto="drafter",
        )

    return Command(goto="__end__")
