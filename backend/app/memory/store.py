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
from __future__ import annotations

from typing import Any

from langgraph.store.memory import InMemoryStore

from ..config import get_settings

try:  # langgraph-checkpoint-sqlite ships a sqlite Store on newer versions
    from langgraph.store.sqlite import SqliteStore  # type: ignore
    _HAS_SQLITE_STORE = True
except Exception:
    SqliteStore = None  # type: ignore
    _HAS_SQLITE_STORE = False


_store_cm = None
_store: Any = None


def get_store() -> Any:
    global _store_cm, _store
    if _store is None:
        if _HAS_SQLITE_STORE:
            s = get_settings()
            _store_cm = SqliteStore.from_conn_string(s.store_db)  # type: ignore
            _store = _store_cm.__enter__()
        else:
            _store = InMemoryStore()
    return _store


def close_store() -> None:
    global _store_cm, _store
    if _store_cm is not None:
        _store_cm.__exit__(None, None, None)
    _store_cm = None
    _store = None


# Convenience helpers used by the Drafter and post-send hook.

def mark_thread_replied(thread_id: str, message_id: str, sent_at: int) -> None:
    store = get_store()
    store.put(("sent_replies", thread_id), message_id, {
        "sent_at": sent_at,
        "message_id": message_id,
    })


def has_replied_to_thread(thread_id: str) -> bool:
    store = get_store()
    items = store.search(("sent_replies", thread_id))
    return len(list(items)) > 0


def get_user_prefs() -> dict[str, Any]:
    store = get_store()
    item = store.get(("user_prefs",), "default")
    if not item:
        return {}
    return dict(item.value or {})


def set_user_prefs(prefs: dict[str, Any]) -> None:
    store = get_store()
    store.put(("user_prefs",), "default", prefs)
