import asyncio
import os
from typing import Any

import httpx
from cryptography.fernet import InvalidToken
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2 import id_token
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import OAuthToken, User
from app.security import decrypt

# Google may return scopes in a different order or add openid; don't treat that as an error.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
if get_settings().google_redirect_uri.startswith("http://localhost"):
    os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events"
SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    GMAIL_SCOPE,
    CALENDAR_SCOPE,
]
REQUIRED_SCOPES = {GMAIL_SCOPE, CALENDAR_SCOPE}
TOKEN_URI = "https://oauth2.googleapis.com/token"
GOOGLE_TIMEOUT_SECONDS = 30.0


class GoogleReconnectRequired(Exception):
    """The stored refresh token is missing, revoked or expired; the user must sign in again."""


class GoogleTimeoutError(Exception):
    """A Google token or API call did not finish in time."""


def _client_config() -> dict[str, Any]:
    s = get_settings()
    return {
        "web": {
            "client_id": s.google_client_id,
            "client_secret": s.google_client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": TOKEN_URI,
            "redirect_uris": [s.google_redirect_uri],
        }
    }


def build_flow(state: str | None = None, code_verifier: str | None = None) -> Flow:
    flow = Flow.from_client_config(
        _client_config(),
        scopes=SCOPES,
        state=state,
        redirect_uri=get_settings().google_redirect_uri,
        code_verifier=code_verifier,
        autogenerate_code_verifier=code_verifier is None,
    )
    return flow


def authorization_url() -> tuple[str, str, str]:
    flow = build_flow()
    url, state = flow.authorization_url(
        access_type="offline", prompt="consent", include_granted_scopes="true"
    )
    return url, state, flow.code_verifier or ""


async def exchange_code(code: str, state: str, code_verifier: str) -> tuple[Credentials, dict[str, Any]]:
    """Exchange the auth code and verify the ID token. Returns credentials and ID token claims."""

    def _do() -> tuple[Credentials, dict[str, Any]]:
        flow = build_flow(state=state, code_verifier=code_verifier)
        flow.fetch_token(code=code)
        creds = flow.credentials
        claims = id_token.verify_oauth2_token(
            creds.id_token,
            Request(),
            get_settings().google_client_id,
            clock_skew_in_seconds=10,
        )
        return creds, claims

    try:
        return await asyncio.wait_for(asyncio.to_thread(_do), GOOGLE_TIMEOUT_SECONDS)
    except TimeoutError as e:
        raise GoogleTimeoutError() from e


async def revoke_google_token(session: AsyncSession, user: User) -> None:
    """Best-effort revoke of the stored refresh token. Local wipe still proceeds if this fails."""
    token = await session.scalar(
        select(OAuthToken).where(OAuthToken.user_id == user.id, OAuthToken.provider == "google")
    )
    if token is None:
        return
    try:
        raw = decrypt(token.encrypted_refresh_token)
    except (InvalidToken, ValueError):
        return

    def _revoke() -> None:
        httpx.post("https://oauth2.googleapis.com/revoke", params={"token": raw}, timeout=10.0)

    try:
        await asyncio.to_thread(_revoke)
    except (httpx.HTTPError, OSError):
        pass


async def get_google_credentials(session: AsyncSession, user: User) -> Credentials:
    """Fresh Google credentials for API calls. Marks the token expired on invalid_grant."""
    token = await session.scalar(
        select(OAuthToken).where(OAuthToken.user_id == user.id, OAuthToken.provider == "google")
    )
    if token is None or token.status != "active":
        raise GoogleReconnectRequired()

    s = get_settings()
    creds = Credentials(
        token=None,
        refresh_token=decrypt(token.encrypted_refresh_token),
        token_uri=TOKEN_URI,
        client_id=s.google_client_id,
        client_secret=s.google_client_secret,
        scopes=token.scopes.split(),
    )
    try:
        await asyncio.wait_for(asyncio.to_thread(creds.refresh, Request()), GOOGLE_TIMEOUT_SECONDS)
    except TimeoutError as e:
        raise GoogleTimeoutError() from e
    except RefreshError as e:
        token.status = "expired"
        await session.commit()
        raise GoogleReconnectRequired() from e
    return creds
