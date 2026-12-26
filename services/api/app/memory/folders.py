import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chat, Folder

DEFAULT_FOLDERS: list[tuple[str, str]] = [
    ("Profile", "user"),
    ("Jobs", "briefcase"),
    ("Travel", "plane"),
    ("Finance", "wallet"),
    ("Shopping", "shopping-bag"),
    ("Health", "heart-pulse"),
    ("Work", "building"),
    ("Personal", "smile"),
]
MAX_FOLDERS = 12


async def seed_default_folders(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Idempotently create default folders and the system Briefings chat."""
    existing = set((await session.scalars(select(Folder.name).where(Folder.user_id == user_id))).all())
    for name, icon in DEFAULT_FOLDERS:
        if name not in existing:
            session.add(Folder(user_id=user_id, name=name, icon=icon, is_default=True))
    await session.flush()

    has_briefings = await session.scalar(
        select(Chat.id).where(Chat.user_id == user_id, Chat.kind == "briefings")
    )
    if not has_briefings:
        personal = await session.scalar(
            select(Folder.id).where(Folder.user_id == user_id, Folder.name == "Personal")
        )
        session.add(Chat(user_id=user_id, folder_id=personal, title="Briefings", kind="briefings"))
