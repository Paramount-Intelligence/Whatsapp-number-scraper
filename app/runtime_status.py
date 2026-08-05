from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional
import asyncio


@dataclass
class RuntimeStatus:
    """Thread-safe and async-safe runtime status tracker for the service."""

    app_status: str = "starting"
    browser_status: str = "starting"
    login_status: str = "checking"
    monitoring_status: str = "idle"
    csv_number_count: int = 0
    last_scan_time: Optional[str] = None
    last_detected_time: Optional[str] = None
    last_error_summary: Optional[str] = None

    # Historical import tracking
    historical_import_enabled: bool = False
    historical_import_status: str = "NOT_STARTED"
    historical_processed_chats: int = 0
    historical_saved_numbers: int = 0
    historical_duplicates: int = 0
    historical_unresolved: int = 0

    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, init=False)

    def set_app_status(self, status: str) -> None:
        self.app_status = status

    def set_browser_status(self, status: str) -> None:
        self.browser_status = status

    def set_login_status(self, status: str) -> None:
        self.login_status = status

    def set_monitoring_status(self, status: str) -> None:
        self.monitoring_status = status

    def set_csv_count(self, count: int) -> None:
        self.csv_number_count = count

    def update_scan_time(self) -> None:
        self.last_scan_time = datetime.now(timezone.utc).isoformat()

    def update_detected_time(self) -> None:
        self.last_detected_time = datetime.now(timezone.utc).isoformat()

    def set_error(self, error_msg: Optional[str]) -> None:
        self.last_error_summary = error_msg

    # Historical import helpers
    def set_historical_import_status(self, status: str) -> None:
        self.historical_import_status = status

    def update_historical_counters(
        self,
        processed: int = 0,
        saved: int = 0,
        duplicates: int = 0,
        unresolved: int = 0,
    ) -> None:
        self.historical_processed_chats = processed
        self.historical_saved_numbers = saved
        self.historical_duplicates = duplicates
        self.historical_unresolved = unresolved

    def to_dict(self) -> Dict[str, Any]:
        """Return a snapshot of current status without exposing secrets."""
        return {
            "app_status": self.app_status,
            "browser_status": self.browser_status,
            "login_status": self.login_status,
            "monitoring_status": self.monitoring_status,
            "csv_number_count": self.csv_number_count,
            "last_scan_time": self.last_scan_time,
            "last_detected_time": self.last_detected_time,
            "last_error_summary": self.last_error_summary,
            "historical_import_enabled": self.historical_import_enabled,
            "historical_import_status": self.historical_import_status,
            "historical_processed_chats": self.historical_processed_chats,
            "historical_saved_numbers": self.historical_saved_numbers,
            "historical_duplicates": self.historical_duplicates,
            "historical_unresolved": self.historical_unresolved,
        }


runtime_status = RuntimeStatus()
