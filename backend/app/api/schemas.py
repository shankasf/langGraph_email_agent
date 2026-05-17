"""Pydantic v2 request/response models for the dashboard API."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class EmailSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    thread_id: str
    from_addr: Optional[str] = None
    subject: Optional[str] = None
    snippet: Optional[str] = None
    priority: Optional[str] = None
    category: Optional[str] = None
    needs_reply: Optional[int] = 0
    status: Optional[str] = None
    received_at: int
    draft_subject: Optional[str] = None
    draft_body: Optional[str] = Field(default=None, alias="draft")


class ApproveDraftRequest(BaseModel):
    draft_subject: Optional[str] = None
    draft_body: Optional[str] = None


class EditDraftRequest(BaseModel):
    draft_body: str
    draft_subject: Optional[str] = None


class RejectDraftRequest(BaseModel):
    reason: Optional[str] = None
