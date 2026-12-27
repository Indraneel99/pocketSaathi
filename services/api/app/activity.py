import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ActivityLog

MAX_VALUE_CHARS = 500


def _clip(value: Any) -> Any:
    if isinstance(value, str):
        return value if len(value) <= MAX_VALUE_CHARS else value[:MAX_VALUE_CHARS] + "..."
    if isinstance(value, dict):
        return {k: _clip(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clip(v) for v in value[:20]]
    return value


def log_activity(
    session: AsyncSession,
    user_id: uuid.UUID,
    event: str,
    details: dict[str, Any] | None = None,
    task_id: uuid.UUID | None = None,
) -> None:
    """Queue an audit row; the caller's commit persists it."""
    session.add(ActivityLog(user_id=user_id, task_id=task_id, event=event, details=_clip(details or {})))
