from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import current_user
from app.db import get_session
from app.memory.indexer import already_indexed, current_progress, start_onboarding_background
from app.models import EmailIndex, User
from app.schemas import OnboardingProgress

router = APIRouter(prefix="/api", tags=["onboarding"])


class OnboardingStatus(BaseModel):
    indexed: bool
    emails_indexed: int
    history_id: str | None
    progress: OnboardingProgress | None


@router.get("/onboarding", response_model=OnboardingStatus)
async def onboarding_status(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> OnboardingStatus:
    n = await session.scalar(
        select(func.count()).select_from(EmailIndex).where(EmailIndex.user_id == user.id)
    )
    return OnboardingStatus(
        indexed=await already_indexed(session, user),
        emails_indexed=int(n or 0),
        history_id=user.gmail_history_id,
        progress=current_progress(user.id),
    )


@router.post("/onboarding/start", status_code=202)
async def start_onboarding(user: User = Depends(current_user)) -> dict[str, str]:
    start_onboarding_background(user.id)
    return {"status": "started"}
