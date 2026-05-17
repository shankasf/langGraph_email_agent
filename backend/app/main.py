"""FastAPI app entrypoint: lifespan wiring, CORS, REST + WebSocket."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from .agents import runner
from .api.auth_routes import router as auth_router
from .api.routes import router as api_router
from .config import get_settings
from .db import init_db, list_emails
from .gmail import watch as gmail_watch
from .gmail.poller import GmailPoller
from .memory.checkpointer import close_checkpointer, get_checkpointer
from .memory.store import close_store, get_store
from .services.orchestrator import emit_event, get_manager, on_new_ids_callback

logger = logging.getLogger(__name__)

_poller: GmailPoller | None = None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    global _poller
    settings = get_settings()
    logging.basicConfig(level=logging.INFO)

    init_db()
    get_checkpointer()
    get_store()

    try:
        runner.set_event_emitter(emit_event)
    except Exception as e:
        logger.warning("Could not set agent event emitter: %s", e)

    if settings.push_enabled:
        try:
            gmail_watch.register_watch()
            logger.info("Gmail watch registered.")
        except Exception as e:
            logger.warning("Gmail watch registration failed: %s", e)
    else:
        _poller = GmailPoller(on_new_ids_callback)
        try:
            await _poller.start()
        except Exception as e:
            logger.warning("Poller failed to start: %s", e)

    try:
        yield
    finally:
        if _poller is not None:
            try:
                await _poller.stop()
            except Exception as e:
                logger.warning("Poller stop failed: %s", e)
        if settings.push_enabled:
            try:
                gmail_watch.stop_watch()
            except Exception as e:
                logger.warning("Gmail watch stop failed: %s", e)
        try:
            close_checkpointer()
        except Exception as e:
            logger.warning("Checkpointer close failed: %s", e)
        try:
            close_store()
        except Exception as e:
            logger.warning("Store close failed: %s", e)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Gmail Multi-Agent Dashboard", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router)
    app.include_router(auth_router)

    manager = get_manager()

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        await manager.connect(ws)
        try:
            await manager.send_personal(ws, {
                "type": "snapshot",
                "data": {"emails": list_emails()},
            })
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            manager.disconnect(ws)
        except Exception as e:
            logger.warning("WS error: %s", e)
            manager.disconnect(ws)

    return app


app = create_app()


if __name__ == "__main__":
    s = get_settings()
    uvicorn.run("app.main:app", host=s.app_host, port=s.app_port, reload=True)
