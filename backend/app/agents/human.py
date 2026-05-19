from __future__ import annotations
# PEP 563 — lazy annotations.

import logging
import time
# `time.time()` for the timestamp we record when marking a thread as replied.

from langgraph.types import Command, interrupt
# `interrupt(...)` is LangGraph's human-in-the-loop primitive: it pauses
# graph execution and surfaces a payload to the host process; on resume
# the call returns the user's decision dict.

from ..gmail.client import send_reply
# Outbound Gmail call — used only after the human approves.
from ..memory.store import mark_thread_replied
# Long-term memory: write a record so the drafter can skip this thread next
# time the user replies in Gmail's UI.
from .state import EmailAgentState

logger = logging.getLogger(__name__)


def human_node(state: EmailAgentState) -> Command:
    # LangGraph node. Pauses (via `interrupt`) until the API receives an
    # approve/edit/reject decision from the user, then sends or routes.
    draft = state.get("draft") or {}
    triage = state.get("triage") or {}

    decision = interrupt(
        # Pause point. The dict argument is the payload the host receives;
        # the call returns whatever value is passed to `Command(resume=...)`
        # when the graph is resumed.
        {
            "email_id": state.get("email_id"),
            "thread_id": state.get("thread_id"),
            "subject": state.get("subject"),
            "from_addr": state.get("from_addr"),
            "priority": triage.get("priority"),
            "reason": triage.get("reason"),
            "draft_subject": draft.get("subject"),
            "draft_body": draft.get("body"),
        }
    )

    action = (decision or {}).get("action", "reject")
    # `decision` can be None on certain edge cases; coerce to {} so we
    # always have a dict to `.get` on. Default action is reject (safe).

    if action == "approve":
        edited_subject = (decision or {}).get("draft_subject") or draft.get("subject", "")
        edited_body = (decision or {}).get("draft_body") or draft.get("body", "")
        # The user may have edited the draft before approving. If they
        # didn't, fall back to the original draft fields.
        resp = send_reply(
            to=state.get("from_addr", ""),
            subject=edited_subject,
            body=edited_body,
            thread_id=state.get("thread_id", ""),
            in_reply_to_msg_id=state.get("email_id"),
        )
        # Keyword-only args (defined in client.py with `*`) — call site reads
        # like a form.
        sent_id = resp.get("id", "")
        try:
            mark_thread_replied(state.get("thread_id", ""), sent_id, int(time.time()))
            # Persist the fact that we replied so future drafter calls skip.
        except Exception as e:
            logger.warning("human: failed to mark_thread_replied: %s", e)
            # Non-fatal — the actual reply was already sent.
        logger.info("human: sent reply email_id=%s sent_id=%s", state.get("email_id"), sent_id)
        return Command(
            update={
                "draft": {**draft, "subject": edited_subject, "body": edited_body},
                # `{**draft, ...}` is dict-merge syntax (PEP 448 unpacking)
                # — keeps the other draft fields (tone, rationale) intact.
                "status": "sent",
                "sent_message_id": sent_id,
            },
            goto="__end__",
        )

    if action == "edit":
        edited = {
            **draft,
            "subject": (decision or {}).get("draft_subject") or draft.get("subject", ""),
            "body": (decision or {}).get("draft_body") or draft.get("body", ""),
        }
        logger.info("human: user edited draft email_id=%s, re-running critic", state.get("email_id"))
        # Clear prior critic so supervisor will route through it again.
        return Command(update={"draft": edited, "critic": None}, goto="critic")
        # Edit path: we want to re-validate the user-edited draft before
        # sending. Going through critic again is cheap insurance.

    logger.info("human: user rejected email_id=%s", state.get("email_id"))
    return Command(
        update={"status": "skipped", "skip_reason": "user rejected"},
        goto="__end__",
        # Reject: just record it and end.
    )
