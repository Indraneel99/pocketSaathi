from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import current_user
from app.chat.service import to_out
from app.computer.status import computer_out
from app.db import get_session
from app.memory.indexer import (
    already_indexed,
    current_progress,
    current_progress_steps,
    greeting_message,
    start_onboarding_background,
)
from app.models import Computer, EmailIndex, User
from app.schemas import ComputerOut, MessageOut, OnboardingProgress

router = APIRouter(prefix="/api", tags=["onboarding"])


class OnboardingStatus(BaseModel):
    indexed: bool
    emails_indexed: int
    history_id: str | None
    progress: OnboardingProgress | None
    steps: dict[str, OnboardingProgress]
    computer: ComputerOut
    greeting: MessageOut | None
    briefings_chat_id: str | None


@router.get("/onboarding", response_model=OnboardingStatus)
async def onboarding_status(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> OnboardingStatus:
    n = await session.scalar(
        select(func.count()).select_from(EmailIndex).where(EmailIndex.user_id == user.id)
    )
    computer = await session.scalar(select(Computer).where(Computer.user_id == user.id))
    chat, greeting = await greeting_message(session, user.id)
    return OnboardingStatus(
        indexed=await already_indexed(session, user),
        emails_indexed=int(n or 0),
        history_id=user.gmail_history_id,
        progress=current_progress(user.id),
        steps=current_progress_steps(user.id),
        computer=computer_out(computer),
        greeting=await to_out(session, greeting) if greeting is not None else None,
        briefings_chat_id=str(chat.id) if chat is not None else None,
    )


@router.post("/onboarding/start", status_code=202)
async def start_onboarding(user: User = Depends(current_user)) -> dict[str, str]:
    start_onboarding_background(user.id)
    return {"status": "started"}
