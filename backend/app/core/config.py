from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    arh_env: str = Field(default="development", alias="ARH_ENV")
    app_name: str = Field(default="Academic Repository Harvester", alias="ARH_APP_NAME")
    app_version: str = Field(default="1.0.0", alias="ARH_VERSION")

    secret_key: str = Field(
        default="dev-only-insecure-secret-key-replace-in-production-00000000",
        alias="ARH_SECRET_KEY",
    )
    jwt_algorithm: str = Field(default="HS256", alias="ARH_JWT_ALGORITHM")
    access_token_expire_minutes: int = Field(default=43200, alias="ARH_ACCESS_TOKEN_EXPIRE_MINUTES")  # 30 days
    persistent_token_expire_minutes: int = Field(default=129600, alias="ARH_PERSISTENT_TOKEN_EXPIRE_MINUTES")  # 90 days
    allowed_origins: str = Field(
        default="http://localhost:5173,http://localhost:3000,http://localhost:8080",
        alias="ARH_ALLOWED_ORIGINS",
    )

    database_url: str = Field(
        default=f"sqlite:///{ROOT_DIR / 'arh_local.db'}",
        alias="DATABASE_URL",
    )
    redis_url: str = Field(default="redis://localhost:6379/0", alias="REDIS_URL")
    celery_broker_url: str = Field(default="redis://localhost:6379/0", alias="CELERY_BROKER_URL")
    celery_result_backend: str = Field(default="redis://localhost:6379/1", alias="CELERY_RESULT_BACKEND")
    celery_task_always_eager: bool = Field(default=False, alias="CELERY_TASK_ALWAYS_EAGER")

    data_dir: Path = Field(default=ROOT_DIR / "datasets", alias="ARH_DATA_DIR")
    logs_dir: Path = Field(default=ROOT_DIR / "logs", alias="ARH_LOGS_DIR")
    max_file_size_mb: int = Field(default=250, alias="ARH_MAX_FILE_SIZE_MB")
    min_free_disk_mb: int = Field(default=512, alias="ARH_MIN_FREE_DISK_MB")

    user_agent: str = Field(
        default="AcademicRepositoryHarvester/1.0 (+https://research.local/arh-bot)",
        alias="ARH_USER_AGENT",
    )
    default_concurrency: int = Field(default=8, alias="ARH_DEFAULT_CONCURRENCY")
    default_rate_limit_rps: float = Field(default=6.0, alias="ARH_DEFAULT_RATE_LIMIT_RPS")
    request_timeout_seconds: int = Field(default=45, alias="ARH_REQUEST_TIMEOUT_SECONDS")
    download_timeout_seconds: int = Field(default=300, alias="ARH_DOWNLOAD_TIMEOUT_SECONDS")
    max_retries: int = Field(default=4, alias="ARH_MAX_RETRIES")
    respect_robots_txt: bool = Field(default=True, alias="ARH_RESPECT_ROBOTS_TXT")
    allow_private_networks: bool = Field(default=False, alias="ARH_ALLOW_PRIVATE_NETWORKS")

    enable_ocr: bool = Field(default=False, alias="ARH_ENABLE_OCR")
    tesseract_cmd: str = Field(default="tesseract", alias="ARH_TESSERACT_CMD")

    init_admin_email: str = Field(default="", alias="ARH_INIT_ADMIN_EMAIL")
    init_admin_password: str = Field(default="", alias="ARH_INIT_ADMIN_PASSWORD")
    init_admin_name: str = Field(default="Lead Researcher", alias="ARH_INIT_ADMIN_NAME")

    @property
    def cors_origins(self) -> List[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
