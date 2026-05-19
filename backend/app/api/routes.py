"""FastAPI HTTP routes for the dashboard."""
# Module docstring — top-line summary of the file's role.

from __future__ import annotations
# PEP 563 — lazy annotations.

import logging
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status
# `APIRouter` groups related routes.
# `BackgroundTasks` schedules work to run after the response is sent —
# perfect for kicking off ingestion without blocking the HTTP cycle.
# `HTTPException` is FastAPI's typed error.
# `Query` lets us declare typed query-string parameters with validation.
# `Request` exposes the raw request object (used in the webhook).
# `status` is a namespace of HTTP status constants (status.HTTP_404_NOT_FOUND).

from ..agents import runner
from ..agents.graph import get_graph, make_thread_config
from ..config import get_settings
from ..db import get_email, list_emails
from ..gmail import client as gmail_client
from ..gmail import watch as gmail_watch
from ..services.orchestrator import ingest_message_ids
from .schemas import ApproveDraftRequest, EditDraftRequest, RejectDraftRequest
# Local module imports — names are concrete so call sites stay short.

logger = logging.getLogger(__name__)
router = APIRouter()
# No prefix here — endpoints declare their own /api/... paths individually.


@router.get("/api/health")
async def health() -> dict[str, Any]:
    # Liveness probe + connected-user surfacing. Async because the Gmail
    # call may take a couple of hundred ms.
    try:
        email = gmail_client.get_profile_email()
    except Exception as e:
        logger.warning("Profile fetch failed: %s", e)
        email = None
        # Don't 500 the health check — return None so the UI can prompt
        # the user to reconnect.
    return {"status": "ok", "user": email}


@router.get("/api/emails")
async def get_emails(limit: int = Query(default=200, ge=1, le=1000)) -> list[dict[str, Any]]:
    # `Query(default=200, ge=1, le=1000)` — FastAPI uses these bounds for
    # validation: outside the range → 422 Unprocessable Entity. No manual
    # bounds-checking needed.
    return list_emails(limit=limit)


@router.get("/api/emails/{email_id}")
async def get_email_by_id(email_id: str) -> dict[str, Any]:
    # `{email_id}` is a path parameter — FastAPI binds it to the function arg.
    row = get_email(email_id)
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="email not found")
    return row


@router.get("/api/emails/{email_id}/state")
async def get_email_state(email_id: str) -> dict[str, Any]:
    state = await runner.get_thread_state(email_id)
    # `await` because get_thread_state offloads the blocking get_state call
    # to a worker thread internally.
    if state is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no graph state")
    return state


@router.get("/api/graph/topology")
async def get_graph_topology() -> dict[str, Any]:
    """Static topology of the multi-agent graph for the /agents UI."""
    # Returns a static node + edge description for the visualization page.
    # Kept hand-written (rather than introspected) because LangGraph's
    # introspection API doesn't include human-friendly node descriptions.
    nodes = [
        {"id": "__start__", "label": "START", "kind": "control",
         "description": "Entry point. Every email starts here."},
        {"id": "supervisor", "label": "Supervisor", "kind": "router",
         "description": "Routes to the next specialist based on state (triage/drafter/critic/human) or ends the run."},
        {"id": "triage", "label": "Triage", "kind": "llm",
         "description": "Classifier LLM: category, priority, needs_reply, reason, confidence."},
        {"id": "drafter", "label": "Drafter", "kind": "llm",
         "description": "Generates a reply draft tuned to tone preferences. Skips if the thread already has an outgoing reply."},
        {"id": "critic", "label": "Critic", "kind": "llm",
         "description": "Reviews the draft for hallucinations, tone, coverage. Approves only if score >= 0.75 and no issues."},
        {"id": "human", "label": "Human", "kind": "interrupt",
         "description": "Pauses for approve / edit / reject. On approve, sends via Gmail."},
        {"id": "__end__", "label": "END", "kind": "control",
         "description": "Terminal state — sent, skipped, or errored."},
    ]
    # List of dicts — directly serializable. `kind` lets the frontend pick
    # an icon/color per node type.
    edges = [
        {"source": "__start__", "target": "supervisor", "label": ""},
        {"source": "supervisor", "target": "triage", "label": "no triage yet"},
        {"source": "triage", "target": "supervisor", "label": ""},
        {"source": "supervisor", "target": "drafter", "label": "needs_reply"},
        {"source": "supervisor", "target": "__end__", "label": "skip (no reply)"},
        {"source": "drafter", "target": "supervisor", "label": ""},
        {"source": "drafter", "target": "__end__", "label": "already replied"},
        {"source": "supervisor", "target": "critic", "label": "review draft"},
        {"source": "critic", "target": "supervisor", "label": ""},
        {"source": "supervisor", "target": "drafter", "label": "critic retry"},
        {"source": "supervisor", "target": "human", "label": "approved"},
        {"source": "human", "target": "__end__", "label": "sent / rejected"},
        {"source": "human", "target": "critic", "label": "edited"},
    ]
    return {"nodes": nodes, "edges": edges}


@router.get("/api/graph/history/{email_id}")
async def get_graph_history(email_id: str) -> dict[str, Any]:
    """Checkpoint history for a single email's thread, in chronological order."""
    graph = get_graph()
    config = make_thread_config(email_id)
    try:
        snapshots = list(graph.get_state_history(config))
        # `get_state_history` returns an iterable of StateSnapshot newest
        # first. We materialize so we can iterate twice (reverse + slice).
    except Exception as e:
        logger.exception("history fetch failed for %s: %s", email_id, e)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))

    steps: list[dict[str, Any]] = []
    for snap in reversed(snapshots):
        # `reversed(...)` because we want chronological (oldest first)
        # output even though the source is newest-first.
        values = dict(snap.values) if snap and snap.values else {}
        meta = getattr(snap, "metadata", {}) or {}
        # `getattr(obj, name, default)` is the safe-attr pattern. `or {}`
        # handles the unusual case where metadata exists but is None.
        next_nodes = list(getattr(snap, "next", ()) or ())
        tasks = []
        for t in getattr(snap, "tasks", ()) or ():
            tasks.append({
                "name": getattr(t, "name", None),
                "interrupts": [getattr(i, "value", None) for i in (getattr(t, "interrupts", ()) or ())],
                # Nested list-comp pulling out the interrupt payloads —
                # used by the UI to show the "awaiting human decision" panel.
            })
        steps.append({
            "step": meta.get("step"),
            "source": meta.get("source"),
            "writes": meta.get("writes"),
            "next": next_nodes,
            "tasks": tasks,
            "status": values.get("status"),
            "skip_reason": values.get("skip_reason"),
            "triage": values.get("triage"),
            "draft": values.get("draft"),
            "critic": values.get("critic"),
            "critic_attempts": values.get("critic_attempts"),
            "sent_message_id": values.get("sent_message_id"),
            "error": values.get("error"),
        })

    # Defensive dedupe: legacy threads accumulated checkpoints from multiple
    # runs before reset_thread was wired in. Slice from the last "input" entry
    # (the marker for the most-recent run's start) so the UI only sees the
    # latest run.
    last_input_idx = None
    for i, s in enumerate(steps):
        # `enumerate` yields (index, value) tuples — Pythonic way to track
        # position while iterating.
        if s.get("source") == "input":
            last_input_idx = i
    if last_input_idx is not None:
        steps = steps[last_input_idx:]
        # Slice from the last input marker onwards — keeps only the most
        # recent run's snapshots.

    return {"email_id": email_id, "steps": steps}


@router.post("/api/emails/{email_id}/approve")
async def approve_draft(email_id: str, payload: ApproveDraftRequest) -> dict[str, Any]:
    # `payload: ApproveDraftRequest` — FastAPI deserializes the JSON body
    # into the Pydantic model and validates it. 422 if it doesn't match.
    decision: dict[str, Any] = {"action": "approve"}
    if payload.draft_subject is not None:
        decision["draft_subject"] = payload.draft_subject
    if payload.draft_body is not None:
        decision["draft_body"] = payload.draft_body
        # We only add fields the user actually supplied — lets the human
        # node fall back to the original draft fields cleanly.
    try:
        return await runner.resume_with_human_decision(email_id, decision)
        # `await` on the runner — it offloads the blocking graph.invoke
        # call to a worker thread under the hood.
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
async def manual_refresh(
    background: BackgroundTasks,
    # `BackgroundTasks` is dependency-injected by FastAPI. Schedules work
    # to run after the HTTP response is sent.
    max_results: int = Query(default=10, ge=1, le=10),
    days: int = Query(default=14, ge=1, le=90),
) -> dict[str, Any]:
    try:
        ids = gmail_client.list_inbox_recent(max_results=max_results, days=days)
    except Exception as e:
        logger.exception("manual refresh failed: %s", e)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
        # 502 because the failure is upstream (Gmail), not ours.
    new_ids = [mid for mid in ids if not get_email(mid)]
    # List comprehension filtering ids we don't already have in the DB.
    if new_ids:
        background.add_task(ingest_message_ids, new_ids)
        # Fire-and-forget: the HTTP response returns immediately with the
        # queue size; ingestion proceeds in the background.
    return {"fetched": len(ids), "queued": len(new_ids)}


@router.post("/gmail/webhook")
async def gmail_webhook(
    request: Request,
    background: BackgroundTasks,
    token: str | None = Query(default=None),
) -> dict[str, Any]:
    # Endpoint Google posts to when new mail arrives. Token in query string
    # is a shared secret — cheap auth since Pub/Sub push doesn't carry
    # our credentials.
    settings = get_settings()
    if not token or token != settings.gmail_webhook_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="bad token")
    try:
        envelope = await request.json()
        # `await request.json()` parses the body.
    except Exception:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid JSON")
    decoded = gmail_watch.decode_pubsub_envelope(envelope or {})
    if not decoded:
        return {"ok": True, "queued": 0}
        # Empty/garbled payload — acknowledge with 200 so Pub/Sub doesn't
        # retry forever.
    history_id = decoded.get("historyId")
    if not history_id:
        return {"ok": True, "queued": 0}
    try:
        ids = gmail_watch.list_new_message_ids_since(int(history_id))
    except Exception as e:
        logger.exception("history lookup failed: %s", e)
        return {"ok": True, "queued": 0}
        # Same "ack but skip" pattern — avoids Pub/Sub retry storms when
        # Gmail itself is having a bad time.
    new_ids = [mid for mid in ids if not get_email(mid)]
    if new_ids:
        background.add_task(ingest_message_ids, new_ids)
    return {"ok": True, "queued": len(new_ids)}
