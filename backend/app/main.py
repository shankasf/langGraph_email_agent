"""FastAPI app entrypoint: lifespan wiring, CORS, REST + WebSocket."""
# ^ Module docstring (PEP 257): first statement in the file; tools like Sphinx,
#   IDE hover popups, and `help(app.main)` surface this string. It documents the
#   role of this file so future readers know it is the process entry point.

from __future__ import annotations
# `from __future__ import annotations` (PEP 563): postpones evaluation of type
# hints — every annotation becomes a string at runtime. We use it so we can
# reference types like `FastAPI` or `AsyncIterator[None]` without paying any
# import-time cost and without runtime forward-reference errors.

import logging
# `import` statement pulling in the stdlib `logging` module. We use it because
# this entrypoint needs to emit warnings/info events about startup, Gmail
# auth, and the background poller — print() would not be filterable.
from contextlib import asynccontextmanager
# `from ... import` selective import: `asynccontextmanager` is a decorator
# factory from `contextlib` that turns an async generator into an async
# context manager. FastAPI's `lifespan=` hook expects exactly this shape.
from typing import AsyncIterator
# `typing.AsyncIterator` is a generic alias used as a type hint for objects
# you can `async for` over (or `yield` from in an async generator). We use it
# as the return annotation for our `lifespan` async generator.

import uvicorn
# Third-party import. `uvicorn` is an ASGI server; we only need it when the
# file is run as a script (see the `__main__` guard below) to launch the app.
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
# Importing three names from the `fastapi` package: `FastAPI` is the app
# class, `WebSocket` is the request-like object passed to WS handlers, and
# `WebSocketDisconnect` is the exception raised when a client closes the
# connection. Importing names directly keeps call sites short.
from fastapi.middleware.cors import CORSMiddleware
# Sub-package import. `CORSMiddleware` is the standard CORS implementation
# shipped with Starlette/FastAPI. We use it so the Next.js frontend (different
# origin) can call our API.

from .agents import runner
# Intra-package relative import (PEP 328). The leading dot means "this
# package" (`app`). We import the whole `runner` module rather than names so
# we can call `runner.set_event_emitter(...)` later — handy for indirection
# and lazy attribute access.
from .api.auth_routes import router as auth_router
# Relative import + `as` alias. `router` is a common name in many modules,
# so we rename on import to disambiguate the OAuth router from the main API
# router on the next line.
from .api.routes import router as api_router
# Same pattern — aliasing the dashboard REST router as `api_router`.
from .config import get_settings
# Importing the cached settings accessor. `get_settings` returns a Pydantic
# settings singleton populated from env vars / .env.
from .db import init_db, list_emails
# Importing two functions from the local SQLite layer. `init_db` creates
# tables on startup; `list_emails` is used inside the WebSocket handler to
# send an initial snapshot to new clients.
from .gmail import watch as gmail_watch
# Module import with alias. `watch` is too generic at call sites, so we rename
# it to `gmail_watch` for clarity when registering Gmail push notifications.
from .gmail.poller import GmailPoller
# Class import. `GmailPoller` is the fallback background task that polls
# Gmail when push notifications aren't configured.
from .memory.checkpointer import close_checkpointer, get_checkpointer
# Importing the lifecycle pair for LangGraph's SQLite checkpointer (short-term
# memory). `get_*` opens the singleton; `close_*` is called from `finally`.
from .memory.store import close_store, get_store
# Same lifecycle pair, but for the LangGraph long-term Store (user prefs,
# replied-thread tracking, etc.).
from .services.orchestrator import (
    emit_event,
    get_manager,
    on_new_ids_callback,
    set_main_loop,
)
# Multi-line parenthesized import (PEP 8): used when there are several names
# to import from one module. Each helper plays a different role:
# - emit_event: broadcasts a WS event from anywhere in the codebase.
# - get_manager: returns the singleton ConnectionManager.
# - on_new_ids_callback: handed to the GmailPoller as its callback.
# - set_main_loop: lets thread-bound code schedule work on the FastAPI loop.

logger = logging.getLogger(__name__)
# Module-level logger instance, keyed by the dotted module path
# (`app.main`). `getLogger` returns the same instance for the same name, so
# this is effectively a singleton — typical Python logging idiom.

_poller: GmailPoller | None = None
# Module-level variable holding the running poller (or None when push is
# enabled). The leading underscore is a PEP 8 convention meaning "private to
# this module". `|` is PEP 604 union syntax (Python 3.10+).


@asynccontextmanager
# Decorator: turns the async generator below into an async context manager
# compatible with FastAPI's `lifespan` parameter. Anything before `yield`
# runs at startup; anything after runs at shutdown.
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # `async def` defines a coroutine function (PEP 492). FastAPI calls this
    # once for the app's lifetime and awaits it. `app` is the FastAPI
    # instance — unused here, but the lifespan protocol requires the param.
    global _poller
    # `global` lets us rebind the module-level `_poller` from inside this
    # function. Without it, `_poller = ...` would create a new local variable.
    settings = get_settings()
    # Function call to fetch the cached Settings instance — used below to
    # decide whether to register a Gmail push watch or start the poller.
    logging.basicConfig(level=logging.INFO)
    # `logging.basicConfig` configures the root logger once. We set it at
    # startup so every module's log calls actually surface in stdout.

    init_db()
    # Idempotent DDL bootstrap — creates the SQLite `emails` table + indexes
    # if they don't exist. Safe to call on every boot.
    get_checkpointer()
    # Eagerly open the checkpointer so the first request doesn't pay the
    # connection-setup latency. Singleton internally.
    get_store()
    # Same for the long-term Store.

    import asyncio as _asyncio
    # Local import with `_asyncio` alias. We import inside the function to
    # avoid a top-level dependency for code paths that don't need it, and
    # alias to leave the public name `asyncio` reserved if we later want it.
    set_main_loop(_asyncio.get_running_loop())
    # `asyncio.get_running_loop()` returns the loop driving this coroutine.
    # We capture it so worker threads (spawned by `asyncio.to_thread`) can
    # schedule WebSocket broadcasts back onto the main loop safely.

    try:
        # `try`/`except` block: setting the event emitter is best-effort —
        # if it fails (e.g. circular import quirk), the agent graph should
        # still run, just without WebSocket fan-out from inside nodes.
        runner.set_event_emitter(emit_event)
    except Exception as e:
        # `except Exception` catches any non-system-exiting error. `as e`
        # binds the exception object so we can format a useful warning.
        logger.warning("Could not set agent event emitter: %s", e)

    if settings.push_enabled:
        # Branch on configuration. Two delivery mechanisms are supported:
        # Gmail Pub/Sub push (preferred) and a polling fallback (dev/demo).
        try:
            gmail_watch.register_watch()
            # Calls Gmail's users.watch endpoint so Google starts pushing
            # JSON to our /gmail/webhook. Required at every boot because
            # watch registrations expire after ~7 days.
            logger.info("Gmail watch registered.")
        except Exception as e:
            # Watch can fail when credentials are missing or the Pub/Sub
            # topic isn't configured. We log and continue — the dashboard
            # still works, just without new-mail push.
            logger.warning("Gmail watch registration failed: %s", e)
    else:
        # Push disabled → use the poller as a fallback ingestion path.
        _poller = GmailPoller(on_new_ids_callback)
        # Instance construction: `on_new_ids_callback` is the async callable
        # the poller will invoke whenever it discovers new message ids.
        try:
            await _poller.start()
            # `await` schedules the start coroutine. `.start()` is a no-op if
            # the poller is already running, so this is safe on warm reload.
        except Exception as e:
            logger.warning("Poller failed to start: %s", e)

    try:
        yield
        # `yield` is the boundary between startup and shutdown logic for an
        # async context manager. Control returns here only after the app
        # finishes serving (e.g. SIGINT/SIGTERM).
    finally:
        # `finally` runs whether or not the body raised, guaranteeing we
        # release every resource we acquired above. Each shutdown step is
        # itself wrapped in try/except — one failing must not skip the rest.
        if _poller is not None:
            try:
                await _poller.stop()
            except Exception as e:
                logger.warning("Poller stop failed: %s", e)
        if settings.push_enabled:
            try:
                gmail_watch.stop_watch()
                # Tell Gmail to stop sending push notifications. Idempotent.
            except Exception as e:
                logger.warning("Gmail watch stop failed: %s", e)
        try:
            close_checkpointer()
            # Close the singleton SqliteSaver and release its connection so
            # the DB file isn't kept open across restarts in `uvicorn --reload`.
        except Exception as e:
            logger.warning("Checkpointer close failed: %s", e)
        try:
            close_store()
            # Symmetrically tear down the long-term Store.
        except Exception as e:
            logger.warning("Store close failed: %s", e)


def create_app() -> FastAPI:
    # Application factory pattern: returning a new `FastAPI` from a function
    # makes the app object testable (each test can build its own instance)
    # and lets tools like `uvicorn` reload import it cheaply.
    settings = get_settings()
    # Cached settings — used for CORS origins.
    app = FastAPI(title="Gmail Multi-Agent Dashboard", lifespan=lifespan)
    # Construct the ASGI application. `title` shows up in /docs (OpenAPI),
    # `lifespan` plugs in our startup/shutdown context manager above.
    app.add_middleware(
        CORSMiddleware,
        # First arg is the middleware class; the rest are passed to its
        # constructor by FastAPI/Starlette.
        allow_origins=settings.origins,
        # Whitelist of allowed Origin headers. Comes from env via Settings.
        allow_credentials=True,
        # Required for cookies / auth headers to flow cross-origin.
        allow_methods=["*"],
        # Allow every HTTP verb the routes declare.
        allow_headers=["*"],
        # Allow any request headers the frontend sends.
    )
    app.include_router(api_router)
    # Mount the dashboard REST router (read emails, approve/edit/reject).
    app.include_router(auth_router)
    # Mount the Google OAuth router under /api/auth/google/*.

    manager = get_manager()
    # Singleton ConnectionManager used by the WebSocket endpoint below.

    @app.websocket("/ws")
    # Decorator: registers the function below as a WebSocket route at /ws.
    async def ws_endpoint(ws: WebSocket) -> None:
        # Coroutine handler — async because WebSocket I/O is naturally async.
        await manager.connect(ws)
        # Accept the WS handshake and register the connection so broadcasts
        # reach this client too.
        try:
            await manager.send_personal(ws, {
                "type": "snapshot",
                # First message on every new connection is a full snapshot —
                # the UI uses it instead of issuing an extra REST request.
                "data": list_emails(),
            })
            while True:
                # Idle read loop: we don't expect inbound messages, but we
                # `receive_text` to detect disconnects via WebSocketDisconnect.
                await ws.receive_text()
        except WebSocketDisconnect:
            # Raised by Starlette when the peer closes — normal lifecycle,
            # not an error.
            manager.disconnect(ws)
        except Exception as e:
            # Any other failure: log and unregister so we don't leak the
            # WebSocket reference into the manager's set.
            logger.warning("WS error: %s", e)
            manager.disconnect(ws)

    return app
    # Return the configured FastAPI app for the module-level binding below.


app = create_app()
# Module-level `app` object. ASGI servers (uvicorn/gunicorn) look up
# `app.main:app` to find this — required by the deployment config.


if __name__ == "__main__":
    # `__name__ == "__main__"` idiom: this block only runs when the file is
    # executed directly (`python -m app.main`), not when imported.
    s = get_settings()
    # Read host/port/reload knobs from settings.
    uvicorn.run("app.main:app", host=s.app_host, port=s.app_port, reload=True)
    # `uvicorn.run` is a blocking call that starts the ASGI server. The
    # string `"app.main:app"` is the import path uvicorn uses to find `app`
    # — this indirection (rather than passing `app` directly) is what makes
    # `reload=True` work, because uvicorn needs to re-import on file change.
