import json
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]

SUPPORTED_LANGUAGES = ("en-IN", "hi-IN", "te-IN", "ta-IN")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    sarvam_api_key: str = Field(min_length=1)
    sarvam_base_url: str = "https://api.sarvam.ai"
    sarvam_chat_model: str = "sarvam-105b"
    sarvam_stt_model: str = "saaras:v4"
    sarvam_tts_model: str = "bulbul:v4-flash"
    sarvam_embed_model: str = "embeddinggemma-2"
    language_voices: dict[str, str] = Field(default_factory=dict)

    google_client_id: str = Field(min_length=1)
    google_client_secret: str = Field(min_length=1)
    google_redirect_uri: str = "http://localhost:8000/api/auth/google/callback"

    web_origin: str = "http://localhost:3000"
    api_base_url: str = "http://localhost:8000"
    session_secret: str = Field(min_length=32)
    token_encryption_key: str = Field(min_length=1)
    default_timezone: str = "Asia/Kolkata"

    database_url: str = "postgresql+asyncpg://pocketsaathi:pocketsaathi@localhost:5432/pocketsaathi"

    computer_image: str = "pocketsaathi-computer:latest"
    computer_network: str = "pocketsaathi-computers"
    computer_idle_minutes: int = 30
    computer_cpu_limit: float = 1.0
    computer_memory_limit: str = "2g"
    # Host the API uses to reach published computer ports. Local API: 127.0.0.1.
    # API in Docker: host.docker.internal (see D039).
    computer_host: str = "127.0.0.1"
    # Bind address for those published ports. Production API containers need 0.0.0.0
    # so host.docker.internal can reach them; keep the VM firewall on 80/443 only.
    computer_publish_host: str = "127.0.0.1"

    # Step screenshots and audio; relative paths are resolved from the repo root.
    media_dir: str = "data/media"

    dispatcher_max_iterations: int = 12
    browser_max_steps: int = 30
    # Reasoning on every browser step is more reliable on complex sites but ~3x slower.
    browser_reasoning: bool = False
    worker_max_concurrent: int = 3

    gmail_poll_minutes: int = 5
    briefing_hour: int = 8
    calendar_check_minutes: int = 30
    task_stuck_minutes: int = 8

    @field_validator("language_voices", mode="before")
    @classmethod
    def _parse_voices(cls, v: object) -> object:
        if isinstance(v, str):
            return json.loads(v) if v.strip() else {}
        return v

    @property
    def media_path(self) -> Path:
        path = Path(self.media_dir)
        return path if path.is_absolute() else REPO_ROOT / path

    @property
    def cookie_secure(self) -> bool:
        return self.web_origin.startswith("https://")


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
