from __future__ import annotations

import logging
import time

from langgraph.types import Command, interrupt

from ..gmail.client import send_reply
from ..memory.store import mark_thread_replied
from .state import EmailAgentState

logger = logging.getLogger(__name__)


def human_node(state: EmailAgentState) -> Command:
    draft = state.get("draft") or {}
    triage = state.get("triage") or {}

    decision = interrupt(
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

    if action == "approve":
        edited_subject = (decision or {}).get("draft_subject") or draft.get("subject", "")
        edited_body = (decision or {}).get("draft_body") or draft.get("body", "")
        resp = send_reply(
            to=state.get("from_addr", ""),
            subject=edited_subject,
            body=edited_body,
            thread_id=state.get("thread_id", ""),
            in_reply_to_msg_id=state.get("email_id"),
        )
        sent_id = resp.get("id", "")
        try:
            mark_thread_replied(state.get("thread_id", ""), sent_id, int(time.time()))
        except Exception as e:
            logger.warning("human: failed to mark_thread_replied: %s", e)
        logger.info("human: sent reply email_id=%s sent_id=%s", state.get("email_id"), sent_id)
        return Command(
            update={
                "draft": {**draft, "subject": edited_subject, "body": edited_body},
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

    logger.info("human: user rejected email_id=%s", state.get("email_id"))
    return Command(
        update={"status": "skipped", "skip_reason": "user rejected"},
        goto="__end__",
    )
