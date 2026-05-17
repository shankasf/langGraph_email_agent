"""Thin wrapper around the Gmail REST API.

OAuth is browser-driven (Web application client). The token is persisted to
disk on first callback and reused on every subsequent boot. If the token file
doesn't exist, callers see a NotAuthorizedError; the FastAPI layer turns that
into a 401 + 'Connect Gmail' UX.
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from email.mime.text import MIMEText
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from ..config import get_settings

SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.readonly",
]


class NotAuthorizedError(RuntimeError):
    """Raised when Gmail credentials are missing or unrecoverable."""


@dataclass
class ParsedMessage:
    id: str
    thread_id: str
    history_id: int
    from_addr: str
    to_addr: str
    subject: str
    snippet: str
    body: str
    received_at: int
    label_ids: list[str]


def is_authorized() -> bool:
    s = get_settings()
    return Path(s.gmail_token_file).exists()


def _load_credentials() -> Credentials:
    s = get_settings()
    token_path = Path(s.gmail_token_file)
    if not token_path.exists():
        raise NotAuthorizedError(
            f"Gmail not connected. Token missing at {token_path}. "
            "Visit /api/auth/google/login to authorize."
        )
    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            token_path.write_text(creds.to_json())
        else:
            raise NotAuthorizedError(
                "Gmail token is invalid and cannot be refreshed. Re-authorize at /api/auth/google/login."
            )
    return creds


_service = None


def gmail_service():
    global _service
    if _service is None:
        _service = build("gmail", "v1", credentials=_load_credentials(), cache_discovery=False)
    return _service


def reset_service_cache() -> None:
    """Drop the cached client (called after a fresh OAuth callback)."""
    global _service
    _service = None


def _header(headers: list[dict], name: str) -> str:
    for h in headers:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def _decode_part(part: dict) -> str:
    data = part.get("body", {}).get("data")
    if not data:
        return ""
    return base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="replace")


def _extract_body(payload: dict) -> str:
    if not payload:
        return ""
    if payload.get("mimeType") == "text/plain":
        return _decode_part(payload)
    parts = payload.get("parts") or []
    text_plain = ""
    text_html = ""
    for p in parts:
        mime = p.get("mimeType", "")
        if mime == "text/plain" and not text_plain:
            text_plain = _decode_part(p)
        elif mime == "text/html" and not text_html:
            text_html = _decode_part(p)
        elif mime.startswith("multipart/"):
            text_plain = text_plain or _extract_body(p)
    if text_plain:
        return text_plain
    if text_html:
        return re.sub(r"<[^>]+>", "", text_html)
    return ""


def parse_message(msg: dict) -> ParsedMessage:
    payload = msg.get("payload", {})
    headers = payload.get("headers", [])
    return ParsedMessage(
        id=msg["id"],
        thread_id=msg["threadId"],
        history_id=int(msg.get("historyId") or 0),
        from_addr=_header(headers, "From"),
        to_addr=_header(headers, "To"),
        subject=_header(headers, "Subject"),
        snippet=msg.get("snippet", ""),
        body=_extract_body(payload),
        received_at=int(msg.get("internalDate", 0)) // 1000,
        label_ids=msg.get("labelIds", []) or [],
    )


def list_primary_last_24h(max_results: int = 50) -> list[str]:
    svc = gmail_service()
    s = get_settings()
    query = "category:primary newer_than:1d -in:chats"
    resp = svc.users().messages().list(
        userId=s.gmail_user_id, q=query, maxResults=max_results
    ).execute()
    return [m["id"] for m in resp.get("messages", [])]


def get_message(message_id: str) -> ParsedMessage:
    s = get_settings()
    msg = gmail_service().users().messages().get(
        userId=s.gmail_user_id, id=message_id, format="full"
    ).execute()
    return parse_message(msg)


def get_thread_messages(thread_id: str) -> list[ParsedMessage]:
    s = get_settings()
    t = gmail_service().users().threads().get(
        userId=s.gmail_user_id, id=thread_id, format="full"
    ).execute()
    return [parse_message(m) for m in t.get("messages", [])]


def thread_has_outgoing_from_me(thread_id: str) -> bool:
    for m in get_thread_messages(thread_id):
        if "SENT" in m.label_ids:
            return True
    return False


def send_reply(*, to: str, subject: str, body: str, thread_id: str, in_reply_to_msg_id: str | None = None) -> dict:
    s = get_settings()
    mime = MIMEText(body, "plain", "utf-8")
    mime["to"] = to
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"
    mime["subject"] = subject
    if in_reply_to_msg_id:
        mime["In-Reply-To"] = in_reply_to_msg_id
        mime["References"] = in_reply_to_msg_id
    raw = base64.urlsafe_b64encode(mime.as_bytes()).decode("utf-8")
    body_payload = {"raw": raw, "threadId": thread_id}
    return gmail_service().users().messages().send(
        userId=s.gmail_user_id, body=body_payload
    ).execute()


def get_profile_email() -> str:
    s = get_settings()
    prof = gmail_service().users().getProfile(userId=s.gmail_user_id).execute()
    return prof.get("emailAddress", "")
