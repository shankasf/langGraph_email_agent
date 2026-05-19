"""Long-term memory: LangGraph Store.

Namespaces used:
  ("sent_replies", <gmail_thread_id>) -> {"sent_at": int, "message_id": str}
    Source of truth for "have we already replied to this thread?". Drafter
    checks this before generating a draft.
  ("user_prefs", "default") -> {"tone": str, "signature": str, ...}
    User-level preferences that should persist across email threads.
  ("draft_history", <email_id>) -> {"versions": [...]}
    Optional audit log of draft revisions for a given email.

We prefer the SQLite Store if available, otherwise fall back to InMemoryStore
so the system still runs in environments without the sqlite extension.
"""
# Module docstring enumerating every namespace this file owns — central
# reference so future contributors don't have to grep for store keys.

from __future__ import annotations
# PEP 563 — lazy annotations.

from typing import Any
# `Any` for the loose dict shapes coming in and out of the Store.

from langgraph.store.memory import InMemoryStore
# Fallback in-memory implementation. Used when the SQLite extension isn't
# available, e.g. in stripped-down container images.

from ..config import get_settings

try:  # langgraph-checkpoint-sqlite ships a sqlite Store on newer versions
    from langgraph.store.sqlite import SqliteStore  # type: ignore
    # `try/except` import: SqliteStore is optional. The `# type: ignore`
    # silences a mypy complaint because the symbol may not exist.
    _HAS_SQLITE_STORE = True
except Exception:
    SqliteStore = None  # type: ignore
    # Binding `None` here is a sentinel; we won't actually use the symbol
    # when `_HAS_SQLITE_STORE` is False.
    _HAS_SQLITE_STORE = False


_store_cm = None
# Module-level context-manager handle (SqliteStore is a context manager).
# Holding it lets us call `__exit__` cleanly at shutdown.
_store: Any = None
# Module-level cached store instance.


def get_store() -> Any:
    global _store_cm, _store
    if _store is None:
        if _HAS_SQLITE_STORE:
            s = get_settings()
            _store_cm = SqliteStore.from_conn_string(s.store_db)  # type: ignore
            # SqliteStore is a context manager — we manually open it via
            # `__enter__` so the lifetime is process-wide.
            _store = _store_cm.__enter__()
        else:
            _store = InMemoryStore()
            # In-memory fallback — fine for single-process runs; data is
            # lost on restart, but tests and dev still work.
    return _store


def close_store() -> None:
    global _store_cm, _store
    if _store_cm is not None:
        _store_cm.__exit__(None, None, None)
        # Pass three Nones to indicate "no exception" — protocol expected
        # by context managers.
    _store_cm = None
    _store = None


# Convenience helpers used by the Drafter and post-send hook.

def mark_thread_replied(thread_id: str, message_id: str, sent_at: int) -> None:
    store = get_store()
    store.put(("sent_replies", thread_id), message_id, {
        # `put(namespace, key, value)` — namespace is a tuple identifying
        # the bucket, key is the unique id within it, value is the payload.
        "sent_at": sent_at,
        "message_id": message_id,
    })


def has_replied_to_thread(thread_id: str) -> bool:
    store = get_store()
    items = store.search(("sent_replies", thread_id))
    # `search(namespace)` returns an iterable of items under that namespace.
    return len(list(items)) > 0
    # `list(...)` materializes the iterable so we can count it. Empty → False.


def get_user_prefs() -> dict[str, Any]:
    store = get_store()
    item = store.get(("user_prefs",), "default")
    # Single-element tuple `("user_prefs",)` — the trailing comma makes it
    # a tuple. Without the comma, it's a parenthesized string.
    if not item:
        return {}
        # Empty dict as default — drafter expects a dict so it can `.get`.
    return dict(item.value or {})
    # `item.value` may be None on legacy entries; `or {}` normalizes.


def set_user_prefs(prefs: dict[str, Any]) -> None:
    store = get_store()
    store.put(("user_prefs",), "default", prefs)
