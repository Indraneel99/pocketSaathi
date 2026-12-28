import asyncio
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.turns import turns
from app.auth.deps import current_user
from app.chat.service import add_message, display_messages, get_owned, to_out
from app.config import get_settings
from app.db import get_session
from app.errors import describe
from app.events import bus
from app.language import detect_language
from app.memory.folders import MAX_FOLDERS
from app.models import Chat, Folder, Message, User
from app.sarvam import SarvamError, get_sarvam, normalize_language
from app.schemas import ChatFiled, ChatOut, ChatUpdated, FolderOut, MessageOut, chat_out, folder_out

router = APIRouter(prefix="/api", tags=["chat"])


class FolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    icon: str | None = None


class FolderPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    icon: str | None = None


class ChatIn(BaseModel):
    folder_id: uuid.UUID | None = None
    title: str | None = Field(default=None, max_length=200)


class ChatPatch(BaseModel):
    folder_id: uuid.UUID | None = None
    title: str | None = Field(default=None, max_length=200)


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=8000)


@router.get("/folders", response_model=list[FolderOut])
async def list_folders(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> list[FolderOut]:
    counts = dict(
        (
            await session.execute(
                select(Chat.folder_id, func.count()).where(Chat.user_id == user.id).group_by(Chat.folder_id)
            )
        ).all()
    )
    folders = (
        await session.scalars(select(Folder).where(Folder.user_id == user.id).order_by(Folder.created_at))
    ).all()
    return [folder_out(f, counts.get(f.id, 0)) for f in folders]


@router.post("/folders", response_model=FolderOut, status_code=201)
async def create_folder(
    body: FolderIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> FolderOut:
    n = await session.scalar(select(func.count()).select_from(Folder).where(Folder.user_id == user.id))
    if (n or 0) >= MAX_FOLDERS:
        raise HTTPException(409, f"You can have at most {MAX_FOLDERS} folders")
    if await session.scalar(select(Folder.id).where(Folder.user_id == user.id, Folder.name == body.name)):
        raise HTTPException(409, "A folder with that name already exists")
    folder = Folder(user_id=user.id, name=body.name.strip(), icon=body.icon)
    session.add(folder)
    await session.commit()
    return folder_out(folder)


@router.patch("/folders/{folder_id}", response_model=FolderOut)
async def update_folder(
    folder_id: uuid.UUID,
    body: FolderPatch,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> FolderOut:
    folder = await get_owned(session, Folder, folder_id, user.id)
    if body.name is not None:
        folder.name = body.name.strip()
    if body.icon is not None:
        folder.icon = body.icon
    await session.commit()
    return folder_out(folder)


@router.get("/folders/{folder_id}/chats", response_model=list[ChatOut])
async def folder_chats(
    folder_id: uuid.UUID,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> list[ChatOut]:
    await get_owned(session, Folder, folder_id, user.id)
    chats = (
        await session.scalars(
            select(Chat).where(Chat.folder_id == folder_id).order_by(Chat.updated_at.desc())
        )
    ).all()
    return [chat_out(c) for c in chats]


@router.get("/chats", response_model=list[ChatOut])
async def list_chats(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> list[ChatOut]:
    chats = (
        await session.scalars(select(Chat).where(Chat.user_id == user.id).order_by(Chat.updated_at.desc()))
    ).all()
    return [chat_out(c) for c in chats]


@router.post("/chats", response_model=ChatOut, status_code=201)
async def create_chat(
    body: ChatIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> ChatOut:
    if body.folder_id is not None:
        await get_owned(session, Folder, body.folder_id, user.id)
    chat = Chat(user_id=user.id, folder_id=body.folder_id, title=body.title)
    session.add(chat)
    await session.commit()
    await session.refresh(chat)
    return chat_out(chat)


@router.get("/chats/{chat_id}", response_model=ChatOut)
async def get_chat(
    chat_id: uuid.UUID, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> ChatOut:
    return chat_out(await get_owned(session, Chat, chat_id, user.id))


@router.patch("/chats/{chat_id}", response_model=ChatOut)
async def update_chat(
    chat_id: uuid.UUID,
    body: ChatPatch,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> ChatOut:
    chat = await get_owned(session, Chat, chat_id, user.id)
    moved = False
    if body.folder_id is not None:
        await get_owned(session, Folder, body.folder_id, user.id)
        moved = chat.folder_id != body.folder_id
        chat.folder_id = body.folder_id
    if body.title is not None:
        chat.title = body.title
    await session.commit()
    await session.refresh(chat)
    out = chat_out(chat)
    bus.publish(user.id, "chat.updated", ChatUpdated(chat=out))
    if moved:
        bus.publish(user.id, "chat.filed", ChatFiled(chat=out))
    return out


@router.get("/chats/{chat_id}/messages", response_model=list[MessageOut])
async def chat_messages(
    chat_id: uuid.UUID,
    limit: int = Query(default=200, ge=1, le=500),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> list[MessageOut]:
    await get_owned(session, Chat, chat_id, user.id)
    return await display_messages(session, chat_id, limit)


@router.post("/chats/{chat_id}/messages", response_model=MessageOut, status_code=201)
async def post_message(
    chat_id: uuid.UUID,
    body: MessageIn,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> MessageOut:
    chat = await get_owned(session, Chat, chat_id, user.id)
    text = body.content.strip()
    language = await detect_language(text, user.default_language)
    msg = await add_message(session, chat, "user", text, language=language)
    turns.schedule(chat.id, user.id)
    return await to_out(session, msg)


MAX_VOICE_BYTES = 5 * 1024 * 1024
VOICE_TYPES = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/wave": ".wav",
    "audio/x-wav": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".mp4",
    "audio/aac": ".aac",
}


def _voice_suffix(upload: UploadFile) -> str:
    name = (upload.filename or "").lower()
    for ext in (".webm", ".ogg", ".wav", ".mp3", ".mp4", ".m4a", ".aac"):
        if name.endswith(ext):
            return ".mp4" if ext == ".m4a" else ext
    return VOICE_TYPES.get((upload.content_type or "").split(";")[0].strip().lower(), ".webm")


@router.post("/chats/{chat_id}/voice", response_model=MessageOut, status_code=201)
async def post_voice(
    chat_id: uuid.UUID,
    audio: UploadFile = File(...),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> MessageOut:
    chat = await get_owned(session, Chat, chat_id, user.id)
    data = await audio.read()
    if not data:
        raise HTTPException(400, "Voice note is empty")
    if len(data) > MAX_VOICE_BYTES:
        raise HTTPException(400, "Voice note is too large")

    suffix = _voice_suffix(audio)
    filename = audio.filename or f"voice{suffix}"
    try:
        transcript = await get_sarvam().stt(data, filename=filename, language_code="unknown")
    except SarvamError as e:
        _, text, _ = describe(e, user.default_language)
        raise HTTPException(502, text) from e
    text = (transcript.text or "").strip()
    if not text:
        raise HTTPException(400, "Could not hear anything in that recording")
    language = normalize_language(transcript.language_code, user.default_language)

    message_id = uuid.uuid4()
    folder = get_settings().media_path / "voice" / str(user.id)
    path = folder / f"{message_id}{suffix}"

    def _store() -> None:
        folder.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    await asyncio.to_thread(_store)
    msg = await add_message(
        session,
        chat,
        "user",
        text,
        language=language,
        meta={"source": "voice"},
        audio_path=str(path),
        message_id=message_id,
    )
    turns.schedule(chat.id, user.id)
    return await to_out(session, msg)


@router.get("/messages/{message_id}/audio")
async def message_audio(
    message_id: uuid.UUID,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> FileResponse:
    msg = await session.get(Message, message_id)
    if msg is None or not msg.audio_path:
        raise HTTPException(404, "Audio not found")
    chat = await session.get(Chat, msg.chat_id)
    if chat is None or chat.user_id != user.id:
        raise HTTPException(404, "Audio not found")
    path = Path(msg.audio_path)

    def _safe_file() -> Path:
        media_root = get_settings().media_path.resolve()
        resolved = path.resolve()
        resolved.relative_to(media_root)
        if not resolved.is_file():
            raise FileNotFoundError
        return resolved

    try:
        path = await asyncio.to_thread(_safe_file)
    except (ValueError, FileNotFoundError) as e:
        raise HTTPException(404, "Audio not found") from e
    media = {
        ".webm": "audio/webm",
        ".ogg": "audio/ogg",
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
        ".mp4": "audio/mp4",
        ".aac": "audio/aac",
    }.get(path.suffix.lower(), "application/octet-stream")
    return FileResponse(path, media_type=media, headers={"Cache-Control": "private, max-age=86400"})
