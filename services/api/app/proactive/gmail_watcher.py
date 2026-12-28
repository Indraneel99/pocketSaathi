"""Poll Gmail history and turn important new mail into suggestion cards (F031).

Email text is untrusted. Live development checks must stay scoped to labelled
`pocketSaathi test:` mail; the watcher itself indexes whatever arrived since historyId.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.google import GoogleReconnectRequired, GoogleTimeoutError, get_google_credentials
from app.db import SessionLocal
from app.events import bus
from app.language import LANGUAGE_NAMES
from app.memory.indexer import (
    FALLBACK_FOLDER,
    IMPORTANCE,
    META_HEADERS,
    InboxEmail,
    _email_block,
    _folder_block,
    _parse_received,
    _upsert_email,
)
from app.memory.router import list_folders, match_folder
from app.memory.secrets import scrub_secrets
from app.models import EmailIndex, OAuthToken, Suggestion, User
from app.sarvam import SarvamError, get_sarvam
from app.schemas import SuggestionCreated, suggestion_out
from app.tools.email_text import headers
from app.tools.google_api import execute, execute_sync

log = logging.getLogger(__name__)

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
SKIP_LABELS = {"SENT", "DRAFT", "SPAM", "TRASH"}
WATCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "emails": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "folder": {"type": "string"},
                    "summary": {"type": "string"},
                    "importance": {"type": "string", "enum": list(IMPORTANCE)},
                    "suggested_action": {"type": "string"},
                    "summary_localized": {"type": "string"},
                },
                "required": [
                    "id",
                    "folder",
                    "summary",
                    "importance",
                    "suggested_action",
                    "summary_localized",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["emails"],
    "additionalProperties": False,
}


def _fallback(email: InboxEmail) -> dict[str, str]:
    summary = scrub_secrets(email.subject or email.snippet or "Email") or "Email"
    return {
        "folder": FALLBACK_FOLDER,
        "summary": summary,
        "importance": "normal",
        "suggested_action": "",
        "summary_localized": summary,
    }


async def _gmail(session: AsyncSession, user: User) -> Any:
    creds = await get_google_credentials(session, user)
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


async def current_history_id(svc: Any) -> str | None:
    profile = await execute(svc.users().getProfile(userId="me"))
    return str(profile["historyId"]) if profile.get("historyId") else None


async def list_new_message_ids(svc: Any, start_history_id: str) -> tuple[list[str], str | None]:
    """Return newly added message ids and the latest historyId. Empty if nothing changed."""
    ids: list[str] = []
    latest = start_history_id
    page_token: str | None = None
    try:
        while True:
            listing = await execute(
                svc.users()
                .history()
                .list(
                    userId="me",
                    startHistoryId=start_history_id,
                    historyTypes=["messageAdded"],
                    pageToken=page_token,
                )
            )
            if listing.get("historyId"):
                latest = str(listing["historyId"])
            for record in listing.get("history") or []:
                for added in record.get("messagesAdded") or []:
                    msg = added.get("message") or {}
                    mid = msg.get("id")
                    labels = set(msg.get("labelIds") or [])
                    if mid and not (labels & SKIP_LABELS):
                        ids.append(mid)
            page_token = listing.get("nextPageToken")
            if not page_token:
                break
    except HttpError as e:
        if e.resp is not None and int(e.resp.status) == 404:
            # historyId expired; jump to now rather than re-reading the whole inbox.
            fresh = await current_history_id(svc)
            log.warning("Gmail historyId expired; watcher cursor reset")
            return [], fresh
        raise
    # Preserve order, drop duplicates.
    seen: set[str] = set()
    unique = []
    for mid in ids:
        if mid not in seen:
            seen.add(mid)
            unique.append(mid)
    return unique, latest


async def fetch_messages(svc: Any, ids: list[str]) -> list[InboxEmail]:
    if not ids:
        return []
    found: dict[str, dict[str, Any]] = {}

    def collect(request_id: str, response: Any, exception: Exception | None) -> None:
        if exception is None:
            found[request_id] = response

    for start in range(0, len(ids), 100):
        batch = svc.new_batch_http_request(callback=collect)
        for mid in ids[start : start + 100]:
            batch.add(
                svc.users()
                .messages()
                .get(userId="me", id=mid, format="metadata", metadataHeaders=META_HEADERS),
                request_id=mid,
            )
        await execute_sync(batch.execute)

    emails: list[InboxEmail] = []
    for mid in ids:
        msg = found.get(mid)
        if msg is None:
            continue
        labels = set(msg.get("labelIds") or [])
        if labels & SKIP_LABELS:
            continue
        h = headers(msg.get("payload", {}))
        emails.append(
            InboxEmail(
                id=msg["id"],
                thread_id=msg.get("threadId") or msg["id"],
                sender=h.get("from", ""),
                subject=h.get("subject", ""),
                snippet=msg.get("snippet") or "",
                received_at=_parse_received(msg, h.get("date", "")),
            )
        )
    return emails


async def classify_watch_batch(
    batch: list[InboxEmail], folder_names: list[str], folders_text: str, language: str
) -> dict[str, dict[str, str]]:
    prompt = (PROMPTS / "email_watch.md").read_text()
    lang_name = LANGUAGE_NAMES.get(language, "English")
    data = await get_sarvam().chat_json(
        [
            {"role": "system", "content": prompt},
            {
                "role": "user",
                "content": (
                    f"User language: {lang_name}\nFolders:\n{folders_text}\n\nEmails:\n{_email_block(batch)}"
                ),
            },
        ],
        schema_name="email_watch",
        schema=WATCH_SCHEMA,
        reasoning=False,
        max_tokens=2000,
    )
    by_id: dict[str, dict[str, str]] = {}
    for row in data.get("emails") or []:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        folder = str(row.get("folder") or FALLBACK_FOLDER)
        if folder not in folder_names:
            folder = FALLBACK_FOLDER
        importance = str(row.get("importance") or "normal")
        if importance not in IMPORTANCE:
            importance = "normal"
        summary = scrub_secrets(str(row.get("summary") or "").strip()) or "Email"
        localized = scrub_secrets(str(row.get("summary_localized") or "").strip()) or summary
        action = scrub_secrets(str(row.get("suggested_action") or "").strip())
        by_id[str(row["id"])] = {
            "folder": folder,
            "summary": summary,
            "importance": importance,
            "suggested_action": action,
            "summary_localized": localized,
        }
    return by_id


async def _already_indexed(session: AsyncSession, user_id: uuid.UUID, message_id: str) -> bool:
    row = await session.scalar(
        select(EmailIndex.id).where(EmailIndex.user_id == user_id, EmailIndex.gmail_message_id == message_id)
    )
    return row is not None


async def poll_user(session: AsyncSession, user: User) -> list[Suggestion]:
    """Index mail that arrived since the stored historyId and create suggestions for important ones."""
    if not user.gmail_history_id:
        return []
    try:
        svc = await _gmail(session, user)
        ids, latest = await list_new_message_ids(svc, user.gmail_history_id)
    except GoogleReconnectRequired:
        log.warning("Gmail watcher skipped user %s: reconnect Google", user.id)
        return []
    except GoogleTimeoutError:
        log.warning("Gmail watcher skipped user %s: Google timed out", user.id)
        return []

    created: list[Suggestion] = []
    fresh_ids = [mid for mid in ids if not await _already_indexed(session, user.id, mid)]
    emails = await fetch_messages(svc, fresh_ids) if fresh_ids else []
    if emails:
        folders = await list_folders(session, user.id)
        folder_names = [f.name for f in folders]
        folders_text = _folder_block(folders)
        try:
            classified = await classify_watch_batch(emails, folder_names, folders_text, user.default_language)
        except (SarvamError, KeyError, TypeError, ValueError) as e:
            log.warning("Watch triage failed for user %s: %s", user.id, e)
            classified = {}
        summaries = [(classified.get(e.id) or _fallback(e))["summary"] for e in emails]
        try:
            embeddings = await get_sarvam().embed(summaries, kind="document")
        except SarvamError as e:
            log.warning("Watch embedding failed: %s", e)
            embeddings = [None] * len(emails)
        for email, vector in zip(emails, embeddings, strict=True):
            item = classified.get(email.id) or _fallback(email)
            folder = match_folder(folders, item["folder"]) or match_folder(folders, FALLBACK_FOLDER)
            await _upsert_email(session, user, email, item, folder.id if folder else None, vector)
            if item["importance"] != "high":
                continue
            suggestion = Suggestion(
                user_id=user.id,
                folder_id=folder.id if folder else None,
                summary_localized=item["summary_localized"],
                action={
                    "intent": item["suggested_action"] or item["summary"],
                    "gmail_message_id": email.id,
                    "thread_id": email.thread_id,
                    "folder": item["folder"],
                    "subject": email.subject,
                },
                status="pending",
            )
            session.add(suggestion)
            await session.flush()
            created.append(suggestion)

    if latest:
        user.gmail_history_id = latest
    await session.commit()
    for suggestion in created:
        await session.refresh(suggestion)
        bus.publish(user.id, "suggestion.created", SuggestionCreated(suggestion=suggestion_out(suggestion)))
    return created


async def poll_all_users() -> None:
    async with SessionLocal() as session:
        users = (
            await session.scalars(
                select(User)
                .join(OAuthToken, OAuthToken.user_id == User.id)
                .where(
                    User.gmail_history_id.is_not(None),
                    OAuthToken.provider == "google",
                    OAuthToken.status == "active",
                )
            )
        ).all()
        ids = [u.id for u in users]
    for user_id in ids:
        async with SessionLocal() as session:
            user = await session.get(User, user_id)
            if user is None:
                continue
            try:
                await poll_user(session, user)
            except Exception:
                log.exception("Gmail watcher failed for user %s", user_id)
