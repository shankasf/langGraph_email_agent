"""Tiny SQLite layer for dashboard read models.

LangGraph owns agent state (checkpointer + Store). This DB only stores a flat
view of emails so the dashboard can list/sort/filter without replaying graphs.
"""
# Module docstring — clarifies the separation of concerns: this file is *only*
# the read-model. Agent state lives in LangGraph's own SQLite DBs.

from __future__ import annotations
# PEP 563: lazy/string annotations so we can use modern generic syntax even
# on older Python versions and avoid evaluating types at import time.

import sqlite3
# Stdlib SQLite driver. Lightweight, file-backed, perfect for a single-node
# dashboard read-model — no extra service to operate.
import threading
# Stdlib threading primitives. We use a Lock for the DDL bootstrap path so
# concurrent calls to `init_db()` from multiple workers don't race.
from contextlib import contextmanager
# Decorator that turns a generator into a context manager. Lets us write the
# clean `with cursor() as conn:` pattern without a class.
from typing import Any
# `typing.Any` opt-out type — used in function signatures where the row
# values can be any JSON-compatible value (str, int, None, dict, ...).

from .config import get_settings
# Relative import of the cached Settings accessor — used to find the SQLite
# file path.

_lock = threading.Lock()
# Module-level Lock instance. Underscore prefix marks it private. We hold
# it around the DDL execution to make `init_db()` safely re-entrant.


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
# Module-level triple-quoted string holding the full DDL. Storing it as a
# constant (rather than inline) makes the schema visible at a glance and
# easy to diff. `IF NOT EXISTS` makes execution idempotent across boots.
# `priority_rank` is the numeric form of the textual `priority` column, so
# SQL ORDER BY can sort Urgent → Low without a CASE expression.


def _connect() -> sqlite3.Connection:
    # Private helper (leading underscore) returning a configured connection.
    # Centralizing the connection pragmas means every code path uses the
    # same isolation/concurrency setup.
    s = get_settings()
    # Look up the SQLite path lazily — important during testing where the
    # data dir is swapped.
    conn = sqlite3.connect(s.app_db, check_same_thread=False)
    # `check_same_thread=False` is required because the FastAPI worker and
    # background tasks may invoke DB calls from different threads. We
    # serialize access via a single connection-per-call pattern below.
    conn.row_factory = sqlite3.Row
    # `sqlite3.Row` produces row objects that support both index and key
    # access — `row["subject"]` works and `dict(row)` is cheap.
    conn.execute("PRAGMA journal_mode=WAL;")
    # WAL (Write-Ahead Logging) lets readers proceed while a writer is
    # active. Big win for the dashboard's read-heavy access pattern.
    conn.execute("PRAGMA foreign_keys=ON;")
    # Enable FK enforcement — defensive; we don't currently have FKs, but
    # if we add them later this avoids silently broken constraints.
    return conn


def init_db() -> None:
    # Public bootstrap function called once at app startup.
    with _lock:
        # `with`-statement on the Lock: acquires + releases automatically,
        # even on exceptions. Prevents racy concurrent DDL execution.
        conn = _connect()
        try:
            conn.executescript(SCHEMA)
            # `executescript` runs multiple statements separated by `;` in
            # one call — needed because SCHEMA contains both CREATE TABLE
            # and CREATE INDEX statements.
            conn.commit()
            # Persist the schema changes. SQLite implicitly opens a
            # transaction for DDL, so a commit is required.
        finally:
            conn.close()
            # `finally` guarantees we release the connection even if the
            # script execution raises. Avoids file-handle leaks.


@contextmanager
# Decorator turns the generator function below into a context manager so
# callers can use `with cursor() as conn:` for automatic commit/close.
def cursor():
    conn = _connect()
    # Open a fresh connection per call. Cheap with SQLite + WAL, and avoids
    # cross-thread shared-state pitfalls.
    try:
        yield conn
        # Hand control to the `with` block. After it returns, we commit.
        conn.commit()
        # Commit only on success — if the block raises, we skip the commit
        # so the change is rolled back (SQLite auto-rollbacks open txn on close).
    finally:
        conn.close()
        # Always release the connection.


PRIORITY_RANK = {"Urgent": 1, "High": 2, "Normal": 3, "Low": 4}
# Module-level constant dict mapping textual priority → numeric rank.
# `dict` is the canonical key-value mapping type in Python. We materialize
# this once and reuse it for both inserts (initial rank) and updates
# (re-rank when priority changes).


def upsert_email(row: dict[str, Any]) -> None:
    # Public function: insert if new, update if existing (UPSERT). `dict`
    # input shape is convenient for the orchestrator that builds rows.
    row = {**row}
    # Dict-unpacking idiom (`**`) to make a shallow copy. We don't want to
    # mutate the caller's dict when we set `priority_rank` below.
    row["priority_rank"] = PRIORITY_RANK.get(row.get("priority") or "Normal", 4)
    # `.get(key, default)` style: if priority is missing or None, treat as
    # "Normal" → rank 4. Second-arg default 4 covers unknown priority strings.
    cols = [
        "id", "thread_id", "history_id", "from_addr", "to_addr", "subject", "snippet",
        "body", "received_at", "category", "priority", "priority_rank", "needs_reply",
        "reason", "status", "draft", "draft_subject", "sent_message_id", "error", "updated_at",
    ]
    # Explicit column list — used both to build the SQL and to extract
    # values in the same order from `row`. Keeps INSERT and SELECT shapes
    # symmetric and easy to audit.
    placeholders = ",".join(["?"] * len(cols))
    # Build `?,?,?,...` parameter placeholder string. Parameterized queries
    # prevent SQL injection — never concatenate user input into SQL.
    update_set = ",".join([f"{c}=excluded.{c}" for c in cols if c != "id"])
    # SQLite's ON CONFLICT DO UPDATE uses an `excluded` pseudo-table to
    # refer to the row that would have been inserted. We skip `id` because
    # that's the conflict key. f-string formatting for compact SQL fragments.
    sql = (
        f"INSERT INTO emails ({','.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT(id) DO UPDATE SET {update_set}"
    )
    # Parenthesized adjacent string literals auto-concatenate (no `+` needed).
    # Final SQL is a standard UPSERT: insert by id, update on conflict.
    values = [row.get(c) for c in cols]
    # List comprehension to pull values in the same order as `cols`. `.get`
    # returns None for missing keys — matches NULL in SQLite, which is what
    # we want for optional fields like `error`.
    with cursor() as conn:
        # Acquire a connection via our context manager (auto-commit on exit).
        conn.execute(sql, values)
        # Parameterized execute: SQLite substitutes `values` into the `?`
        # placeholders safely.


def update_email(email_id: str, fields: dict[str, Any]) -> None:
    # Partial update — only re-writes the columns the caller specifies.
    if not fields:
        return
        # Early-return guard: no-op when there's nothing to update. Avoids
        # building a malformed `SET ` clause with no assignments.
    if "priority" in fields:
        fields["priority_rank"] = PRIORITY_RANK.get(fields["priority"] or "Normal", 4)
        # Re-derive the numeric rank whenever priority changes so the index
        # stays in sync. Caller doesn't need to know about `priority_rank`.
    sets = ",".join([f"{k}=?" for k in fields])
    # Build `col1=?,col2=?,...` clause from the field names. Column names
    # are trusted (come from our own code), so f-string interpolation is OK.
    values = list(fields.values()) + [email_id]
    # Concatenate `dict.values()` (cast to list) with the WHERE-clause
    # parameter. Order matches the SQL: SET params first, then WHERE param.
    with cursor() as conn:
        conn.execute(f"UPDATE emails SET {sets} WHERE id=?", values)


def get_email(email_id: str) -> dict | None:
    # Return type is `dict | None` — PEP 604 union. None signals "not found"
    # so callers don't need a separate exception path for the common case.
    with cursor() as conn:
        r = conn.execute("SELECT * FROM emails WHERE id=?", (email_id,)).fetchone()
        # `(email_id,)` is a one-element tuple — note the trailing comma,
        # required because `(email_id)` is just a parenthesized expression.
        # `.fetchone()` returns the first row or None.
        return dict(r) if r else None
        # Conditional expression (ternary). `dict(r)` works because we set
        # `row_factory = sqlite3.Row` in `_connect()`.


def list_emails(limit: int = 200) -> list[dict]:
    # Default keyword arg `limit=200` — sensible upper bound for the
    # dashboard table; the route layer also caps it via Query validation.
    with cursor() as conn:
        rs = conn.execute(
            "SELECT * FROM emails ORDER BY priority_rank ASC, received_at DESC LIMIT ?",
            # Sort: highest priority first (rank 1 = Urgent), then newest.
            # This is the exact index we created in SCHEMA, so it's fast.
            (limit,),
        ).fetchall()
        # `.fetchall()` materializes the cursor — small N (<= 1000) so this
        # is fine; for larger queries we'd iterate.
        return [dict(r) for r in rs]
        # List comprehension converting each Row to a plain dict — JSON-
        # serializable for the FastAPI response.
