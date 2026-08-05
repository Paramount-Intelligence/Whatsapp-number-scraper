import json
from pathlib import Path
import pytest
from app.state_store import StateStore


@pytest.fixture
def temp_state_file(tmp_path: Path) -> Path:
    return tmp_path / "test_state.json"


def test_state_loads_missing_file_safely(temp_state_file: Path):
    store = StateStore(state_path=temp_state_file)
    state = store.load_state()
    assert isinstance(state, dict)
    assert state["last_monitoring_status"] == "STARTING"


def test_state_saves_valid_json_atomically(temp_state_file: Path):
    store = StateStore(state_path=temp_state_file)
    store.update_field("last_monitoring_status", "active")

    assert temp_state_file.exists()
    with open(temp_state_file, "r", encoding="utf-8") as f:
        data = json.load(f)
        assert data["last_monitoring_status"] == "active"


def test_state_handles_corrupt_json_safely(temp_state_file: Path):
    temp_state_file.parent.mkdir(parents=True, exist_ok=True)
    with open(temp_state_file, "w", encoding="utf-8") as f:
        f.write("{ INVALID JSON CONTENT ...")

    store = StateStore(state_path=temp_state_file)
    state = store.load_state()
    assert isinstance(state, dict)
    assert state["last_monitoring_status"] == "STARTING"
