from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import current_user
from app.auth.google import GoogleReconnectRequired, GoogleTimeoutError
from app.chat.service import to_out
from app.db import get_session
from app.errors import user_message
from app.models import User
from app.proactive.briefing import generate_briefing
from app.schemas import MessageOut

router = APIRouter(prefix="/api", tags=["briefings"])


@router.post("/briefings", response_model=MessageOut)
async def brief_me_now(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> MessageOut:
    try:
        message = await generate_briefing(session, user, force=True)
    except GoogleReconnectRequired as e:
        raise HTTPException(401, user_message("google_reconnect", user.default_language)) from e
    except GoogleTimeoutError as e:
        raise HTTPException(504, user_message("timeout", user.default_language)) from e
    return await to_out(session, message)
