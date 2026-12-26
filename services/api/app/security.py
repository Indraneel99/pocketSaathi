import uuid
from typing import Any

from cryptography.fernet import Fernet
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.config import get_settings

SESSION_COOKIE = "ps_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 14
OAUTH_STATE_COOKIE = "ps_oauth"
OAUTH_STATE_MAX_AGE = 600


def _fernet() -> Fernet:
    return Fernet(get_settings().token_encryption_key.encode())


def encrypt(value: str) -> bytes:
    return _fernet().encrypt(value.encode())


def decrypt(token: bytes) -> str:
    return _fernet().decrypt(token).decode()


def _serializer(salt: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(get_settings().session_secret, salt=salt)


def sign_session(user_id: uuid.UUID) -> str:
    return _serializer("session").dumps({"uid": str(user_id)})


def read_session(cookie: str | None) -> uuid.UUID | None:
    if not cookie:
        return None
    try:
        data = _serializer("session").loads(cookie, max_age=SESSION_MAX_AGE)
        return uuid.UUID(data["uid"])
    except (BadSignature, SignatureExpired, KeyError, ValueError):
        return None


def sign_oauth_state(data: dict[str, Any]) -> str:
    return _serializer("oauth").dumps(data)


def read_oauth_state(cookie: str | None) -> dict[str, Any] | None:
    if not cookie:
        return None
    try:
        return _serializer("oauth").loads(cookie, max_age=OAUTH_STATE_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
