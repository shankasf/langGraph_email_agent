"""Fallback poller for when Gmail push (Pub/Sub) is not configured.

Runs in the background, polls every 60s for new Primary mail in the last 24h,
and feeds new message ids into the agent pipeline.
"""
from __future__ import annotations

import asyncio
import logging

from ..config import get_settings
from . import client as gmail_client

logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 60


class GmailPoller:
    def __init__(self, on_new_ids):
        self._on_new_ids = on_new_ids
        self._task: asyncio.Task | None = None
        self._seen: set[str] = set()
        self._stop = asyncio.Event()

    async def start(self) -> None:
        s = get_settings()
        if s.push_enabled:
            logger.info("Push is enabled; poller will not start.")
            return
        if self._task is not None:
            return
        self._task = asyncio.create_task(self._run(), name="gmail-poller")
        logger.info("Gmail poller started (interval=%ss).", POLL_INTERVAL_SECONDS)

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        # Wait quietly until Gmail is connected; activate as soon as it is.
        while not self._stop.is_set() and not gmail_client.is_authorized():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=POLL_INTERVAL_SECONDS)
            except asyncio.TimeoutError:
                pass
        if self._stop.is_set():
            return

        logger.info("Gmail connected; activating poll loop.")
        try:
            for mid in await asyncio.to_thread(gmail_client.list_primary_last_24h):
                self._seen.add(mid)
        except gmail_client.NotAuthorizedError:
            return
        except Exception as e:
            logger.warning("Poller priming failed: %s", e)

        while not self._stop.is_set():
            try:
                ids = await asyncio.to_thread(gmail_client.list_primary_last_24h)
                new_ids = [m for m in ids if m not in self._seen]
                for m in new_ids:
                    self._seen.add(m)
                if new_ids:
                    await self._on_new_ids(new_ids)
            except gmail_client.NotAuthorizedError:
                logger.info("Gmail disconnected; pausing poll loop.")
                return
            except Exception as e:
                logger.exception("Poll cycle failed: %s", e)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=POLL_INTERVAL_SECONDS)
            except asyncio.TimeoutError:
                pass
