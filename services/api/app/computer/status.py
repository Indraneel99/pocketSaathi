import uuid

from app.config import get_settings
from app.errors import user_message
from app.events import bus
from app.models import Computer
from app.schemas import ComputerOut


def vnc_url(view_only: bool = True) -> str:
    base = get_settings().api_base_url.rstrip("/")
    return (
        f"{base}/api/computer/vnc/vnc.html?path=api/computer/vnc/websockify"
        f"&autoconnect=1&resize=scale&reconnect=1&view_only={1 if view_only else 0}"
    )


def computer_out(row: Computer | None) -> ComputerOut:
    if row is None:
        return ComputerOut(status="none", vnc_url=None, last_error=None)
    ready = row.status == "ready"
    in_control = ready and row.user_control_since is not None
    return ComputerOut(
        status=row.status,
        vnc_url=vnc_url(view_only=not in_control) if ready else None,
        last_error=user_message("computer", "en-IN") if row.last_error else None,
        user_control=in_control,
    )


def publish_computer(row: Computer | None, user_id: uuid.UUID) -> ComputerOut:
    out = computer_out(row)
    bus.publish(user_id, "computer.status", out)
    return out
