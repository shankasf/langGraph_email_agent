"""Wires Gmail message ids into the agent graph and broadcasts WS events."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict
from typing import Any

from ..agents import runner
from ..db import get_email, upsert_email
from ..gmail import client as gmail_client
from ..ws.manager import ConnectionManager

logger = logging.getLogger(__name__)

_manager = ConnectionManager()


def get_manager() -> ConnectionManager:
    return _manager


def emit_event(event_type: str, payload: dict[str, Any]) -> None:
    """Schedule a broadcast without blocking the caller.

    The agent runner calls this from sync code paths inside async nodes, so we
    fire-and-forget via the running loop.
    """
    event = {"type": event_type, "data": payload}
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.debug("emit_event called with no running loop; dropping %s", event_type)
        return
    loop.create_task(_manager.broadcast(event))


def _parsed_to_row(parsed: Any) -> dict[str, Any]:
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
        "reason": None,
        "status": "new",
        "draft": None,
        "draft_subject": None,
        "sent_message_id": None,
        "error": None,
        "updated_at": parsed.received_at,
    }


async def _process_one(message_id: str) -> None:
    try:
        parsed = await asyncio.to_thread(gmail_client.get_message, message_id)
    except Exception as e:
        logger.exception("Failed to fetch message %s: %s", message_id, e)
        return

    try:
        await asyncio.to_thread(upsert_email, _parsed_to_row(parsed))
    except Exception as e:
        logger.exception("Failed to upsert email %s: %s", parsed.id, e)

    await _manager.broadcast({
        "type": "email.received",
        "data": {"email": asdict(parsed)},
    })

    try:
        final_state = await runner.process_email(parsed)
    except Exception as e:
        logger.exception("Graph run failed for %s: %s", parsed.id, e)
        await _manager.broadcast({
            "type": "email.error",
            "data": {"email_id": parsed.id, "error": str(e)},
        })
        return

    await _manager.broadcast({
        "type": "email.processed",
        "data": {"email_id": parsed.id, "state": final_state, "row": get_email(parsed.id)},
    })


async def ingest_message_ids(ids: list[str]) -> None:
    for mid in ids:
        try:
            await _process_one(mid)
        except Exception as e:
            logger.exception("ingest failed for %s: %s", mid, e)


async def on_new_ids_callback(ids: list[str]) -> None:
    if not ids:
        return
    logger.info("Poller delivered %d new ids.", len(ids))
    await ingest_message_ids(ids)
