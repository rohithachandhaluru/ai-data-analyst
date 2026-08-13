from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ROOT / ".env"), extra="ignore")

    mongodb_uri: str = ""
    mongodb_db: str = "ai_data_analyst"

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_embedding_model: str = "text-embedding-004"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"

    duckdb_path: str = str(ROOT / "data" / "warehouse.duckdb")
    upload_dir: str = str(ROOT / "data" / "uploads")

    max_upload_mb: int = 100
    sql_timeout_seconds: float = 20.0
    sql_max_rows: int = 5000
    agent_max_steps: int = 12
    agent_time_limit_seconds: float = 240.0
    agent_token_budget: int = 250_000
    sql_max_retries: int = 2

    cors_origins: str = "http://localhost:5173"


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    Path(s.duckdb_path).parent.mkdir(parents=True, exist_ok=True)
    Path(s.upload_dir).mkdir(parents=True, exist_ok=True)
    return s
