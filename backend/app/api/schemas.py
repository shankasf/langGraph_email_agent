"""Pydantic v2 request/response models for the dashboard API."""
# Module docstring — declares the role: this file is only typed I/O models,
# no business logic.

from __future__ import annotations
# PEP 563 — lazy type annotations.

from typing import Optional
# `Optional[X]` is shorthand for `Union[X, None]`. We use it on legacy
# field declarations where it pairs cleanly with `default=None`.

from pydantic import BaseModel, ConfigDict, Field
# `BaseModel` is the Pydantic v2 base class for typed models.
# `ConfigDict` is the v2 typed-dict for `model_config`.
# `Field` attaches metadata (defaults, aliases, descriptions, validators).


class EmailSummary(BaseModel):
    # DTO mirroring the dashboard's row shape. The SQL row is a dict; we
    # use Pydantic to validate and serialize it consistently for the API.
    model_config = ConfigDict(from_attributes=True)
    # `from_attributes=True` (v2's replacement for `orm_mode=True`) tells
    # Pydantic to accept attribute access in addition to dict-style — works
    # well with SQLAlchemy rows and our sqlite3.Row factory.

    id: str
    # Gmail message id — primary key.
    thread_id: str
    from_addr: Optional[str] = None
    # `Optional[str]` + `default=None` = nullable column.
    subject: Optional[str] = None
    snippet: Optional[str] = None
    priority: Optional[str] = None
    category: Optional[str] = None
    needs_reply: Optional[int] = 0
    # Stored as int (SQLite has no bool); 0/1 semantics.
    status: Optional[str] = None
    received_at: int
    # Required: every row has a receive timestamp.
    draft_subject: Optional[str] = None
    draft_body: Optional[str] = Field(default=None, alias="draft")
    # `alias="draft"` — the database column is `draft`, but we expose the
    # field as `draft_body` on the API for clarity.


class ApproveDraftRequest(BaseModel):
    # Request body for POST /api/emails/{id}/approve. All fields optional
    # because the user can approve as-is or with edits.
    draft_subject: Optional[str] = None
    draft_body: Optional[str] = None


class EditDraftRequest(BaseModel):
    # Request body for POST /api/emails/{id}/edit. `body` is required because
    # an edit with no body would be a no-op approval.
    draft_body: str
    draft_subject: Optional[str] = None


class RejectDraftRequest(BaseModel):
    # Request body for POST /api/emails/{id}/reject. `reason` optional —
    # convenience for analytics, doesn't affect routing.
    reason: Optional[str] = None
