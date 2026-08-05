import os
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    HEADLESS: bool = False
    WA_PROFILE_DIR: Path = Path("./data/whatsapp-profile")
    CSV_PATH: Path = Path("./data/whatsapp_numbers.csv")
    STATE_PATH: Path = Path("./data/state.json")
    LOG_PATH: Path = Path("./data/app.log")
    SCREENSHOT_DIR: Path = Path("./data/screenshots")
    POLL_INTERVAL_SECONDS: int = 3
    PROCESS_UNREAD_ON_START: bool = False
    ADMIN_TOKEN: str = ""
    EXPORT_TOKEN: str = ""
    ENABLE_DEBUG_ENDPOINTS: bool = False
    DEBUG_SCREENSHOTS: bool = False
    MAX_DEBUG_SCREENSHOTS: int = 20
    DEBUG_SCREENSHOT_RETENTION_HOURS: int = 24
    STARTUP_GRACE_SECONDS: int = 15
    MAX_CHATS_PER_SCAN: int = 1
    MONITOR_TOP_CHAT_ONLY: bool = True
    DRY_RUN: bool = True

    # Historical import settings
    HISTORICAL_IMPORT_ENABLED: bool = False
    HISTORICAL_IMPORT_RUN_ONCE: bool = True
    HISTORICAL_IMPORT_ARCHIVED_CHATS: bool = False
    HISTORICAL_IMPORT_MAX_CHATS: int = 0
    HISTORICAL_IMPORT_DELAY_SECONDS: int = 1
    HISTORICAL_IMPORT_DRY_RUN: bool = True
    HISTORICAL_IMPORT_MAX_IDLE_SCROLLS: int = 5
    HISTORICAL_IMPORT_SAFETY_MAX_CHATS: int = 5000

    PORT: int = 8000
    WHATSAPP_WEB_URL: str = "https://web.whatsapp.com"
    LOGIN_TIMEOUT_SECONDS: int = 300
    MAX_RETRY_DELAY_SECONDS: int = 60

    def ensure_directories(self) -> None:
        """Ensure all required directories exist."""
        for path in [
            self.WA_PROFILE_DIR,
            self.CSV_PATH.parent,
            self.STATE_PATH.parent,
            self.LOG_PATH.parent,
            self.SCREENSHOT_DIR,
        ]:
            path.mkdir(parents=True, exist_ok=True)


settings = Settings()
