"""Short-term memory: LangGraph checkpointer (SQLite).

Each Gmail message id is used as a `thread_id` so the graph state for that
email survives restarts and can be resumed from an interrupt (draft approval).
"""
# Module docstring — clarifies the partitioning scheme (one thread_id per
# Gmail message id) and why it matters (resumability for the human node).

from __future__ import annotations
# PEP 563 — lazy annotations.

import logging
import sqlite3
# Direct sqlite3 import is the fallback path in `reset_thread`: if the
# singleton's connection isn't usable we open a short-lived one.
from contextlib import contextmanager
# Decorator producing a sync context manager from a generator.
from typing import Iterator
# `Iterator[T]` is the annotation for generators used as context managers.

from langgraph.checkpoint.sqlite import SqliteSaver
# `SqliteSaver` is LangGraph's SQLite-backed checkpointer. It persists
# graph state per `thread_id` and supports the `get_state_history` query
# we use to power the timeline UI.

from ..config import get_settings

logger = logging.getLogger(__name__)


@contextmanager
# Turns the generator below into a context manager — caller does
# `with open_checkpointer() as cp:`.
def open_checkpointer() -> Iterator[SqliteSaver]:
    """Context-manager form, useful for short-lived scripts/tests."""
    # Distinct from the singleton accessor below — used when you want a
    # scoped lifetime (e.g. a one-off CLI script).
    s = get_settings()
    with SqliteSaver.from_conn_string(s.checkpoint_db) as cp:
        yield cp
        # `yield` boundary — anything before is setup, after is teardown.
        # We rely on `SqliteSaver.__exit__` to close the connection.


_checkpointer_cm = None
# Cached context-manager handle for the singleton — kept so we can call
# its `__exit__` at shutdown.
_checkpointer = None


def get_checkpointer() -> SqliteSaver:
    """Process-wide singleton checkpointer for the FastAPI app lifetime."""
    global _checkpointer_cm, _checkpointer
    if _checkpointer is None:
        s = get_settings()
        _checkpointer_cm = SqliteSaver.from_conn_string(s.checkpoint_db)
        _checkpointer = _checkpointer_cm.__enter__()
        # Manually invoke `__enter__` so the lifetime is decoupled from a
        # `with` block — important because FastAPI's lifespan owns the
        # process-wide lifetime, not a single scope.
    return _checkpointer


def close_checkpointer() -> None:
    global _checkpointer_cm, _checkpointer
    if _checkpointer_cm is not None:
        _checkpointer_cm.__exit__(None, None, None)
        # Three Nones = "no exception" per the context-manager protocol.
        _checkpointer_cm = None
        _checkpointer = None


def reset_thread(thread_id: str) -> None:
    """Delete all checkpoints + pending writes for a single thread_id.

    Used before re-processing an email whose Gmail message id (==thread_id)
    already has a completed run in the checkpoint DB. Without this, LangGraph
    appends new checkpoints on top of the old ones and ``get_state_history``
    returns the concatenated histories of every prior run.

    Reuses the singleton SqliteSaver's connection + lock so we don't fight
    its internal transaction state. Falls back to a fresh sqlite3 connection
    if for some reason the singleton attributes aren't available.
    """
    # Docstring documents the *why* (history accumulates without reset) and
    # the design choice (reuse the singleton's connection).
    if not thread_id:
        return
        # Defensive: empty thread_id would delete every checkpoint row.

    cp = None
    try:
        cp = get_checkpointer()
    except Exception as e:
        logger.warning("reset_thread: get_checkpointer failed: %s", e)
        # Singleton fetch failed — we'll fall through to the fallback path.

    conn = getattr(cp, "conn", None) if cp is not None else None
    # `getattr(obj, name, default)` — safer than `obj.conn` because
    # SqliteSaver's internals aren't part of its public API and might
    # rename across versions.
    lock = getattr(cp, "lock", None) if cp is not None else None

    if conn is not None:
        try:
            if lock is not None:
                with lock:
                    # SqliteSaver uses an internal threading lock to
                    # serialize its writes; we hold it to coordinate.
                    cur = conn.cursor()
                    try:
                        cur.execute("DELETE FROM checkpoints WHERE thread_id = ?", (thread_id,))
                        cur.execute("DELETE FROM writes WHERE thread_id = ?", (thread_id,))
                        conn.commit()
                    finally:
                        cur.close()
            else:
                cur = conn.cursor()
                # Identical body without the lock — included so a missing
                # `lock` attribute doesn't make this function silently no-op.
                try:
                    cur.execute("DELETE FROM checkpoints WHERE thread_id = ?", (thread_id,))
                    cur.execute("DELETE FROM writes WHERE thread_id = ?", (thread_id,))
                    conn.commit()
                finally:
                    cur.close()
            return
        except Exception as e:
            logger.warning("reset_thread: singleton-conn delete failed for %s: %s", thread_id, e)
            # Fall through to the file-backed fallback below.

    # Fallback: open a short-lived connection to the same DB file.
    s = get_settings()
    fallback = sqlite3.connect(s.checkpoint_db)
    # WAL mode (set by SqliteSaver) makes concurrent connections safe to
    # use against the same file.
    try:
        cur = fallback.cursor()
        try:
            cur.execute("DELETE FROM checkpoints WHERE thread_id = ?", (thread_id,))
            cur.execute("DELETE FROM writes WHERE thread_id = ?", (thread_id,))
            fallback.commit()
        finally:
            cur.close()
    finally:
        fallback.close()
        # Ensure we always release the fallback handle.
