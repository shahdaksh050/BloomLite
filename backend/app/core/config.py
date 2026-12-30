from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(ROOT_DIR / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Runtime
    bloomlite_env: str = "development"
    database_url: str = "sqlite:///./data/bloomlite.db"
    redis_url: str = ""
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    bloomlite_public_url: str = "http://localhost:3000"
    bloomlite_api_token: str = ""  # Optional; when set, required as X-BloomLite-Token on mutating routes & /ws/live

    # LLM (Gemini primary + deterministic fallback)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"

    # Free optional APIs
    fred_api_key: str = ""
    eia_api_key: str = ""
    acled_api_key: str = ""
    acled_email: str = ""
    nasa_firms_map_key: str = ""

    # Real-time free broker / IEX slots
    alpaca_api_key: str = ""
    alpaca_api_secret: str = ""
    finnhub_api_key: str = ""
    angel_api_key: str = ""
    fyers_app_id: str = ""
    dhan_access_token: str = ""

    # Alerts
    discord_webhook_url: str = ""
    discord_shock_webhook_url: str = ""
    alert_cooldown_seconds: int = 300
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_pass: str = ""
    smtp_from: str = ""
    smtp_to: str = ""
    smtp_use_tls: bool = True

    # Shock & freshness thresholds
    shock_pct_5m_threshold: float = 1.5
    shock_pct_1d_threshold: float = 3.0
    shock_rvol_threshold: float = 2.5
    shock_zscore_threshold: float = 2.8
    max_intraday_tick_age_seconds: int = 10
    poll_interval_market_seconds: int = 60
    poll_interval_news_seconds: int = 180
    poll_interval_geo_seconds: int = 300
    poll_interval_ipo_seconds: int = 600

    # Rate-limit-safe bulk scanner ("core" | "standard" | "expanded")
    scanner_tier: str = "standard"
    scanner_chunk_size: int = 50
    scanner_stage2_limit: int = 100
    scanner_stage2_drip_per_cycle: int = 16
    scanner_min_price_us: float = 5.0
    scanner_min_price_in: float = 50.0

    # Artifacts (rendered chart PNGs for alerts)
    charts_dir: str = "./data/charts"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def has_gemini(self) -> bool:
        return bool(self.gemini_api_key.strip())

    @property
    def has_discord(self) -> bool:
        return bool(self.discord_webhook_url.strip() or self.discord_shock_webhook_url.strip())

    @property
    def has_smtp(self) -> bool:
        return bool(self.smtp_host.strip() and self.smtp_to.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
