"""Gmail push notifications via Pub/Sub.

Flow:
  1. Backend boots, registers users.watch on the inbox with a Pub/Sub topic.
  2. Google posts JSON to our /gmail/webhook endpoint whenever new mail arrives.
  3. We diff the historyId, fetch new message ids, and hand them to the graph.

Watch registrations expire after 7 days, so we re-register on each boot.
"""
# Module docstring — explains the push pipeline at a glance and the
# operational gotcha (7-day expiry → re-register on every boot).

from __future__ import annotations
# Lazy annotations — PEP 563.

import base64
# Gmail Pub/Sub envelopes carry their payload as base64-encoded data.
import json
# The decoded payload is JSON: {"emailAddress": ..., "historyId": ...}.
from typing import Any
# `Any` typed-dict values where shape varies by Gmail API response.

from ..config import get_settings
# Two-dot relative import — `app.config` from `app.gmail`.
from .client import gmail_service
# Single-dot relative import for our own `client` module in this package.


def register_watch() -> dict[str, Any] | None:
    # Return is the watch response or None when push is disabled. `| None`
    # is PEP 604 union syntax — cleaner than `Optional[...]`.
    s = get_settings()
    if not s.push_enabled or not s.gmail_pubsub_topic:
        return None
        # Guard: skip silently when push is off. Avoids an unhelpful 400 from
        # Gmail and keeps the boot path tolerant of missing config.
    body = {
        "topicName": s.gmail_pubsub_topic,
        # FQ Pub/Sub topic Google should publish to.
        "labelIds": ["INBOX"],
        # Only watch inbox label so we don't get firehose-volume events.
        "labelFilterAction": "include",
        # `include` means: only push messages that have these labels.
    }
    return gmail_service().users().watch(userId=s.gmail_user_id, body=body).execute()
    # Single fluent call ending in `.execute()` which performs the HTTP call.


def stop_watch() -> None:
    # Tear down the active watch — called from FastAPI shutdown.
    s = get_settings()
    try:
        gmail_service().users().stop(userId=s.gmail_user_id).execute()
    except Exception:
        pass
        # Best-effort shutdown — if Gmail is unreachable at shutdown,
        # there's nothing useful to do; the watch will just expire on its
        # own within 7 days.


def decode_pubsub_envelope(envelope: dict) -> dict | None:
    """Pub/Sub posts {"message": {"data": <base64>, ...}, "subscription": ...}.

    The data payload is JSON: {"emailAddress": str, "historyId": str}.
    """
    # Docstring documents the exact wire format so future readers don't
    # have to dig through Google's docs.
    msg = envelope.get("message") or {}
    # `or {}` handles both missing key and explicit None.
    data = msg.get("data")
    if not data:
        return None
        # Empty/missing data → caller treats as "nothing to do".
    try:
        decoded = base64.b64decode(data).decode("utf-8")
        # Standard base64 here (not URL-safe variant). Decode the bytes to
        # a UTF-8 string for `json.loads`.
        return json.loads(decoded)
    except Exception:
        return None
        # Defensive: malformed payloads are dropped, not propagated. The
        # webhook returns 200 either way so Pub/Sub doesn't retry forever.


def list_new_message_ids_since(history_id: int) -> list[str]:
    """Return ids of messages added since the given historyId."""
    s = get_settings()
    try:
        resp = gmail_service().users().history().list(
            userId=s.gmail_user_id,
            startHistoryId=str(history_id),
            # Gmail wants the watermark as a string even though it's numeric.
            historyTypes=["messageAdded"],
            # Filter to additions only — we don't care about label changes here.
            labelId="INBOX",
            # Limit to inbox to mirror the watch filter.
        ).execute()
    except Exception:
        return []
        # If history.list fails (e.g. watermark too old for Gmail to
        # serve), return empty — caller treats it as "no new ids".
    out: list[str] = []
    for h in resp.get("history", []):
        for added in h.get("messagesAdded", []):
            mid = added.get("message", {}).get("id")
            # Defensive `.get` chain in case the schema is sparse.
            if mid:
                out.append(mid)
    # de-dupe, preserve order
    seen = set()
    # `set` for O(1) membership tests.
    deduped = []
    for m in out:
        if m not in seen:
            seen.add(m)
            deduped.append(m)
            # Preserving insertion order matters because the dashboard
            # processes them in arrival order.
    return deduped
