"""Application configuration loaded from environment variables and .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Typed application settings loaded from environment / .env file."""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Server
    app_env: str = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    log_level: str = "INFO"
    log_dir: str = str(BASE_DIR / "data" / "logs")
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Database
    database_url: str = f"sqlite+aiosqlite:///{(BASE_DIR / 'data' / 'sahi_terminal.db').as_posix()}"

    # Sahi Credentials
    sahi_key_id: str = ""
    sahi_secret: str = ""
    sahi_key_type: Literal["REGULAR", "TOTP"] = "REGULAR"
    sahi_totp_secret: str = ""
    sahi_scrip_master_url: str = "https://assets.sahi.com/external/instruments.csv"

    # Token Storage
    use_os_keychain: bool = False
    token_cache_path: str = str(BASE_DIR / "data" / ".sahi_token_cache")

    # Execution & Market Data Defaults
    default_execution_mode: Literal["PAPER", "LIVE"] = "PAPER"
    auto_download_scrip_master: bool = True
    feed_stale_seconds: int = Field(default=15, ge=1)
    default_product_type: Literal["C", "I", "M", "F"] = "I"

    # Risk Limits (Rupees)
    max_daily_loss_inr: float = 25000.0
    max_strategy_loss_inr: float = 10000.0
    max_position_value_inr: float = 500000.0
    max_open_positions: int = 10
    max_order_value_inr: float = 250000.0
    max_orders_per_minute: int = 20
    max_qty_per_order: int = 1800
    fat_finger_pct: float = 5.0
    trading_start_ist: str = "09:15"
    trading_end_ist: str = "15:25"
    auto_squareoff_ist: str = "15:15"

    # Notifications
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_to_email: str = ""

    # AI Analyst (Gemini & Anthropic Claude backend-only; never places orders automatically)
    ai_provider: Literal["auto", "gemini", "anthropic"] = "auto"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5-5"
    ai_timeout_seconds: float = 30.0
    ai_max_calls_per_minute: int = 6
    ai_daily_call_limit: int = 100
    ai_daily_cost_limit_usd: float = 2.0
    ai_cache_ttl_seconds: int = 45
    ai_min_risk_reward: float = 1.2
    ai_second_opinion_mode: Literal["show_only", "block_strong_disagree"] = "show_only"
    ai_disagree_confidence_threshold: int = 75

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings singleton."""
    settings = Settings()
    Path(settings.log_dir).mkdir(parents=True, exist_ok=True)
    Path(settings.token_cache_path).parent.mkdir(parents=True, exist_ok=True)
    return settings
