import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
from app.config import settings
from app.logging_config import logger


# Default structure for historical import state
_DEFAULT_IMPORT_STATE: Dict[str, Any] = {
    "status": "NOT_STARTED",
    "completed": False,
    "completed_at_utc": None,
    "processed_chat_count": 0,
    "saved_number_count": 0,
    "duplicate_number_count": 0,
    "unresolved_chat_count": 0,
    "processed_chat_keys": [],
}


class StateStore:
    """Manages internal processing state with atomic JSON file persistence."""

    def __init__(self, state_path: Optional[Path] = None):
        self._custom_state_path = state_path

    @property
    def state_path(self) -> Path:
        return self._custom_state_path or settings.STATE_PATH

    def load_state(self) -> Dict[str, Any]:
        """Load state from disk. Returns default structure if missing or corrupt."""
        default_state: Dict[str, Any] = {
            "last_successful_scan_utc": None,
            "last_monitoring_status": "STARTING",
            "last_login_status": "checking",
            "last_unresolved_contact_info": {},
            "baseline_chats": {},
            "processed_event_fingerprints": [],
            "historical_import": dict(_DEFAULT_IMPORT_STATE),
        }

        if not self.state_path.exists():
            return default_state

        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    # Ensure historical_import sub-dict has all default keys
                    hi = data.get("historical_import", {})
                    merged_hi = dict(_DEFAULT_IMPORT_STATE)
                    if isinstance(hi, dict):
                        merged_hi.update(hi)
                    data["historical_import"] = merged_hi
                    default_state.update(data)
                    return default_state
        except Exception as exc:
            logger.warning(
                f"Failed to parse state file at {self.state_path}: {exc}. Using default state."
            )

        return default_state

    def save_state(self, state: Dict[str, Any]) -> None:
        """Write state to disk atomically using temporary file replacement.

        Ensures atomic persistence to avoid state corruption during power or process failure.
        """
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.state_path.with_suffix(".tmp")

        try:
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())

            os.replace(temp_path, self.state_path)
        except Exception as exc:
            logger.error(f"Failed to atomically write state file {self.state_path}: {exc}")
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except Exception:
                    pass

    def update_field(self, key: str, value: Any) -> None:
        """Helper method to update a single state key and immediately save."""
        state = self.load_state()
        state[key] = value
        self.save_state(state)

    # ------------------------------------------------------------------
    # Historical import helpers
    # ------------------------------------------------------------------

    def get_import_state(self) -> Dict[str, Any]:
        """Return the historical_import sub-dict from current state."""
        state = self.load_state()
        return state.get("historical_import", dict(_DEFAULT_IMPORT_STATE))

    def update_import_state(self, updates: Dict[str, Any]) -> None:
        """Merge updates into the historical_import sub-dict and persist."""
        state = self.load_state()
        hi = state.get("historical_import", dict(_DEFAULT_IMPORT_STATE))
        hi.update(updates)
        state["historical_import"] = hi
        self.save_state(state)

    def mark_import_complete(
        self,
        completed_at_utc: str,
        processed_chat_count: int,
        saved_number_count: int,
        duplicate_number_count: int,
        unresolved_chat_count: int,
    ) -> None:
        """Atomically mark the historical import as completed."""
        state = self.load_state()
        hi = state.get("historical_import", dict(_DEFAULT_IMPORT_STATE))
        hi["status"] = "COMPLETED"
        hi["completed"] = True
        hi["completed_at_utc"] = completed_at_utc
        hi["processed_chat_count"] = processed_chat_count
        hi["saved_number_count"] = saved_number_count
        hi["duplicate_number_count"] = duplicate_number_count
        hi["unresolved_chat_count"] = unresolved_chat_count
        state["historical_import"] = hi
        self.save_state(state)

    def reset_import_state(self) -> None:
        """Clear only the historical-import completion marker and counters.

        Does not delete the CSV or WhatsApp profile.
        """
        state = self.load_state()
        state["historical_import"] = dict(_DEFAULT_IMPORT_STATE)
        self.save_state(state)

    def get_processed_chat_keys(self) -> List[str]:
        """Return the list of chat keys already processed in a previous (possibly interrupted) run."""
        hi = self.get_import_state()
        return list(hi.get("processed_chat_keys", []))

    def add_processed_chat_key(self, chat_key: str) -> None:
        """Append a single chat key to the checkpoint list and persist."""
        state = self.load_state()
        hi = state.get("historical_import", dict(_DEFAULT_IMPORT_STATE))
        keys = list(hi.get("processed_chat_keys", []))
        if chat_key not in keys:
            keys.append(chat_key)
        hi["processed_chat_keys"] = keys
        state["historical_import"] = hi
        self.save_state(state)

    def is_import_completed(self) -> bool:
        """Check whether the historical import has already completed."""
        hi = self.get_import_state()
        return bool(hi.get("completed", False))


state_store = StateStore()
