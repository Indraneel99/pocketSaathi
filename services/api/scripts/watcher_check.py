"""Live F031 check: insert a labelled interview invite and triage only that message.

Does not index or print the rest of the inbox. Restores gmail_history_id afterwards.

uv run python scripts/watcher_check.py
"""

from __future__ import annotations

import asyncio
import base64
import sys
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

from googleapiclient.discovery import build
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.auth.google import get_google_credentials  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.memory.indexer import _folder_block  # noqa: E402
from app.memory.router import list_folders, match_folder  # noqa: E402
from app.models import Folder, Suggestion, User  # noqa: E402
from app.proactive.gmail_watcher import (  # noqa: E402
    classify_watch_batch,
    current_history_id,
    fetch_messages,
    list_new_message_ids,
)

PREFIX = "pocketSaathi test:"
SUBJECT = f"{PREFIX} watcher interview invite"


async def main() -> int:
    async with SessionLocal() as session:
        user = await session.scalar(select(User).order_by(User.created_at).limit(1))
        assert user is not None, "sign in first"
        creds = await get_google_credentials(session, user)
        user_id = user.id
        user_email = user.email
        stored_history = user.gmail_history_id
        language = user.default_language

    gmail = build("gmail", "v1", credentials=creds, cache_discovery=False)
    previous_history = stored_history or await current_history_id(gmail)
    if not previous_history:
        print("FAIL: could not read Gmail historyId")
        return 1
    if not stored_history:
        print("no stored historyId; using the current mailbox cursor for this check")
    msg = EmailMessage()
    msg["From"] = "Razorpay Recruiting <jobs.test@example.com>"
    msg["To"] = user_email
    msg["Subject"] = SUBJECT
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="example.com")
    msg.set_content(
        "Hi,\n\nWe would like to invite you to an interview for the backend engineer role "
        "on 30 December at 11:00 IST. Please reply to confirm.\n\nThanks,\nRazorpay Talent"
    )
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    inserted = (
        gmail.users()
        .messages()
        .insert(userId="me", body={"raw": raw, "labelIds": ["INBOX", "UNREAD"]})
        .execute()
    )
    message_id = inserted["id"]
    print(f"inserted {message_id}")
    await asyncio.sleep(3)  # history.list can lag a newly inserted message

    try:
        ids, _latest = await list_new_message_ids(gmail, previous_history)
        if message_id not in ids:
            print("FAIL: history.list did not report the inserted invite")
            return 1
        emails = [e for e in await fetch_messages(gmail, [message_id]) if e.subject.startswith(PREFIX)]
        if not emails:
            print("FAIL: could not fetch the labelled invite")
            return 1
        async with SessionLocal() as session:
            folders = await list_folders(session, user_id)
            classified = await classify_watch_batch(
                emails, [f.name for f in folders], _folder_block(folders), language
            )
            item = classified.get(message_id)
            if item is None:
                print("FAIL: triage returned nothing for the invite")
                return 1
            folder = match_folder(folders, item["folder"])
            jobs = await session.scalar(
                select(Folder).where(Folder.user_id == user_id, Folder.name == "Jobs")
            )
            print(
                f"folder={item['folder']} importance={item['importance']} action={item['suggested_action']!r}"
            )
            print(f"summary: {item['summary_localized']}")
            if item["importance"] != "high" or folder is None or jobs is None or folder.id != jobs.id:
                print("FAIL: invite was not classified as a high-importance Jobs email")
                return 1
            suggestion = Suggestion(
                user_id=user_id,
                folder_id=jobs.id,
                summary_localized=item["summary_localized"],
                action={
                    "intent": item["suggested_action"] or item["summary"],
                    "gmail_message_id": message_id,
                    "thread_id": emails[0].thread_id,
                    "folder": item["folder"],
                    "subject": emails[0].subject,
                },
                status="pending",
            )
            session.add(suggestion)
            await session.commit()
            await session.delete(suggestion)
            user = await session.get(User, user_id)
            if user is not None:
                user.gmail_history_id = stored_history
            await session.commit()
    finally:
        gmail.users().messages().trash(userId="me", id=message_id).execute()
        print("trashed test email")

    print("OK labelled interview invite classified as Jobs/high")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
