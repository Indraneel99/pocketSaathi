import logging

from docker.errors import DockerException
from fastapi import APIRouter, Cookie, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import current_user
from app.auth.google import REQUIRED_SCOPES, authorization_url, exchange_code, revoke_google_token
from app.computer.provisioner import ComputerError, delete_computer, ensure_computer_background
from app.config import SUPPORTED_LANGUAGES, get_settings
from app.db import get_session
from app.memory.folders import seed_default_folders
from app.memory.indexer import start_onboarding_background
from app.models import OAuthToken, User
from app.security import (
    OAUTH_STATE_COOKIE,
    OAUTH_STATE_MAX_AGE,
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    encrypt,
    read_oauth_state,
    sign_oauth_state,
    sign_session,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["auth"])


def _web(path: str) -> str:
    return get_settings().web_origin.rstrip("/") + path


@router.get("/auth/google/start")
async def google_start() -> RedirectResponse:
    url, state, verifier = authorization_url()
    resp = RedirectResponse(url, status_code=302)
    resp.set_cookie(
        OAUTH_STATE_COOKIE,
        sign_oauth_state({"state": state, "verifier": verifier}),
        max_age=OAUTH_STATE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=get_settings().cookie_secure,
    )
    return resp


@router.get("/auth/google/callback")
async def google_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    ps_oauth: str | None = Cookie(default=None, alias=OAUTH_STATE_COOKIE),
    session: AsyncSession = Depends(get_session),
) -> RedirectResponse:
    if error or not code:
        return RedirectResponse(_web(f"/?error={error or 'missing_code'}"), status_code=302)
    saved = read_oauth_state(ps_oauth)
    if not saved or saved.get("state") != state:
        return RedirectResponse(_web("/?error=invalid_state"), status_code=302)

    try:
        creds, claims = await exchange_code(code, state, saved.get("verifier", ""))
    except Exception:
        log.exception("Google token exchange failed")
        return RedirectResponse(_web("/?error=token_exchange_failed"), status_code=302)

    granted = set(creds.scopes or [])
    if not REQUIRED_SCOPES.issubset(granted):
        return RedirectResponse(_web("/?error=missing_scopes"), status_code=302)

    user = await session.scalar(select(User).where(User.google_sub == claims["sub"]))
    if user is None:
        user = User(
            google_sub=claims["sub"],
            email=claims["email"],
            name=claims.get("name"),
            picture_url=claims.get("picture"),
            timezone=get_settings().default_timezone,
        )
        session.add(user)
        await session.flush()
    else:
        user.name = claims.get("name") or user.name
        user.picture_url = claims.get("picture") or user.picture_url

    token = await session.scalar(
        select(OAuthToken).where(OAuthToken.user_id == user.id, OAuthToken.provider == "google")
    )
    if creds.refresh_token:
        if token is None:
            token = OAuthToken(
                user_id=user.id,
                provider="google",
                encrypted_refresh_token=b"",
                scopes="",
            )
            session.add(token)
        token.encrypted_refresh_token = encrypt(creds.refresh_token)
        token.scopes = " ".join(sorted(granted))
        token.status = "active"
    elif token is None:
        # prompt=consent should always return a refresh token; without one we can't act offline.
        return RedirectResponse(_web("/?error=no_refresh_token"), status_code=302)

    await seed_default_folders(session, user.id)
    await session.commit()

    ensure_computer_background(user.id)
    start_onboarding_background(user.id)

    resp = RedirectResponse(_web("/app" if user.onboarded else "/onboarding"), status_code=302)
    resp.delete_cookie(OAUTH_STATE_COOKIE)
    resp.set_cookie(
        SESSION_COOKIE,
        sign_session(user.id),
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=get_settings().cookie_secure,
    )
    return resp


@router.post("/auth/logout")
async def logout() -> RedirectResponse:
    resp = RedirectResponse(_web("/"), status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


class MeOut(BaseModel):
    id: str
    email: str
    name: str | None
    picture_url: str | None
    default_language: str
    timezone: str
    voice_replies: bool
    onboarded: bool
    google_connected: bool


class MePatch(BaseModel):
    default_language: str | None = None
    voice_replies: bool | None = None
    timezone: str | None = None
    onboarded: bool | None = None


async def _me_out(session: AsyncSession, user: User) -> MeOut:
    status_ = await session.scalar(
        select(OAuthToken.status).where(OAuthToken.user_id == user.id, OAuthToken.provider == "google")
    )
    return MeOut(
        id=str(user.id),
        email=user.email,
        name=user.name,
        picture_url=user.picture_url,
        default_language=user.default_language,
        timezone=user.timezone,
        voice_replies=user.voice_replies,
        onboarded=user.onboarded,
        google_connected=status_ == "active",
    )


@router.get("/me", response_model=MeOut)
async def me(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> MeOut:
    return await _me_out(session, user)


@router.patch("/me", response_model=MeOut)
async def update_me(
    patch: MePatch,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> MeOut:
    language_changed = False
    was_onboarded = user.onboarded
    if patch.default_language is not None:
        if patch.default_language not in SUPPORTED_LANGUAGES:
            raise HTTPException(400, f"Unsupported language {patch.default_language}")
        language_changed = patch.default_language != user.default_language
        user.default_language = patch.default_language
    if patch.voice_replies is not None:
        user.voice_replies = patch.voice_replies
    if patch.timezone is not None:
        user.timezone = patch.timezone
    if patch.onboarded is not None:
        user.onboarded = patch.onboarded
    await session.commit()
    if language_changed and not was_onboarded:
        from app.memory.indexer import relocalize_greeting

        await relocalize_greeting(session, user)
    return await _me_out(session, user)


@router.delete("/me/data")
async def delete_my_data(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> JSONResponse:
    """Wipe this account: revoke Google, remove the computer, delete DB rows, sign out."""
    await revoke_google_token(session, user)
    try:
        await delete_computer(session, user.id)
    except (ComputerError, DockerException, OSError):
        log.warning("Could not remove computer while deleting user %s", user.id, exc_info=True)
    await session.delete(user)
    await session.commit()
    resp = JSONResponse({"deleted": True})
    resp.delete_cookie(SESSION_COOKIE)
    return resp
