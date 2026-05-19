"""Fallback poller for when Gmail push (Pub/Sub) is not configured.

Runs in the background, polls every 60s for new Primary mail in the last 24h,
and feeds new message ids into the agent pipeline.
"""
# Module docstring — clarifies the role of this file as the *fallback*
# ingestion path so future readers know it's not the primary mechanism.

from __future__ import annotations
# PEP 563 — lazy annotations.

import asyncio
# Async runtime: tasks, events, sleeps. The poller is a long-lived coroutine.
import logging
# Standard logging for lifecycle events.

from ..config import get_settings
from . import client as gmail_client
# Module import with alias. `client` collides with too many concepts, so
# `gmail_client` is clearer at call sites like `gmail_client.is_authorized()`.

logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 60
# Module-level constant: tunable in one place. SCREAMING_SNAKE_CASE per PEP 8
# convention for module constants.


class GmailPoller:
    # Class encapsulating the background poll loop. State (seen set, stop
    # event, task handle) is per-instance, so multiple pollers could coexist
    # in tests.
    def __init__(self, on_new_ids):
        # Constructor takes the callback that receives lists of new ids.
        # No type annotation on `on_new_ids` to allow either sync or async
        # callables — we always await it as if it's awaitable.
        self._on_new_ids = on_new_ids
        self._task: asyncio.Task | None = None
        # Will hold the running task once started.
        self._seen: set[str] = set()
        # In-memory dedupe set of Gmail message ids we've already emitted.
        # Cleared on restart — combined with the read-model dedupe in the
        # orchestrator, this is fine: we'll re-emit briefly, but ingestion
        # is idempotent thanks to the upsert in the DB.
        self._stop = asyncio.Event()
        # Event we set to break the loop cleanly during shutdown.

    async def start(self) -> None:
        # Idempotent start: safe to call multiple times.
        s = get_settings()
        if s.push_enabled:
            logger.info("Push is enabled; poller will not start.")
            return
            # Guard so we don't run both push and poll at once.
        if self._task is not None:
            return
            # Already running — no-op.
        self._task = asyncio.create_task(self._run(), name="gmail-poller")
        # `asyncio.create_task` schedules the coroutine on the running loop.
        # `name=` is purely diagnostic but useful in tracebacks.
        logger.info("Gmail poller started (interval=%ss).", POLL_INTERVAL_SECONDS)

    async def stop(self) -> None:
        # Cooperative shutdown: set the event, then cancel for good measure.
        self._stop.set()
        # Signal any `wait` calls to return so the loop can exit gracefully.
        if self._task:
            self._task.cancel()
            # Forceful cancel covers the case where we're mid-`to_thread`
            # and can't observe the stop event quickly.
            try:
                await self._task
            except asyncio.CancelledError:
                pass
                # Expected when `cancel()` succeeds — swallow it.

    async def _run(self) -> None:
        # The main poll loop. Private method (`_`) — only called via `start`.
        # Wait quietly until Gmail is connected; activate as soon as it is.
        while not self._stop.is_set() and not gmail_client.is_authorized():
            # Double condition keeps the loop responsive to both shutdown
            # and to the user completing the OAuth flow.
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=POLL_INTERVAL_SECONDS)
                # `wait_for` with timeout = sleep-up-to-N-seconds. Returns
                # early if `_stop` gets set, which lets us shutdown quickly.
            except asyncio.TimeoutError:
                pass
                # Expected when the period elapses without stop. Continue.
        if self._stop.is_set():
            return
            # Shutdown was requested while we were waiting for OAuth.

        logger.info("Gmail connected; activating poll loop.")
        try:
            for mid in await asyncio.to_thread(gmail_client.list_primary_last_24h):
                # `asyncio.to_thread` runs the blocking call on the default
                # thread pool, freeing the event loop. The Gmail SDK is
                # blocking, so this is necessary.
                self._seen.add(mid)
                # Prime `_seen` with currently-known messages so we don't
                # re-emit the entire inbox on first wake.
        except gmail_client.NotAuthorizedError:
            return
            # User must have disconnected between checks — bail out.
        except Exception as e:
            logger.warning("Poller priming failed: %s", e)
            # Non-fatal: priming failure just means we'll emit those ids on
            # the next cycle.

        while not self._stop.is_set():
            try:
                ids = await asyncio.to_thread(gmail_client.list_primary_last_24h)
                new_ids = [m for m in ids if m not in self._seen]
                # List comprehension filtering ids not yet emitted.
                for m in new_ids:
                    self._seen.add(m)
                    # Add *before* invoking the callback so a callback error
                    # doesn't cause re-emission on the next loop.
                if new_ids:
                    await self._on_new_ids(new_ids)
                    # Hand the list off to the orchestrator. `await` works
                    # whether the callback is a coroutine fn or a regular
                    # async-compatible callable.
            except gmail_client.NotAuthorizedError:
                logger.info("Gmail disconnected; pausing poll loop.")
                return
                # Exit the task; caller can restart via `start()` if they
                # detect a reconnect.
            except Exception as e:
                logger.exception("Poll cycle failed: %s", e)
                # `logger.exception` captures the traceback at WARNING level
                # by default — invaluable when triaging poll failures.
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=POLL_INTERVAL_SECONDS)
                # Same sleep-with-early-exit pattern as above.
            except asyncio.TimeoutError:
                pass
