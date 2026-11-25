from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://digitizer:digitizer-local@127.0.0.1:55436/digitizer"
    storage_dir: Path = ROOT / "storage"
    katex_dir: Path = ROOT / "frontend/node_modules/katex/dist"
    upload_max_bytes: int = Field(default=200_000_000, gt=0)
    pdf_max_pages: int = Field(default=200, gt=0)
    result_max_bytes: int = Field(default=512_000_000, gt=0)
    result_max_entries: int = Field(default=2_000, gt=0)


class MinerUSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    mineru_api_key: SecretStr = SecretStr("")
    mineru_base_url: str = "https://mineru.net/api/v4"
    mineru_model_version: str = "vlm"
    mineru_language: str = "ch"
    mineru_poll_interval_seconds: float = Field(default=3, gt=0)
    mineru_timeout_seconds: int = Field(default=600, gt=0)


@lru_cache
def settings() -> Settings:
    return Settings()
