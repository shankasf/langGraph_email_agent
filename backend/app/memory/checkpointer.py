"""Short-term memory: LangGraph checkpointer (SQLite).

Each Gmail message id is used as a `thread_id` so the graph state for that
email survives restarts and can be resumed from an interrupt (draft approval).
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from langgraph.checkpoint.sqlite import SqliteSaver

from ..config import get_settings


@contextmanager
def open_checkpointer() -> Iterator[SqliteSaver]:
    """Context-manager form, useful for short-lived scripts/tests."""
    s = get_settings()
    with SqliteSaver.from_conn_string(s.checkpoint_db) as cp:
        yield cp


_checkpointer_cm = None
_checkpointer = None


def get_checkpointer() -> SqliteSaver:
    """Process-wide singleton checkpointer for the FastAPI app lifetime."""
    global _checkpointer_cm, _checkpointer
    if _checkpointer is None:
        s = get_settings()
        _checkpointer_cm = SqliteSaver.from_conn_string(s.checkpoint_db)
        _checkpointer = _checkpointer_cm.__enter__()
    return _checkpointer


def close_checkpointer() -> None:
    global _checkpointer_cm, _checkpointer
    if _checkpointer_cm is not None:
        _checkpointer_cm.__exit__(None, None, None)
        _checkpointer_cm = None
        _checkpointer = None
