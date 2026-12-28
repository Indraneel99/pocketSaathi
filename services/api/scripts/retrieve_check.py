"""Live check of F024 retrieval with real embeddings.

Run: cd services/api && uv run python scripts/retrieve_check.py
"""

import asyncio
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy.engine import make_url  # noqa: E402

from app.config import get_settings  # noqa: E402

_dev = make_url(get_settings().database_url)
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or _dev.set(
    database=f"{_dev.database}_test"
).render_as_string(hide_password=False)
get_settings.cache_clear()

from sqlalchemy import delete, select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.memory.extractor import save_fact  # noqa: E402
from app.memory.folders import seed_default_folders  # noqa: E402
from app.memory.retrieve import retrieve  # noqa: E402
from app.models import Chat, Folder, User  # noqa: E402


async def main() -> int:
    async with SessionLocal() as session:
        user = User(
            google_sub=f"ret-{uuid.uuid4()}", email=f"{uuid.uuid4().hex[:10]}@example.com", name="Ret"
        )
        session.add(user)
        await session.flush()
        await seed_default_folders(session, user.id)
        folders = {
            f.name: f for f in (await session.scalars(select(Folder).where(Folder.user_id == user.id))).all()
        }
        travel = Chat(user_id=user.id, folder_id=folders["Travel"].id, title="Train", kind="user")
        jobs = Chat(user_id=user.id, folder_id=folders["Jobs"].id, title="Apply", kind="user")
        session.add_all([travel, jobs])
        await session.commit()

        await save_fact(
            session,
            user,
            content="The user prefers AC 3-tier on trains.",
            type_="preference",
            folder_name="Travel",
            source="chat",
        )
        await save_fact(
            session,
            user,
            content="The user lives at 12 MG Road, Hyderabad 500081.",
            type_="profile",
            folder_name="Profile",
            source="chat",
        )

        travel_facts = await retrieve(session, user, travel, "book a train from Chennai to Bengaluru")
        jobs_facts = await retrieve(session, user, jobs, "fill the job application form with my details")
        print("travel:", travel_facts)
        print("jobs:", jobs_facts)
        ok = any("AC 3-tier" in f for f in travel_facts) and any("12 MG Road" in f for f in jobs_facts)
        await session.execute(delete(User).where(User.id == user.id))
        await session.commit()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
