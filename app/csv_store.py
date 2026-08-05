import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Set
import portalocker
from app.config import settings
from app.logging_config import logger
from app.phone_utils import normalize_phone_number


class CsvStore:
    """Thread-safe and process-safe CSV store with cross-platform file locking."""

    HEADER = ["phone_number", "profile_name", "first_seen_utc"]

    def __init__(self, csv_path: Optional[Path] = None):
        self._custom_csv_path = csv_path

    @property
    def csv_path(self) -> Path:
        return self._custom_csv_path or settings.CSV_PATH

    def ensure_file_exists(self) -> None:
        """Initialize the CSV file with headers if it does not exist."""
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.csv_path.exists() or self.csv_path.stat().st_size == 0:
            with portalocker.Lock(
                self.csv_path, "w", encoding="utf-8", newline="", timeout=10
            ) as f:
                writer = csv.writer(f)
                writer.writerow(self.HEADER)
                logger.info(f"Initialized CSV file with header at {self.csv_path}")

    def load_existing_numbers(self) -> Set[str]:
        """Load all existing normalized phone numbers from the CSV file into a set."""
        existing_numbers: Set[str] = set()
        if not self.csv_path.exists():
            return existing_numbers

        with portalocker.Lock(
            self.csv_path, "r", encoding="utf-8", newline="", timeout=10
        ) as f:
            reader = csv.reader(f)
            header = next(reader, None)
            for row in reader:
                if row and len(row) > 0:
                    normalized = normalize_phone_number(row[0])
                    if normalized:
                        existing_numbers.add(normalized)
        return existing_numbers

    def get_record_count(self) -> int:
        """Return total number of unique phone records in CSV."""
        return len(self.load_existing_numbers())

    def add_number(
        self,
        phone_number: str,
        profile_name: Optional[str] = None,
        timestamp_utc: Optional[str] = None,
    ) -> bool:
        """Add a new phone number to the CSV file if it is not already present.

        Locking and duplicate checking happen inside the same file lock transaction.
        Returns True if a new row was appended, False if skipped as duplicate or invalid.
        """
        normalized = normalize_phone_number(phone_number)
        if not normalized:
            logger.warning(
                f"Attempted to save invalid phone number: '{phone_number}'"
            )
            return False

        clean_name = (profile_name or "").strip()
        timestamp_str = (
            timestamp_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        )

        import os

        self.ensure_file_exists()

        with portalocker.Lock(
            self.csv_path, "r+", encoding="utf-8", newline="", timeout=10
        ) as f:
            reader = csv.reader(f)
            header = next(reader, None)
            existing_numbers: Set[str] = set()

            for row in reader:
                if row and len(row) > 0:
                    norm_row = normalize_phone_number(row[0])
                    if norm_row:
                        existing_numbers.add(norm_row)

            if normalized in existing_numbers:
                logger.info(f"Duplicate phone number skipped: {normalized}")
                return False

            writer = csv.writer(f)
            writer.writerow([normalized, clean_name, timestamp_str])
            f.flush()
            os.fsync(f.fileno())
            logger.info(
                f"New unique phone number saved: {normalized} (Name: '{clean_name}')"
            )
            return True


csv_store = CsvStore()
