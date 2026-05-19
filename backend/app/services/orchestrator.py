"""Wires Gmail message ids into the agent graph and broadcasts WS events."""
# Module docstring — explains the role: bridge between the ingest layer
# (poller / webhook) and the agent runner, with WebSocket broadcasts.

from __future__ import annotations
# PEP 563 — lazy annotations.

import asyncio
import logging
from dataclasses import asdict
# Currently unused at runtime but kept for parity in case ParsedMessage
# rows need to be dumped wholesale; safe to import.
from typing import Any

from ..agents import runner
from ..db import get_email, upsert_email
from ..gmail import client as gmail_client
from ..memory.checkpointer import reset_thread
# `reset_thread` wipes per-thread checkpoint history before a fresh run.
from ..ws.manager import ConnectionManager
# Local WS manager; this module owns the singleton.

logger = logging.getLogger(__name__)

_manager = ConnectionManager()
# Module-level singleton — every WS consumer in the app shares it.
_main_loop: asyncio.AbstractEventLoop | None = None
# Will be populated at startup with the FastAPI loop. Used so background
# threads can schedule broadcasts onto the correct loop.


def get_manager() -> ConnectionManager:
    return _manager
    # Tiny accessor — keeps the singleton private to this module while
    # letting other code (the WS endpoint in main.py) reach it.


def set_main_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Capture the FastAPI lifespan loop so threaded emitters can schedule sends."""
    global _main_loop
    _main_loop = loop


def emit_event(event_or_type, payload: dict[str, Any] | None = None) -> None:
    """Schedule a broadcast without blocking the caller.

    Accepts either ``emit_event("type", data)`` or ``emit_event({"type": ..., "data": ...})``.
    Safe to call from inside ``asyncio.to_thread`` callbacks — falls back to the
    captured main loop when there is no running loop on the current thread.
    """
    # Convenience function with a flexible signature — callers can either
    # pass a string + dict (two-arg form) or a pre-built event dict.
    if isinstance(event_or_type, dict):
        event = event_or_type
    else:
        event = {"type": event_or_type, "data": payload or {}}

    try:
        loop = asyncio.get_running_loop()
        # `get_running_loop()` raises RuntimeError when called from outside
        # a coroutine context — that's the signal we're on a worker thread.
        loop.create_task(_manager.broadcast(event))
        # On the main loop already → schedule the coroutine and return.
        return
    except RuntimeError:
        pass
        # Not on the loop — fall through to the threadsafe path.

    if _main_loop is not None:
        try:
            asyncio.run_coroutine_threadsafe(_manager.broadcast(event), _main_loop)
            # `run_coroutine_threadsafe` schedules the coroutine on the
            # specified loop from a different thread. Required for safety
            # because asyncio internals aren't thread-safe.
            return
        except Exception as e:
            logger.warning("emit_event: failed to schedule on main loop: %s", e)
    logger.debug("emit_event: no loop available; dropping %s", event.get("type"))
    # Last resort: nothing to schedule on. Drop the event with a debug log.


def _parsed_to_row(parsed: Any) -> dict[str, Any]:
    # Translate a ParsedMessage DTO into the DB row dict shape. Kept as a
    # private helper because two functions below need the same conversion.
    return {
        "id": parsed.id,
        "thread_id": parsed.thread_id,
        "history_id": parsed.history_id,
        "from_addr": parsed.from_addr,
        "to_addr": parsed.to_addr,
        "subject": parsed.subject,
        "snippet": parsed.snippet,
        "body": parsed.body,
        "received_at": parsed.received_at,
        "category": None,
        "priority": None,
        "needs_reply": 0,
        # Initial values until the triage node runs.
        "reason": None,
        "status": "new",
        "draft": None,
        "draft_subject": None,
        "sent_message_id": None,
        "error": None,
        "updated_at": parsed.received_at,
        # `updated_at` initially matches received_at — overwritten on each
        # graph step.
    }


async def _process_one(message_id: str) -> None:
    try:
        parsed = await asyncio.to_thread(gmail_client.get_message, message_id)
        # `asyncio.to_thread` runs the blocking Gmail call on a worker —
        # frees the event loop for WS broadcasts.
    except Exception as e:
        logger.exception("Failed to fetch message %s: %s", message_id, e)
        return

    try:
        await asyncio.to_thread(upsert_email, _parsed_to_row(parsed))
    except Exception as e:
        logger.exception("Failed to upsert email %s: %s", parsed.id, e)
        # Continue: we'll still try to run the graph. The orchestrator's
        # final upsert by the runner will retry persistence.

    row = get_email(parsed.id) or _parsed_to_row(parsed)
    # `or` fallback: if the DB read returned nothing (upsert failed),
    # we still have a payload to broadcast.
    await _manager.broadcast({"type": "email.received", "data": row})

    # Clear any prior checkpoint history for this thread so a re-ingest
    # starts a fresh graph run instead of short-circuiting on the
    # previously-completed state. Non-fatal: a reset failure must not block
    # ingestion.
    try:
        await asyncio.to_thread(reset_thread, parsed.id)
    except Exception as e:
        logger.warning("checkpoint reset failed for %s: %s", parsed.id, e)

    try:
        await runner.process_email(parsed)
    except Exception as e:
        logger.exception("Graph run failed for %s: %s", parsed.id, e)
        await _manager.broadcast({
            "type": "email.error",
            "data": {"id": parsed.id, "error": str(e)},
        })
        return

    final_row = get_email(parsed.id) or row
    await _manager.broadcast({"type": "email.processed", "data": final_row})


async def ingest_message_ids(ids: list[str]) -> None:
    for mid in ids:
        try:
            await _process_one(mid)
            # Sequential rather than parallel — keeps Gmail API quota
            # spend predictable and ensures the UI gets ordered updates.
        except Exception as e:
            logger.exception("ingest failed for %s: %s", mid, e)


async def on_new_ids_callback(ids: list[str]) -> None:
    # Poller's callback. Stays separate so we can change the contract later
    # without touching `ingest_message_ids` itself.
    if not ids:
        return
    logger.info("Poller delivered %d new ids.", len(ids))
    await ingest_message_ids(ids)
