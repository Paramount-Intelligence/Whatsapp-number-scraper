import csv
import hashlib
from pathlib import Path
import pytest
from app.config import settings
from app.csv_store import CsvStore


@pytest.fixture
def temp_csv(tmp_path: Path) -> Path:
    return tmp_path / "test_whatsapp_numbers.csv"


def test_import_has_zero_side_effects(tmp_path: Path):
    """Proves instantiating CsvStore without explicit call to ensure_file_exists or add_number creates no files."""
    dummy_path = tmp_path / "non_existent_dir" / "test.csv"
    store = CsvStore(csv_path=dummy_path)
    assert not dummy_path.exists()
    assert not dummy_path.parent.exists()


def test_csv_creates_with_header(temp_csv: Path):
    store = CsvStore(csv_path=temp_csv)
    store.ensure_file_exists()
    assert temp_csv.exists()

    with open(temp_csv, "r", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        assert header == ["phone_number", "profile_name", "first_seen_utc"]


def test_csv_appends_new_number_and_rejects_duplicate(temp_csv: Path):
    store = CsvStore(csv_path=temp_csv)

    # First insert
    added1 = store.add_number("+923001234567", profile_name="Ali Khan")
    assert added1 is True
    assert store.get_record_count() == 1

    # Duplicate insert attempt
    added2 = store.add_number("+92 300 1234567", profile_name="Ali Khan Duplicate")
    assert added2 is False
    assert store.get_record_count() == 1


def test_csv_preserves_commas_and_utf8_names(temp_csv: Path):
    store = CsvStore(csv_path=temp_csv)

    name_with_comma = "Khan, Ali"
    utf8_name = "محمد علي"

    store.add_number("+923001111111", profile_name=name_with_comma)
    store.add_number("+923002222222", profile_name=utf8_name)

    with open(temp_csv, "r", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = list(reader)

        assert len(rows) == 2
        assert rows[0][0] == "+923001111111"
        assert rows[0][1] == name_with_comma
        assert rows[1][0] == "+923002222222"
        assert rows[1][1] == utf8_name


def test_production_csv_unmodified():
    """Proves the production CSV file in data/whatsapp_numbers.csv is untouched by tests."""
    prod_csv = Path("./data/whatsapp_numbers.csv")
    if prod_csv.exists():
        content = prod_csv.read_bytes()
        expected_hash = "d5babbdaa33a1bbd8114081715114577cb86616bd6192a38a1bc3a67f241447a"
        actual_hash = hashlib.sha256(content).hexdigest()
        assert actual_hash == expected_hash, "Production CSV hash was modified during test suite!"
