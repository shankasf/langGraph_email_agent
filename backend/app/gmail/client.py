"""Thin wrapper around the Gmail REST API.

OAuth is browser-driven (Web application client). The token is persisted to
disk on first callback and reused on every subsequent boot. If the token file
doesn't exist, callers see a NotAuthorizedError; the FastAPI layer turns that
into a 401 + 'Connect Gmail' UX.
"""
# Module docstring — documents the auth model and the contract callers rely on.

from __future__ import annotations
# PEP 563: lazy annotations so we can reference forward types and modern
# generic syntax (`list[str]`) on older Pythons without runtime cost.

import base64
# Stdlib base64. Gmail encodes message bodies and the outbound MIME we send
# as base64-URL — we need both decode and encode helpers below.
import re
# Regex for stripping HTML tags when the email body is HTML-only.
from dataclasses import dataclass
# `dataclass` decorator generates `__init__`, `__repr__`, `__eq__` from the
# class's annotated attributes — perfect for an immutable-ish DTO.
from email.mime.text import MIMEText
# MIME builder for outgoing replies. We send plain text only, so this is
# enough — no multipart machinery needed.
from pathlib import Path
# Path objects make file-existence checks and reads readable.

from google.auth.transport.requests import Request
# Used by `creds.refresh(Request())` to perform the token-refresh HTTP call.
from google.oauth2.credentials import Credentials
# `Credentials` represents an OAuth user token (access + refresh tokens).
from googleapiclient.discovery import build
# `build("gmail", "v1", ...)` constructs a strongly-typed Gmail service.

from ..config import get_settings
# `..` is a two-dot relative import (PEP 328) — goes up one package level
# to reach `app.config` from `app.gmail`.

SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    # `gmail.modify` lets us add/remove labels and change read state.
    "https://www.googleapis.com/auth/gmail.send",
    # `gmail.send` is required to send replies.
    "https://www.googleapis.com/auth/gmail.readonly",
    # `gmail.readonly` is implied by modify but keeping it explicit makes
    # the consent screen list it.
]
# Module-level constant scopes list. Google's OAuth consent screen shows
# these to the user. Order matters for token caching: changing this list
# invalidates the previously-issued token.


class NotAuthorizedError(RuntimeError):
    """Raised when Gmail credentials are missing or unrecoverable."""
    # Custom exception subclassing `RuntimeError`. We define our own type so
    # the FastAPI layer can `except NotAuthorizedError` specifically and
    # convert it to a 401 response.


@dataclass
# `@dataclass` decorator: auto-generates an __init__ taking these fields in
# order, plus a sensible __repr__ — saves writing boilerplate.
class ParsedMessage:
    id: str
    # Gmail message id (`Message.id`). Used as the primary key everywhere.
    thread_id: str
    # Conversation/thread id. Multiple messages can share one thread.
    history_id: int
    # Mailbox history watermark — used by push notifications to diff state.
    from_addr: str
    # The raw `From:` header value (display name + email).
    to_addr: str
    # The raw `To:` header value.
    subject: str
    # The `Subject:` header — used for matching `Re:` prefixes on replies.
    snippet: str
    # Short preview Gmail itself generates.
    body: str
    # Decoded plain-text body. May be empty if the message is HTML-only and
    # we can't parse it.
    received_at: int
    # Unix-epoch seconds when Gmail received the message.
    label_ids: list[str]
    # Gmail labels on the message — we look for SENT to detect outbound copies.


def is_authorized() -> bool:
    # Returns whether the token file is present on disk. Cheap check used
    # by the poller to wait quietly until the user has connected Gmail.
    s = get_settings()
    return Path(s.gmail_token_file).exists()
    # `Path.exists()` returns bool; the function inherits that type cleanly.


def _load_credentials() -> Credentials:
    # Private helper that loads (and refreshes if needed) OAuth credentials.
    # Raises NotAuthorizedError when the token is missing or unrecoverable.
    s = get_settings()
    token_path = Path(s.gmail_token_file)
    if not token_path.exists():
        # Fail fast with a typed exception so the UI can prompt the user.
        raise NotAuthorizedError(
            f"Gmail not connected. Token missing at {token_path}. "
            # f-strings (PEP 498) — efficient string interpolation.
            "Visit /api/auth/google/login to authorize."
        )
    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    # Loads the JSON token blob written by the OAuth callback.
    if not creds.valid:
        # `creds.valid` is True only when the access token is non-empty AND
        # not expired. We try to refresh; otherwise we tell the user to
        # re-authorize.
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            # Performs the refresh exchange via google.auth's HTTP transport.
            token_path.write_text(creds.to_json())
            # Persist the refreshed token so subsequent boots reuse it.
        else:
            raise NotAuthorizedError(
                "Gmail token is invalid and cannot be refreshed. Re-authorize at /api/auth/google/login."
            )
    return creds


_service = None
# Module-level singleton holding the built Gmail service client. None until
# first access; built lazily.


def gmail_service():
    global _service
    # `global` allows rebinding the module-level `_service`. Without it,
    # `_service = ...` would create a function-local.
    if _service is None:
        _service = build("gmail", "v1", credentials=_load_credentials(), cache_discovery=False)
        # `cache_discovery=False` avoids writing the discovery document to
        # the filesystem cache — important inside read-only containers.
    return _service


def reset_service_cache() -> None:
    """Drop the cached client (called after a fresh OAuth callback)."""
    # We need this because the cached `_service` holds the old (or absent)
    # credentials. After a successful OAuth callback we must rebuild it.
    global _service
    _service = None


def _header(headers: list[dict], name: str) -> str:
    # Helper: case-insensitive header lookup. Gmail returns headers as a
    # list of `{name, value}` dicts, not a mapping, so we iterate.
    for h in headers:
        if h.get("name", "").lower() == name.lower():
            # `.lower()` on both sides for case-insensitivity (HTTP headers
            # are case-insensitive per RFC 7230).
            return h.get("value", "")
    return ""
    # Empty string fallback so callers can do `.strip()`, .startswith()`
    # safely without a None check.


def _decode_part(part: dict) -> str:
    # Decodes one MIME part's `body.data` field (Gmail's base64-URL form).
    data = part.get("body", {}).get("data")
    # Nested `.get` with `{}` default — avoids `KeyError` when intermediate
    # keys are missing.
    if not data:
        return ""
    return base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="replace")
    # Gmail's base64-URL strips padding. We append `==` so the decoder
    # always has enough — extra padding is harmless. `errors="replace"`
    # substitutes invalid bytes with U+FFFD instead of raising.


def _extract_body(payload: dict) -> str:
    # Recursive descent over MIME payload tree. Gmail payloads can be
    # nested (`multipart/alternative` containing `text/plain` + `text/html`).
    if not payload:
        return ""
    if payload.get("mimeType") == "text/plain":
        return _decode_part(payload)
        # Easy case: payload is the body itself.
    parts = payload.get("parts") or []
    # `or []` guards against `parts` being None (rather than missing).
    text_plain = ""
    text_html = ""
    for p in parts:
        mime = p.get("mimeType", "")
        if mime == "text/plain" and not text_plain:
            text_plain = _decode_part(p)
            # Take the first text/plain we encounter.
        elif mime == "text/html" and not text_html:
            text_html = _decode_part(p)
            # Same for HTML — used as a fallback if no plain part exists.
        elif mime.startswith("multipart/"):
            text_plain = text_plain or _extract_body(p)
            # Recurse into nested multiparts; `or` short-circuits so we
            # don't re-recurse once we've already found plain text.
    if text_plain:
        return text_plain
    if text_html:
        return re.sub(r"<[^>]+>", "", text_html)
        # Regex strip of tags. Not a robust HTML parser, but good enough
        # for the LLM consumer — it just needs the prose.
    return ""


def parse_message(msg: dict) -> ParsedMessage:
    # Converts a raw Gmail message dict into our typed DTO.
    payload = msg.get("payload", {})
    headers = payload.get("headers", [])
    return ParsedMessage(
        id=msg["id"],
        # Direct dict-key access — Gmail guarantees this field on full-format
        # messages, so missing it is a programmer error.
        thread_id=msg["threadId"],
        history_id=int(msg.get("historyId") or 0),
        # Gmail returns `historyId` as a string; we coerce to int. `or 0`
        # handles the None case from `.get`.
        from_addr=_header(headers, "From"),
        to_addr=_header(headers, "To"),
        subject=_header(headers, "Subject"),
        snippet=msg.get("snippet", ""),
        body=_extract_body(payload),
        received_at=int(msg.get("internalDate", 0)) // 1000,
        # `internalDate` is milliseconds; we want seconds → integer-divide.
        label_ids=msg.get("labelIds", []) or [],
        # Double-guard: missing key → [], also None → []. Defensive against
        # API quirks.
    )


def list_primary_last_24h(max_results: int = 50) -> list[str]:
    # Returns message ids in the user's Primary category from the last day.
    # Used by the poller's hot path — keep query narrow to limit API quota.
    svc = gmail_service()
    s = get_settings()
    query = "category:primary newer_than:1d -in:chats"
    # Gmail search syntax. `-in:chats` excludes Hangouts conversations.
    resp = svc.users().messages().list(
        userId=s.gmail_user_id, q=query, maxResults=max_results
    ).execute()
    # The Gmail client returns a request object; `.execute()` performs the HTTP call.
    return [m["id"] for m in resp.get("messages", [])]
    # List comprehension over the response messages list, extracting ids.


def list_inbox_recent(max_results: int = 100, days: int = 7) -> list[str]:
    """Broader inbox listing used for manual refresh / initial backfill.

    Includes all inbox categories (Primary, Updates, Promotions, Social,
    Forums) but excludes chats, trash, and spam. Pages until either
    `max_results` is reached or Gmail has no more results.
    """
    # Docstring documents the query semantics so callers know what they get.
    svc = gmail_service()
    s = get_settings()
    query = f"in:inbox -in:chats newer_than:{days}d"
    # f-string interpolation of `days` — fine because it's an int controlled
    # by the caller (FastAPI Query validation limits the range upstream).
    ids: list[str] = []
    # Annotated empty list. Annotation isn't required but documents intent.
    page_token: str | None = None
    # Token starts None for the first request; subsequent pages reuse it.
    while len(ids) < max_results:
        # Stop as soon as we have enough.
        page_size = min(100, max_results - len(ids))
        # Gmail caps per-page at 100; we also cap by what we still need.
        resp = svc.users().messages().list(
            userId=s.gmail_user_id,
            q=query,
            maxResults=page_size,
            pageToken=page_token,
        ).execute()
        ids.extend(m["id"] for m in resp.get("messages", []))
        # `.extend` with a generator expression — flat list of all ids so far.
        page_token = resp.get("nextPageToken")
        # Gmail omits `nextPageToken` on the last page; `.get` → None.
        if not page_token:
            break
            # No more pages — stop the loop early even if we haven't filled.
    return ids


def get_message(message_id: str) -> ParsedMessage:
    # Single-message fetch in full format (full headers + body).
    s = get_settings()
    msg = gmail_service().users().messages().get(
        userId=s.gmail_user_id, id=message_id, format="full"
    ).execute()
    return parse_message(msg)


def get_thread_messages(thread_id: str) -> list[ParsedMessage]:
    # All messages in a conversation, used to detect prior outbound replies.
    s = get_settings()
    t = gmail_service().users().threads().get(
        userId=s.gmail_user_id, id=thread_id, format="full"
    ).execute()
    return [parse_message(m) for m in t.get("messages", [])]


def thread_has_outgoing_from_me(thread_id: str) -> bool:
    # Returns True if any message in this thread carries the SENT label —
    # i.e., we already replied. Drafter uses this to avoid double-sending.
    for m in get_thread_messages(thread_id):
        if "SENT" in m.label_ids:
            return True
    return False
    # Implicit: if the loop completes without returning, no SENT label found.


def send_reply(*, to: str, subject: str, body: str, thread_id: str, in_reply_to_msg_id: str | None = None) -> dict:
    # `*,` makes every following argument keyword-only (PEP 3102) — the
    # call site reads more clearly and resists positional-order bugs.
    s = get_settings()
    mime = MIMEText(body, "plain", "utf-8")
    # Plain-text MIME with UTF-8 charset. Markdown / HTML would require
    # multipart, which we explicitly don't want here.
    mime["to"] = to
    # `MIMEText` supports dict-style header assignment.
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"
        # Ensure subject has the Re: prefix conventional for replies.
    mime["subject"] = subject
    if in_reply_to_msg_id:
        mime["In-Reply-To"] = in_reply_to_msg_id
        # RFC 5322 header that ties the reply to the parent message id —
        # most clients use this to thread conversations correctly.
        mime["References"] = in_reply_to_msg_id
        # `References` accumulates the message-id chain; minimal viable
        # form is the single immediate parent.
    raw = base64.urlsafe_b64encode(mime.as_bytes()).decode("utf-8")
    # Gmail wants a base64-URL-encoded RFC822 blob in the `raw` field.
    body_payload = {"raw": raw, "threadId": thread_id}
    # `threadId` makes the new message land in the same conversation.
    return gmail_service().users().messages().send(
        userId=s.gmail_user_id, body=body_payload
    ).execute()


def get_profile_email() -> str:
    # Returns the authenticated user's primary email — used by /api/health
    # and the connection-status panel in the UI.
    s = get_settings()
    prof = gmail_service().users().getProfile(userId=s.gmail_user_id).execute()
    return prof.get("emailAddress", "")
