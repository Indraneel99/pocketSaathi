import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import policy_gate
from app.agent.dispatcher import record_approval_result
from app.agent.turns import turns
from app.auth.deps import current_user
from app.chat.service import get_owned
from app.db import get_session
from app.models import Approval, User
from app.schemas import ApprovalOut
from app.worker import runner

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


class DecisionIn(BaseModel):
    decision: policy_gate.Decision


@router.get("", response_model=list[ApprovalOut])
async def list_approvals(
    status: str | None = Query(default="pending"),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> list[ApprovalOut]:
    q = select(Approval).where(Approval.user_id == user.id)
    if status:
        q = q.where(Approval.status == status)
    rows = (await session.scalars(q.order_by(Approval.created_at.desc()).limit(100))).all()
    return [ApprovalOut.model_validate(a) for a in rows]


@router.get("/{approval_id}", response_model=ApprovalOut)
async def get_approval(
    approval_id: uuid.UUID, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> ApprovalOut:
    return ApprovalOut.model_validate(await get_owned(session, Approval, approval_id, user.id))


@router.post("/{approval_id}", response_model=ApprovalOut)
async def decide(
    approval_id: uuid.UUID,
    body: DecisionIn,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> ApprovalOut:
    try:
        approval = await policy_gate.resolve(session, user, approval_id, body.decision)
    except LookupError as e:
        raise HTTPException(404, "Approval not found") from e
    except policy_gate.ApprovalNotPending as e:
        raise HTTPException(409, f"Approval already {e}") from e
    if approval.task_id is not None:
        await runner.requeue(approval.task_id, from_statuses=("waiting_approval",))
    elif await record_approval_result(session, approval):
        assert approval.chat_id is not None
        turns.schedule(approval.chat_id, user.id)
    return ApprovalOut.model_validate(approval)
