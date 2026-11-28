from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_host: str = "0.0.0.0"
    app_port: int = 8000
    api_auth_token: str = Field(default="dev-local-token", min_length=8)
    max_upload_mb: int = Field(default=200, ge=1, le=500)

    llm_provider: Literal["gemini", "mock"] = "mock"
    slack_provider: Literal["slack", "mock"] = "mock"

    # Cloud Run에서는 SYNC_PROCESSING=true, STORE_TRANSCRIPT=false 기본 적용
    sync_processing: bool = False
    store_transcript: bool = True

    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"

    slack_bot_token: str = ""
    slack_channel_id: str = "YOUR_SLACK_CHANNEL_ID"

    database_path: Path = Field(default=BACKEND_ROOT / "data" / "phago_agent.db")
    temp_upload_dir: Path = Field(default=BACKEND_ROOT / "tmp_uploads")

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024
