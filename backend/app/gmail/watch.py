"""Gmail push notifications via Pub/Sub.

Flow:
  1. Backend boots, registers users.watch on the inbox with a Pub/Sub topic.
  2. Google posts JSON to our /gmail/webhook endpoint whenever new mail arrives.
  3. We diff the historyId, fetch new message ids, and hand them to the graph.

Watch registrations expire after 7 days, so we re-register on each boot.
"""
from __future__ import annotations

import base64
import json
from typing import Any

from ..config import get_settings
from .client import gmail_service


def register_watch() -> dict[str, Any] | None:
    s = get_settings()
    if not s.push_enabled or not s.gmail_pubsub_topic:
        return None
    body = {
        "topicName": s.gmail_pubsub_topic,
        "labelIds": ["INBOX"],
        "labelFilterAction": "include",
    }
    return gmail_service().users().watch(userId=s.gmail_user_id, body=body).execute()


def stop_watch() -> None:
    s = get_settings()
    try:
        gmail_service().users().stop(userId=s.gmail_user_id).execute()
    except Exception:
        pass


def decode_pubsub_envelope(envelope: dict) -> dict | None:
    """Pub/Sub posts {"message": {"data": <base64>, ...}, "subscription": ...}.

    The data payload is JSON: {"emailAddress": str, "historyId": str}.
    """
    msg = envelope.get("message") or {}
    data = msg.get("data")
    if not data:
        return None
    try:
        decoded = base64.b64decode(data).decode("utf-8")
        return json.loads(decoded)
    except Exception:
        return None


def list_new_message_ids_since(history_id: int) -> list[str]:
    """Return ids of messages added since the given historyId."""
    s = get_settings()
    try:
        resp = gmail_service().users().history().list(
            userId=s.gmail_user_id,
            startHistoryId=str(history_id),
            historyTypes=["messageAdded"],
            labelId="INBOX",
        ).execute()
    except Exception:
        return []
    out: list[str] = []
    for h in resp.get("history", []):
        for added in h.get("messagesAdded", []):
            mid = added.get("message", {}).get("id")
            if mid:
                out.append(mid)
    # de-dupe, preserve order
    seen = set()
    deduped = []
    for m in out:
        if m not in seen:
            seen.add(m)
            deduped.append(m)
    return deduped
