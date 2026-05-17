"""WebSocket connection manager for broadcast fanout."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class ConnectionManager:
    """Tracks active WebSocket clients and broadcasts JSON events."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._connections.add(ws)
        logger.info("WS client connected (total=%d).", len(self._connections))

    def disconnect(self, ws: WebSocket) -> None:
        self._connections.discard(ws)
        logger.info("WS client disconnected (total=%d).", len(self._connections))

    @staticmethod
    def _envelope(event: dict[str, Any]) -> dict[str, Any]:
        if "type" in event and "data" in event and "ts" in event:
            return event
        return {
            "type": event.get("type", "message"),
            "data": event.get("data", event),
            "ts": int(time.time() * 1000),
        }

    async def broadcast(self, event: dict[str, Any]) -> None:
        payload = json.dumps(self._envelope(event), default=str)
        dead: list[WebSocket] = []
        for ws in list(self._connections):
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._connections.discard(ws)

    async def send_personal(self, ws: WebSocket, event: dict[str, Any]) -> None:
        try:
            await ws.send_text(json.dumps(self._envelope(event), default=str))
        except Exception:
            self.disconnect(ws)
