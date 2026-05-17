"""Google OAuth2 Web-application flow for connecting a Gmail account."""
from __future__ import annotations

import logging
import secrets
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from ..config import get_settings
from ..gmail import client as gmail_client

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth/google", tags=["auth"])

# Lives only for the lifetime of the process — fine for single-user dev/demo.
_pending_states: set[str] = set()


def _build_flow():
    from google_auth_oauthlib.flow import Flow  # local import: optional dep
    s = get_settings()
    if not Path(s.gmail_credentials_file).exists():
        raise HTTPException(
            status_code=500,
            detail=f"OAuth client secret file missing at {s.gmail_credentials_file}",
        )
    return Flow.from_client_secrets_file(
        s.gmail_credentials_file,
        scopes=gmail_client.SCOPES,
        redirect_uri=s.gmail_oauth_redirect_uri,
    )


@router.get("/status")
def status() -> dict:
    s = get_settings()
    if not gmail_client.is_authorized():
        return {"connected": False, "redirect_uri": s.gmail_oauth_redirect_uri}
    try:
        email = gmail_client.get_profile_email()
        return {"connected": True, "email": email}
    except Exception as e:
        return {"connected": False, "error": str(e)}


@router.get("/login")
def login() -> RedirectResponse:
    flow = _build_flow()
    state = secrets.token_urlsafe(24)
    _pending_states.add(state)
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
        state=state,
    )
    return RedirectResponse(auth_url, status_code=302)


@router.get("/callback")
def callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> RedirectResponse:
    if error:
        raise HTTPException(status_code=400, detail=f"OAuth error: {error}")
    if not code or not state:
        raise HTTPException(status_code=400, detail="Missing code or state.")
    if state not in _pending_states:
        raise HTTPException(status_code=400, detail="Unknown or expired state.")
    _pending_states.discard(state)

    flow = _build_flow()
    try:
        flow.fetch_token(code=code)
    except Exception as e:
        logger.exception("OAuth token exchange failed")
        raise HTTPException(status_code=400, detail=f"Token exchange failed: {e}")

    creds = flow.credentials
    s = get_settings()
    token_path = Path(s.gmail_token_file)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds.to_json())
    gmail_client.reset_service_cache()
    logger.info("Gmail connected; token saved to %s", token_path)

    return RedirectResponse(url="/?connected=1", status_code=302)


@router.post("/disconnect")
def disconnect() -> dict:
    s = get_settings()
    p = Path(s.gmail_token_file)
    existed = p.exists()
    if existed:
        p.unlink()
    gmail_client.reset_service_cache()
    return {"disconnected": existed}
