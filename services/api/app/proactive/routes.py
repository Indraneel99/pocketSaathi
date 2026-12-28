import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.turns import turns
from app.auth.deps import current_user
from app.chat.service import add_message, get_owned
from app.db import get_session
from app.events import bus
from app.models import Chat, Suggestion, User
from app.schemas import ChatUpdated, SuggestionOut, chat_out, suggestion_out

router = APIRouter(prefix="/api", tags=["suggestions"])


class SuggestionDecision(BaseModel):
    decision: str


@router.get("/suggestions", response_model=list[SuggestionOut])
async def list_suggestions(
    status: str | None = Query(default="pending"),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> list[SuggestionOut]:
    q = select(Suggestion).where(Suggestion.user_id == user.id).order_by(Suggestion.created_at.desc())
    if status:
        q = q.where(Suggestion.status == status)
    rows = (await session.scalars(q)).all()
    return [suggestion_out(s) for s in rows]


@router.post("/suggestions/{suggestion_id}", response_model=SuggestionOut)
async def resolve_suggestion(
    suggestion_id: uuid.UUID,
    body: SuggestionDecision,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> SuggestionOut:
    if body.decision not in ("accept", "dismiss"):
        raise HTTPException(400, "decision must be accept or dismiss")
    suggestion = await get_owned(session, Suggestion, suggestion_id, user.id)
    if suggestion.status != "pending":
        raise HTTPException(409, "Suggestion already resolved")
    if body.decision == "dismiss":
        suggestion.status = "dismissed"
        await session.commit()
        await session.refresh(suggestion)
        return suggestion_out(suggestion)

    intent = ""
    if isinstance(suggestion.action, dict):
        intent = str(suggestion.action.get("intent") or "")
    text = intent or suggestion.summary_localized
    chat = Chat(user_id=user.id, folder_id=suggestion.folder_id, title=suggestion.summary_localized[:200])
    session.add(chat)
    suggestion.status = "accepted"
    await session.commit()
    await session.refresh(chat)
    await session.refresh(suggestion)
    bus.publish(user.id, "chat.updated", ChatUpdated(chat=chat_out(chat)))
    await add_message(session, chat, "user", text, language=user.default_language)
    turns.schedule(chat.id, user.id)
    out = suggestion_out(suggestion)
    out.chat_id = chat.id
    return out
