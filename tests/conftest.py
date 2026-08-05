"""Global pytest configuration and isolation fixtures."""

import hashlib
from pathlib import Path
import pytest
from app.config import settings

# Path to real project production CSV, resolved independently of patched settings
REAL_PROD_CSV = (Path(__file__).resolve().parent.parent / "data" / "whatsapp_numbers.csv").resolve()


@pytest.fixture(scope="session", autouse=True)
def guard_production_csv_integrity(request):
    """Session-scoped autouse fixture that records production CSV hash at session start
    and verifies it remains 100% untouched after all tests in the session finish.
    """
    existed_at_start = REAL_PROD_CSV.exists()
    start_bytes = b""
    start_hash = ""

    if existed_at_start:
        start_bytes = REAL_PROD_CSV.read_bytes()
        start_hash = hashlib.sha256(start_bytes).hexdigest()
        print(f"\n[SESSION INTEGRITY GUARD START] Real CSV SHA-256: {start_hash}")
    else:
        print(f"\n[SESSION INTEGRITY GUARD START] Real CSV does not exist at {REAL_PROD_CSV}")

    yield

    existed_at_finish = REAL_PROD_CSV.exists()

    if existed_at_start != existed_at_finish:
        err_msg = (
            f"CRITICAL: Production CSV existence changed during test session! "
            f"Existed at start: {existed_at_start}, Exists at finish: {existed_at_finish}"
        )
        print(f"\n[SESSION INTEGRITY GUARD FAILURE] {err_msg}")
        pytest.fail(err_msg)

    if existed_at_start:
        finish_bytes = REAL_PROD_CSV.read_bytes()
        finish_hash = hashlib.sha256(finish_bytes).hexdigest()
        print(f"\n[SESSION INTEGRITY GUARD FINISH] Real CSV SHA-256: {finish_hash}")

        if start_hash != finish_hash or start_bytes != finish_bytes:
            err_msg = (
                f"CRITICAL: Production CSV content was modified during test session!\n"
                f"Start SHA-256:  {start_hash}\n"
                f"Finish SHA-256: {finish_hash}"
            )
            print(f"\n[SESSION INTEGRITY GUARD FAILURE] {err_msg}")
            pytest.fail(err_msg)


@pytest.fixture(autouse=True)
def isolate_test_environment(tmp_path: Path, monkeypatch):
    """Function-scoped autouse fixture ensuring all tests use isolated temporary paths and never touch real ./data files."""
    test_data_dir = tmp_path / "test_data"
    test_data_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(settings, "WA_PROFILE_DIR", test_data_dir / "whatsapp-profile")
    monkeypatch.setattr(settings, "CSV_PATH", test_data_dir / "whatsapp_numbers.csv")
    monkeypatch.setattr(settings, "STATE_PATH", test_data_dir / "state.json")
    monkeypatch.setattr(settings, "LOG_PATH", test_data_dir / "app.log")
    monkeypatch.setattr(settings, "SCREENSHOT_DIR", test_data_dir / "screenshots")
