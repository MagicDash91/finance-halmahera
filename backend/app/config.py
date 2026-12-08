"""Finance service settings, loaded from environment / .env."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore")

    # --- Claude (Finance AI Assistant) ---
    anthropic_api_key: str = ""
    llm_model: str = "claude-haiku-5-5"
    llm_effort: str = "medium"

    # --- LangSmith tracing ---
    langsmith_tracing: bool = False
    langsmith_api_key: str = ""
    langsmith_project: str = "hms-finance-agent"

    # --- Storage ---
    database_url: str = f"sqlite:///{(BASE_DIR / 'data' / 'finance.db').as_posix()}"
    storage_dir: Path = BASE_DIR / "data"

    cors_origins: str = "http://localhost:3010"
    timezone: str = "Asia/Jakarta"

    # --- Business rules (initial configuration, editable by owner) ---
    price_anomaly_pct: float = 20.0          # flag when unit price rises >= this % vs history
    escalation_amount: int = 10_000_000      # expenses >= this need Agent CEO escalation (owner decides)
    material_anomaly_pct: float = 50.0       # price anomaly >= this is escalated as material
    match_name_threshold: int = 80           # rapidfuzz partial_ratio for name in bank description
    reminder_days: str = "7,3,1"             # Google Calendar reminders H-7, H-3, H-1

    # --- Google Calendar: "local" (DB + .ics, no Google account needed) | "google" ---
    calendar_provider: str = "local"
    google_calendar_id: str = ""
    google_service_account_file: str = ""

    # --- n8n / automation callers (X-Api-Key) ---
    automation_api_key: str = "change-me"

    @property
    def reminder_list(self) -> list[int]:
        return sorted({int(x) for x in self.reminder_days.split(",") if x.strip()}, reverse=True)


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.storage_dir.mkdir(parents=True, exist_ok=True)
    return s
