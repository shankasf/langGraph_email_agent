from __future__ import annotations
# PEP 563 — lazy annotations so we can reference generic/forward types freely.

import asyncio
# Async runtime — used for `to_thread` (offloading blocking graph calls).
import logging
import time
# Wall-clock timestamps included in WS events.
from typing import Any, Callable
# `Any` for the loosely-typed state dicts; `Callable` for the emitter type.

from langgraph.types import Command
# `Command(resume=...)` is how we feed a human decision back into a
# paused graph.

from .. import db
# Package-level import — keeps `db.update_email(...)` call-sites prefixed
# with `db.` for grep-ability.
from ..gmail.client import ParsedMessage
# DTO produced by `parse_message` — the runner accepts these as input.
from .graph import get_graph, make_thread_config
# Compiled graph + thread-config helper.

logger = logging.getLogger(__name__)


# Module-level emitter that main.py wires up to the WebSocket broadcaster.
# Defaults to no-op so tests/scripts don't need to set it.
def _noop_emit(_event: dict) -> None:
    return None
    # Single-underscore parameter name signals "intentionally unused" to
    # linters. Function returns None explicitly for clarity (could also
    # just have an empty body).


event_emitter: Callable[[dict], None] = _noop_emit
# Module-level variable typed as a callable that takes a dict, returns None.
# Default is the no-op so importing this module never crashes if main.py
# hasn't been imported yet.


def set_event_emitter(fn: Callable[[dict], None]) -> None:
    global event_emitter
    # `global` to rebind module-level binding.
    event_emitter = fn or _noop_emit
    # Defensive: if caller passes None, fall back to no-op.


def _emit(event: dict) -> None:
    try:
        event_emitter(event)
    except Exception as e:  # never let WS issues break the graph
        logger.warning("runner: event_emitter failed: %s", e)
        # Comment above the `except` says *why* we're swallowing — vital
        # context that a future reader needs.


def _sync_read_model(email_id: str, state: dict) -> None:
    # Project the LangGraph state back into the SQLite read-model so the
    # dashboard's tabular view stays in sync without replaying graphs.
    triage = state.get("triage") or {}
    draft = state.get("draft") or {}
    fields: dict[str, Any] = {
        "status": state.get("status") or "new",
        "updated_at": int(time.time()),
    }
    # `int(time.time())` → Unix-seconds. The DB stores epoch ints.
    if triage:
        fields.update(
            # `dict.update(...)` merges in place — cheaper than dict-spread
            # when we're growing one accumulator.
            {
                "category": triage.get("category"),
                "priority": triage.get("priority"),
                "needs_reply": 1 if triage.get("needs_reply") else 0,
                # SQLite has no native bool — we encode as 0/1 ints.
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
        return
        # Early return: nothing to broadcast if we couldn't persist.
    row = db.get_email(email_id)
    if row:
        _emit({"type": "email.updated", "data": row})
        # Fire one WS event per sync so the dashboard re-renders the row.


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
        # Initial status — supervisor will overwrite as the run progresses.
        "messages": [],
        # `messages` reduced via `add_messages`; we start with an empty list.
    }


def _final_state(graph: Any, config: dict) -> dict:
    snap = graph.get_state(config)
    # `get_state` returns a StateSnapshot; `.values` is the merged state.
    return dict(snap.values) if snap and snap.values else {}
    # Defensive: if snapshot is missing, return an empty dict so callers
    # don't have to handle None vs dict differently.


def _stream_run(graph: Any, state: dict, config: dict, email_id: str) -> None:
    """Run the graph in stream mode so each node transition emits a WS event.

    Runs on a worker thread; emit_event is thread-safe via the captured main loop.
    """
    _emit({"type": "agent.start", "data": {"email_id": email_id}})
    try:
        for chunk in graph.stream(state, config, stream_mode="updates"):
            # `stream_mode="updates"` yields one dict per node transition:
            # {node_name: state_update}. Used to drive the live UI.
            if not isinstance(chunk, dict):
                continue
            for node_name, node_update in chunk.items():
                output = node_update if isinstance(node_update, dict) else {}
                _emit(
                    {
                        "type": "agent.step",
                        "data": {
                            "email_id": email_id,
                            "node": node_name,
                            "output": {
                                k: output.get(k)
                                for k in (
                                    "status",
                                    "skip_reason",
                                    "triage",
                                    "draft",
                                    "critic",
                                    "critic_attempts",
                                    "sent_message_id",
                                    "error",
                                )
                                if k in output
                            },
                            # Dict-comprehension filter: only keep keys
                            # actually present in the update. Avoids
                            # noisy `null` fields in the WS payload.
                            "ts": int(time.time() * 1000),
                            # Millisecond epoch — frontend timeline uses this.
                        },
                    }
                )
    finally:
        _emit({"type": "agent.end", "data": {"email_id": email_id}})
        # `finally`: always emit the bookend event so the UI can clear
        # any "running" spinner state, even on failure mid-stream.


async def process_email(email: ParsedMessage) -> dict:
    graph = get_graph()
    config = make_thread_config(email.id)
    state = _initial_state(email)
    _emit({"type": "email.started", "data": {"email_id": email.id}})

    await asyncio.to_thread(_stream_run, graph, state, config, email.id)
    # `to_thread` runs the blocking graph stream on the default executor —
    # frees the event loop for WS and HTTP.
    final = await asyncio.to_thread(_final_state, graph, config)

    _sync_read_model(email.id, final)
    _emit({"type": "email.step", "data": {"email_id": email.id, "status": final.get("status")}})
    return final


async def resume_with_human_decision(email_id: str, decision: dict) -> dict:
    graph = get_graph()
    config = make_thread_config(email_id)
    _emit({"type": "email.resumed", "email_id": email_id, "action": decision.get("action")})

    await asyncio.to_thread(graph.invoke, Command(resume=decision), config)
    # `Command(resume=...)` — the value `interrupt(...)` will return inside
    # the human node when the graph resumes.
    final = await asyncio.to_thread(_final_state, graph, config)

    _sync_read_model(email_id, final)
    _emit({"type": "email.step", "email_id": email_id, "status": final.get("status")})
    return final


async def get_thread_state(email_id: str) -> dict | None:
    # Read-only accessor for a single thread's current state — used by the
    # `/api/emails/{id}/state` route.
    graph = get_graph()
    config = make_thread_config(email_id)
    snap = await asyncio.to_thread(graph.get_state, config)
    if not snap or not snap.values:
        return None
    return dict(snap.values)
