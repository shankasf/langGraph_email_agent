from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

from langgraph.types import Command

from .. import db
from ..gmail.client import ParsedMessage
from .graph import get_graph, make_thread_config

logger = logging.getLogger(__name__)


# Module-level emitter that main.py wires up to the WebSocket broadcaster.
# Defaults to no-op so tests/scripts don't need to set it.
def _noop_emit(_event: dict) -> None:
    return None


event_emitter: Callable[[dict], None] = _noop_emit


def set_event_emitter(fn: Callable[[dict], None]) -> None:
    global event_emitter
    event_emitter = fn or _noop_emit


def _emit(event: dict) -> None:
    try:
        event_emitter(event)
    except Exception as e:  # never let WS issues break the graph
        logger.warning("runner: event_emitter failed: %s", e)


def _sync_read_model(email_id: str, state: dict) -> None:
    triage = state.get("triage") or {}
    draft = state.get("draft") or {}
    fields: dict[str, Any] = {
        "status": state.get("status") or "new",
        "updated_at": int(time.time()),
    }
    if triage:
        fields.update(
            {
                "category": triage.get("category"),
                "priority": triage.get("priority"),
                "needs_reply": 1 if triage.get("needs_reply") else 0,
                "reason": triage.get("reason"),
            }
        )
    if draft:
        fields.update({"draft": draft.get("body"), "draft_subject": draft.get("subject")})
    if state.get("sent_message_id"):
        fields["sent_message_id"] = state["sent_message_id"]
    if state.get("error"):
        fields["error"] = state["error"]
    try:
        db.update_email(email_id, fields)
    except Exception as e:
        logger.warning("runner: update_email failed for %s: %s", email_id, e)


def _initial_state(email: ParsedMessage) -> dict:
    return {
        "email_id": email.id,
        "thread_id": email.thread_id,
        "from_addr": email.from_addr,
        "to_addr": email.to_addr,
        "subject": email.subject,
        "body": email.body,
        "received_at": email.received_at,
        "status": "new",
        "messages": [],
    }


def _final_state(graph: Any, config: dict) -> dict:
    snap = graph.get_state(config)
    return dict(snap.values) if snap and snap.values else {}


async def process_email(email: ParsedMessage) -> dict:
    graph = get_graph()
    config = make_thread_config(email.id)
    state = _initial_state(email)
    _emit({"type": "email.started", "email_id": email.id})

    await asyncio.to_thread(graph.invoke, state, config)
    final = await asyncio.to_thread(_final_state, graph, config)

    _sync_read_model(email.id, final)
    _emit({"type": "email.step", "email_id": email.id, "status": final.get("status")})
    return final


async def resume_with_human_decision(email_id: str, decision: dict) -> dict:
    graph = get_graph()
    config = make_thread_config(email_id)
    _emit({"type": "email.resumed", "email_id": email_id, "action": decision.get("action")})

    await asyncio.to_thread(graph.invoke, Command(resume=decision), config)
    final = await asyncio.to_thread(_final_state, graph, config)

    _sync_read_model(email_id, final)
    _emit({"type": "email.step", "email_id": email_id, "status": final.get("status")})
    return final


async def get_thread_state(email_id: str) -> dict | None:
    graph = get_graph()
    config = make_thread_config(email_id)
    snap = await asyncio.to_thread(graph.get_state, config)
    if not snap or not snap.values:
        return None
    return dict(snap.values)
