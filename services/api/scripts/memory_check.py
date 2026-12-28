"""Live check of F023 acceptance: PIN save/dedupe, preference supersede, secret scrub.

Uses the test database and a throwaway user. Run:
  cd services/api && uv run python scripts/memory_check.py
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
from app.models import Memory, User  # noqa: E402


async def main() -> int:
    async with SessionLocal() as session:
        user = User(
            google_sub=f"mem-{uuid.uuid4()}", email=f"{uuid.uuid4().hex[:10]}@example.com", name="Mem"
        )
        session.add(user)
        await session.flush()
        await seed_default_folders(session, user.id)
        await session.commit()
        user_id = user.id

        pin = "The user's postal PIN code is 500081."
        first = await save_fact(
            session, user, content=pin, type_="profile", folder_name="Profile", source="chat"
        )
        second = await save_fact(
            session, user, content=pin, type_="profile", folder_name="Profile", source="chat"
        )
        await save_fact(
            session,
            user,
            content="The user prefers a window seat on trains.",
            type_="preference",
            folder_name="Travel",
            source="chat",
        )
        await save_fact(
            session,
            user,
            content="The user prefers an aisle seat on trains.",
            type_="preference",
            folder_name="Travel",
            source="chat",
        )
        await save_fact(
            session, user, content="OTP is 654321", type_="profile", folder_name="Profile", source="chat"
        )
        await save_fact(
            session,
            user,
            content="The user's card number is 4111111111111111",
            type_="profile",
            folder_name="Profile",
            source="chat",
        )

        rows = (await session.scalars(select(Memory).where(Memory.user_id == user_id))).all()
        active = [m for m in rows if m.superseded_by is None]
        pin_rows = [m for m in active if "500081" in m.content]
        travel = [m for m in active if m.content.lower().find("seat") >= 0]
        leaked = [m.content for m in rows if "654321" in m.content or "4111111111111111" in m.content]

        print("active memories:")
        for m in active:
            print(f"  - {m.content}")
        print(
            f"pin copies: {len(pin_rows)} (same id on repeat: {first is not None and second is not None and first.id == second.id})"
        )
        print(f"active seat prefs: {[m.content for m in travel]}")
        print(f"secret leaks: {leaked or 'none'}")

        await session.execute(delete(User).where(User.id == user_id))
        await session.commit()

    ok = (
        first is not None
        and second is not None
        and first.id == second.id
        and len(pin_rows) == 1
        and len(travel) == 1
        and "aisle" in travel[0].content.lower()
        and not leaked
    )
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
