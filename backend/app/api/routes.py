"""FastAPI HTTP routes for the dashboard."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status

from ..agents import runner
from ..config import get_settings
from ..db import get_email, list_emails
from ..gmail import client as gmail_client
from ..gmail import watch as gmail_watch
from ..services.orchestrator import ingest_message_ids
from .schemas import ApproveDraftRequest, EditDraftRequest, RejectDraftRequest

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/api/health")
async def health() -> dict[str, Any]:
    try:
        email = gmail_client.get_profile_email()
    except Exception as e:
        logger.warning("Profile fetch failed: %s", e)
        email = None
    return {"status": "ok", "user": email}


@router.get("/api/emails")
async def get_emails(limit: int = Query(default=200, ge=1, le=1000)) -> list[dict[str, Any]]:
    return list_emails(limit=limit)


@router.get("/api/emails/{email_id}")
async def get_email_by_id(email_id: str) -> dict[str, Any]:
    row = get_email(email_id)
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="email not found")
    return row


@router.get("/api/emails/{email_id}/state")
async def get_email_state(email_id: str) -> dict[str, Any]:
    state = await runner.get_thread_state(email_id)
    if state is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no graph state")
    return state


@router.post("/api/emails/{email_id}/approve")
async def approve_draft(email_id: str, payload: ApproveDraftRequest) -> dict[str, Any]:
    decision: dict[str, Any] = {"action": "approve"}
    if payload.draft_subject is not None:
        decision["draft_subject"] = payload.draft_subject
    if payload.draft_body is not None:
        decision["draft_body"] = payload.draft_body
    try:
        return await runner.resume_with_human_decision(email_id, decision)
    except Exception as e:
        logger.exception("approve failed for %s: %s", email_id, e)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/api/emails/{email_id}/edit")
async def edit_draft(email_id: str, payload: EditDraftRequest) -> dict[str, Any]:
    decision = {
        "action": "edit",
        "draft_body": payload.draft_body,
        "draft_subject": payload.draft_subject,
    }
    try:
        return await runner.resume_with_human_decision(email_id, decision)
    except Exception as e:
        logger.exception("edit failed for %s: %s", email_id, e)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/api/emails/{email_id}/reject")
async def reject_draft(email_id: str, payload: RejectDraftRequest) -> dict[str, Any]:
    decision = {"action": "reject", "reason": payload.reason}
    try:
        return await runner.resume_with_human_decision(email_id, decision)
    except Exception as e:
        logger.exception("reject failed for %s: %s", email_id, e)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/api/refresh")
async def manual_refresh(background: BackgroundTasks) -> dict[str, Any]:
    try:
        ids = gmail_client.list_primary_last_24h()
    except Exception as e:
        logger.exception("manual refresh failed: %s", e)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
    new_ids = [mid for mid in ids if not get_email(mid)]
    if new_ids:
        background.add_task(ingest_message_ids, new_ids)
    return {"fetched": len(ids), "queued": len(new_ids)}


@router.post("/gmail/webhook")
async def gmail_webhook(
    request: Request,
    background: BackgroundTasks,
    token: str | None = Query(default=None),
) -> dict[str, Any]:
    settings = get_settings()
    if not token or token != settings.gmail_webhook_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="bad token")
    try:
        envelope = await request.json()
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid JSON")
    decoded = gmail_watch.decode_pubsub_envelope(envelope or {})
    if not decoded:
        return {"ok": True, "queued": 0}
    history_id = decoded.get("historyId")
    if not history_id:
        return {"ok": True, "queued": 0}
    try:
        ids = gmail_watch.list_new_message_ids_since(int(history_id))
    except Exception as e:
        logger.exception("history lookup failed: %s", e)
        return {"ok": True, "queued": 0}
    new_ids = [mid for mid in ids if not get_email(mid)]
    if new_ids:
        background.add_task(ingest_message_ids, new_ids)
    return {"ok": True, "queued": len(new_ids)}
