"""WebSocket connection manager for broadcast fanout."""
# Module docstring: short one-liner explaining the file's responsibility.

from __future__ import annotations
# PEP 563 lazy annotations — keeps type hints as strings at runtime so we
# can use modern generic syntax everywhere without import-time issues.

import asyncio
# Stdlib async runtime. Used for `asyncio.Lock`, which is the async-aware
# mutex appropriate inside coroutines (a regular `threading.Lock` would
# block the event loop).
import json
# Stdlib JSON serializer. We send WS frames as JSON strings.
import logging
# Module-level logger for connection lifecycle events.
import time
# Stdlib clock. `time.time()` returns a Unix epoch float; we multiply by
# 1000 for the millisecond timestamps the frontend expects.
from typing import Any
# `typing.Any` — used for event payload values because they can be any
# JSON-compatible shape.

from fastapi import WebSocket
# `WebSocket` is the request-like object FastAPI passes to WS handlers.
# We accept it as a method parameter rather than constructing one.

logger = logging.getLogger(__name__)
# Standard `getLogger(__name__)` pattern — yields a logger named
# `app.ws.manager`, which the root logger formatter prefixes onto messages.


class ConnectionManager:
    """Tracks active WebSocket clients and broadcasts JSON events."""
    # Class docstring — describes the type's purpose in one line.

    def __init__(self) -> None:
        # `__init__` is the instance initializer (dunder method). Runs once
        # per `ConnectionManager()`.
        self._connections: set[WebSocket] = set()
        # `set` because membership is O(1) and we never have duplicates.
        # Leading underscore: private convention. Empty literal `set()` not
        # `{}` (which is an empty dict).
        self._lock = asyncio.Lock()
        # Async Lock used when mutating `_connections` from inside coroutines
        # — protects against the rare interleave where a broadcast prunes
        # dead sockets at the same moment a new client is being added.

    async def connect(self, ws: WebSocket) -> None:
        # `async def` method — the WebSocket handshake itself is awaitable.
        await ws.accept()
        # Completes the WebSocket handshake by sending the 101 response.
        async with self._lock:
            # `async with` releases the asyncio.Lock even on exception.
            self._connections.add(ws)
            # `set.add` is idempotent; safe to call even on reconnect storms.
        logger.info("WS client connected (total=%d).", len(self._connections))
        # `%d`-style log formatting — lazy: the format string isn't
        # interpolated unless the log level is actually enabled.

    def disconnect(self, ws: WebSocket) -> None:
        # Plain `def` (not `async`) — no awaits inside, so we don't need
        # to be a coroutine. Callable from both sync and async contexts.
        self._connections.discard(ws)
        # `.discard(x)` removes if present, no error otherwise — preferable
        # to `.remove(x)` which raises KeyError on missing item.
        logger.info("WS client disconnected (total=%d).", len(self._connections))

    @staticmethod
    # `@staticmethod` decorator: the method takes no implicit `self` /
    # `cls`. Used because envelope-building is a pure transformation and
    # has no instance state.
    def _envelope(event: dict[str, Any]) -> dict[str, Any]:
        if "type" in event and "data" in event and "ts" in event:
            return event
            # Idempotent guard: already-wrapped events are returned as-is
            # so callers can pass either shape without double-wrapping.
        return {
            "type": event.get("type", "message"),
            # `.get(key, default)` — fallback to "message" if no type field.
            "data": event.get("data", event),
            # If `data` is missing, treat the whole event as the data payload.
            "ts": int(time.time() * 1000),
            # Millisecond epoch — frontend sorts events by this.
        }

    async def broadcast(self, event: dict[str, Any]) -> None:
        payload = json.dumps(self._envelope(event), default=str)
        # `default=str` is the str-coercion fallback for objects that
        # aren't JSON-native (e.g. datetimes, Pydantic objects). Without
        # it we'd raise TypeError on the first non-serializable field.
        dead: list[WebSocket] = []
        # Local accumulator for connections that fail mid-broadcast — we
        # remove them in a second pass to avoid mutating the set we iterate.
        for ws in list(self._connections):
            # `list(self._connections)` snapshots the set so concurrent
            # modifications during the loop don't raise RuntimeError.
            try:
                await ws.send_text(payload)
                # `send_text` is the WebSocket-level send for a string frame.
            except Exception:
                # Bare `except Exception` here is intentional — any send
                # failure means this connection is gone. We treat it as dead
                # rather than trying to discriminate the root cause.
                dead.append(ws)
        if dead:
            # Skip locking entirely when nothing died — cheap fast path.
            async with self._lock:
                for ws in dead:
                    self._connections.discard(ws)
                    # Same `.discard` reasoning as `disconnect`: idempotent.

    async def send_personal(self, ws: WebSocket, event: dict[str, Any]) -> None:
        # Target-a-single-client variant of broadcast. Used to send the
        # initial snapshot to a freshly-connected client without leaking
        # it to others.
        try:
            await ws.send_text(json.dumps(self._envelope(event), default=str))
        except Exception:
            # Same "treat send failure as a disconnect" policy as broadcast.
            self.disconnect(ws)
