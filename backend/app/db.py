"""Tiny SQLite layer for dashboard read models.

LangGraph owns agent state (checkpointer + Store). This DB only stores a flat
view of emails so the dashboard can list/sort/filter without replaying graphs.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from typing import Any

from .config import get_settings

_lock = threading.Lock()


SCHEMA = """
CREATE TABLE IF NOT EXISTS emails (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    history_id INTEGER,
    from_addr TEXT,
    to_addr TEXT,
    subject TEXT,
    snippet TEXT,
    body TEXT,
    received_at INTEGER NOT NULL,
    category TEXT,
    priority TEXT,
    priority_rank INTEGER DEFAULT 4,
    needs_reply INTEGER DEFAULT 0,
    reason TEXT,
    status TEXT DEFAULT 'new',           -- new | triaged | drafted | approved | sent | skipped | error
    draft TEXT,
    draft_subject TEXT,
    sent_message_id TEXT,
    error TEXT,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_emails_priority_rank ON emails(priority_rank, received_at DESC);
CREATE INDEX IF NOT EXISTS idx_emails_status ON emails(status);
CREATE INDEX IF NOT EXISTS idx_emails_received_at ON emails(received_at DESC);
"""


def _connect() -> sqlite3.Connection:
    s = get_settings()
    conn = sqlite3.connect(s.app_db, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    with _lock:
        conn = _connect()
        try:
            conn.executescript(SCHEMA)
            conn.commit()
        finally:
            conn.close()


@contextmanager
def cursor():
    conn = _connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


PRIORITY_RANK = {"Urgent": 1, "High": 2, "Normal": 3, "Low": 4}


def upsert_email(row: dict[str, Any]) -> None:
    row = {**row}
    row["priority_rank"] = PRIORITY_RANK.get(row.get("priority") or "Normal", 4)
    cols = [
        "id", "thread_id", "history_id", "from_addr", "to_addr", "subject", "snippet",
        "body", "received_at", "category", "priority", "priority_rank", "needs_reply",
        "reason", "status", "draft", "draft_subject", "sent_message_id", "error", "updated_at",
    ]
    placeholders = ",".join(["?"] * len(cols))
    update_set = ",".join([f"{c}=excluded.{c}" for c in cols if c != "id"])
    sql = (
        f"INSERT INTO emails ({','.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT(id) DO UPDATE SET {update_set}"
    )
    values = [row.get(c) for c in cols]
    with cursor() as conn:
        conn.execute(sql, values)


def update_email(email_id: str, fields: dict[str, Any]) -> None:
    if not fields:
        return
    if "priority" in fields:
        fields["priority_rank"] = PRIORITY_RANK.get(fields["priority"] or "Normal", 4)
    sets = ",".join([f"{k}=?" for k in fields])
    values = list(fields.values()) + [email_id]
    with cursor() as conn:
        conn.execute(f"UPDATE emails SET {sets} WHERE id=?", values)


def get_email(email_id: str) -> dict | None:
    with cursor() as conn:
        r = conn.execute("SELECT * FROM emails WHERE id=?", (email_id,)).fetchone()
        return dict(r) if r else None


def list_emails(limit: int = 200) -> list[dict]:
    with cursor() as conn:
        rs = conn.execute(
            "SELECT * FROM emails ORDER BY priority_rank ASC, received_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rs]
