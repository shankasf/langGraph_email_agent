"""Google OAuth2 Web-application flow for connecting a Gmail account."""
# Module docstring — clarifies the OAuth client type (Web-application, not
# Desktop/Installed) because the redirect URL machinery differs.

from __future__ import annotations
# PEP 563 — lazy annotations.

import logging
import secrets
# `secrets` for cryptographically strong random tokens — used for the OAuth
# `state` parameter (CSRF protection on the redirect callback).
from pathlib import Path
# Path object for handling the token file location.

from fastapi import APIRouter, HTTPException, Query, Request
# `APIRouter` lets us bundle related routes; mounted under a prefix below.
# `HTTPException` is FastAPI's typed 4xx/5xx error.
# `Query` declares query-string parameters with metadata.
# `Request` is the raw request object; we don't actually use the body, but
# the signature documents it as a real HTTP context.
from fastapi.responses import RedirectResponse
# Returned for both the initial login (→ Google) and the callback (→ home).

from ..config import get_settings
from ..gmail import client as gmail_client

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth/google", tags=["auth"])
# Module-level router. `prefix` adds the path stem to every route; `tags`
# groups them in the auto-generated OpenAPI docs.

# state -> PKCE code_verifier. Lives only for the lifetime of the process —
# fine for single-user dev/demo. PKCE is enabled by default in newer
# google-auth-oauthlib, so we MUST persist the verifier between /login and
# /callback or token exchange fails with "Missing code verifier".
_pending_states: dict[str, str] = {}
# In-memory dict mapping the random state string to its PKCE verifier.
# Module-level (singleton) is acceptable here because the auth flow is
# single-user; a multi-user system would back this with Redis/DB.


def _build_flow():
    from google_auth_oauthlib.flow import Flow  # local import: optional dep
    # Local import keeps the heavy auth lib out of the module import chain
    # — if Google libs aren't installed, the rest of the API still loads.
    s = get_settings()
    if not Path(s.gmail_credentials_file).exists():
        raise HTTPException(
            status_code=500,
            detail=f"OAuth client secret file missing at {s.gmail_credentials_file}",
        )
        # 500 because this is a server-side config problem, not user error.
    return Flow.from_client_secrets_file(
        s.gmail_credentials_file,
        scopes=gmail_client.SCOPES,
        # Reuse the SCOPES list from the Gmail client so they can't drift.
        redirect_uri=s.gmail_oauth_redirect_uri,
        # Must match the URI registered in Google Cloud Console exactly.
    )


@router.get("/status")
# Decorator registers this function as GET /api/auth/google/status.
def status() -> dict:
    # Plain `def` (not async) — only sync work below.
    s = get_settings()
    if not gmail_client.is_authorized():
        return {"connected": False, "redirect_uri": s.gmail_oauth_redirect_uri}
        # Include redirect_uri so the UI can show a "configured URL" hint
        # if the user needs to update their Google Cloud Console.
    try:
        email = gmail_client.get_profile_email()
        return {"connected": True, "email": email}
    except Exception as e:
        return {"connected": False, "error": str(e)}
        # Token may have been revoked server-side; surface the reason
        # rather than 500-ing.


@router.get("/login")
def login() -> RedirectResponse:
    flow = _build_flow()
    state = secrets.token_urlsafe(24)
    # 24 bytes = ~32 url-safe chars. Plenty of entropy for CSRF.
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        # "offline" requests a refresh token in addition to the access
        # token — required so we can refresh without user interaction.
        include_granted_scopes="true",
        # Reuse previously-granted scopes rather than re-prompting.
        prompt="consent",
        # Force the consent dialog — without it, repeat-flows can skip the
        # refresh-token issuance.
        state=state,
    )
    # Tuple unpacking — `flow.authorization_url` returns (url, state); we
    # already have the state we passed in, so discard with `_`.
    _pending_states[state] = flow.code_verifier
    # Stash the PKCE verifier keyed by state so /callback can retrieve it.
    return RedirectResponse(auth_url, status_code=302)
    # 302 Found — temporary redirect; the browser follows to Google.


@router.get("/callback")
def callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> RedirectResponse:
    # Google's redirect lands here. The query string carries either
    # `code+state` (success) or `error` (denial / mismatch).
    if error:
        raise HTTPException(status_code=400, detail=f"OAuth error: {error}")
    if not code or not state:
        raise HTTPException(status_code=400, detail="Missing code or state.")
    if state not in _pending_states:
        raise HTTPException(status_code=400, detail="Unknown or expired state.")
        # CSRF guard: we only honor states we issued. After process restart
        # all states are invalidated by design.
    code_verifier = _pending_states.pop(state)
    # `.pop(key)` removes and returns — one-shot redemption prevents reuse.

    flow = _build_flow()
    flow.code_verifier = code_verifier
    # Restore PKCE so the token exchange completes successfully.
    try:
        flow.fetch_token(code=code)
    except Exception as e:
        logger.exception("OAuth token exchange failed")
        # `.exception(...)` logs the traceback at ERROR level — vital for
        # debugging callback failures.
        raise HTTPException(status_code=400, detail=f"Token exchange failed: {e}")

    creds = flow.credentials
    s = get_settings()
    token_path = Path(s.gmail_token_file)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    # Ensure the directory exists before writing — idempotent.
    token_path.write_text(creds.to_json())
    # Persist the OAuth token JSON so subsequent boots can rehydrate without
    # another user click.
    gmail_client.reset_service_cache()
    # The cached Gmail service was built with no/old credentials — drop it
    # so the next call rebuilds against the freshly-saved token.
    logger.info("Gmail connected; token saved to %s", token_path)

    return RedirectResponse(url="/?connected=1", status_code=302)
    # Send the user back to the SPA root with a marker query param so the
    # UI can show a "connected" toast.


@router.post("/disconnect")
def disconnect() -> dict:
    s = get_settings()
    p = Path(s.gmail_token_file)
    existed = p.exists()
    if existed:
        p.unlink()
        # Delete the token file — effectively "log out" of Gmail.
    gmail_client.reset_service_cache()
    return {"disconnected": existed}
    # Echo back whether anything was actually removed so the UI can show
    # an appropriate message.
