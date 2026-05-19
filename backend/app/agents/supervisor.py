from __future__ import annotations
# PEP 563 lazy annotations.

import logging
from typing import Literal
# `Literal` constrains the legal routing targets, giving us compile-time
# checks against typos in the `goto` arguments below.

from langgraph.types import Command
# Generic-aware `Command[Target]` lets us narrow the routing target at the
# type level — IDE auto-complete shows only the legal next-node names.

from .state import EmailAgentState

logger = logging.getLogger(__name__)

_MAX_CRITIC_ATTEMPTS = 2
# Private module constant. Caps how many times we'll loop through the critic
# before giving up — prevents runaway costs on a draft the critic keeps
# rejecting.

SupervisorTarget = Literal["triage", "drafter", "critic", "human", "__end__"]
# Type alias for the routing targets. Public (no `_`) because we annotate
# the function return with it; useful for IDE tooling.


def supervisor_node(state: EmailAgentState) -> Command[SupervisorTarget]:
    # The orchestrator node. Pure router: it reads current state and decides
    # what runs next. It also writes minor housekeeping fields (status,
    # critic_attempts), but never produces "content" itself.
    triage = state.get("triage")
    draft = state.get("draft")
    critic = state.get("critic")
    sent_message_id = state.get("sent_message_id")
    # Pull each specialist's output. Each may be None at this stage.

    if not triage:
        return Command(goto="triage")
        # First visit on an email: route to the classifier.

    if not triage.get("needs_reply", False):
        logger.info("supervisor: skipping email_id=%s (needs_reply=False)", state.get("email_id"))
        return Command(
            update={"status": "skipped", "skip_reason": "triage: no reply expected"},
            goto="__end__",
            # Terminal: no draft needed.
        )

    if not draft:
        return Command(goto="drafter")
        # Triage says reply needed, but no draft yet — go produce one.

    if not critic:
        return Command(goto="critic")
        # Draft exists but hasn't been reviewed — send it through the critic.

    approved = bool(critic.get("approved_by_critic"))
    # `bool(...)` normalizes None to False.
    attempts = int(state.get("critic_attempts", 0) or 0)
    # `or 0` covers the case where the key is present but None.

    if approved and not sent_message_id:
        return Command(goto="human")
        # Critic-approved draft, not yet sent → ask the human to approve.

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
                # Setting to None instead of deleting because TypedDict
                # state shapes don't support `del`-style removal in LangGraph.
            },
            goto="drafter",
        )

    return Command(goto="__end__")
    # Falls here when: critic still not approving after retries, OR draft
    # was sent, OR some other invariant we don't have a path for. Defaulting
    # to end is the safe choice — the orchestrator records the state.
