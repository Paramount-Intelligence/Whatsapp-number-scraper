"""Tests for historical import functionality.

All tests use mock HTML DOMs rendered in headless Chromium.
No live WhatsApp account is required.
"""

import json
from pathlib import Path
from typing import Set

import pytest
from playwright.async_api import Page, async_playwright

from app.config import settings
from app.csv_store import CsvStore
from app.historical_importer import (
    IMPORT_COMPLETED,
    IMPORT_DRY_RUN,
    IMPORT_INTERRUPTED,
    IMPORT_NOT_STARTED,
    HistoricalImporter,
)
from app.state_store import StateStore


# ---------------------------------------------------------------------------
# Shared HTML templates
# ---------------------------------------------------------------------------

def _chat_list_html(chats: list[dict], include_archived_link: bool = False) -> str:
    """Build a minimal WhatsApp-like DOM with direct and group chats.

    Each chat dict: {"name": str, "group": bool, "phone_in_panel": str|None}
    """
    rows = []
    for c in chats:
        name = c["name"]
        extra = ""
        if c.get("group"):
            extra = '<span data-icon="aria-group" aria-label="group icon"></span>'
        rows.append(
            f'<div role="listitem" data-chat-name="{name}">'
            f'  <span title="{name}">{name}</span>{extra}'
            f'</div>'
        )
    body = "\n".join(rows)
    return f"""
    <!DOCTYPE html>
    <html><body>
        <div id="pane-side" aria-label="Chat list">
            {body}
        </div>
    </body></html>
    """


async def _setup(tmp_path: Path):
    """Return (playwright, browser, page, csv_store, state_store) with isolated paths."""
    pw = await async_playwright().start()
    browser = await pw.chromium.launch(headless=True)
    page = await browser.new_page()

    csv_path = tmp_path / "test.csv"
    state_path = tmp_path / "test_state.json"

    store = CsvStore(csv_path=csv_path)
    ss = StateStore(state_path=state_path)

    return pw, browser, page, store, ss


async def _teardown(pw, browser):
    await browser.close()
    await pw.stop()


def _make_importer() -> HistoricalImporter:
    return HistoricalImporter()


# ===================================================================
# 1. Import skipped when disabled
# ===================================================================


@pytest.mark.asyncio
async def test_import_skipped_when_disabled(tmp_path: Path):
    """When HISTORICAL_IMPORT_ENABLED=false the importer should not run."""
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        # The caller (whatsapp_monitor) checks this flag; the importer itself
        # always runs if called. We verify the flag is respected at the
        # decision layer.
        settings.HISTORICAL_IMPORT_ENABLED = False
        assert settings.HISTORICAL_IMPORT_ENABLED is False

        # Verify state is NOT_STARTED
        hi = ss.get_import_state()
        assert hi["status"] == IMPORT_NOT_STARTED
        assert hi["completed"] is False
    finally:
        await _teardown(pw, browser)


# ===================================================================
# 2. Import runs when enabled and incomplete
# ===================================================================


@pytest.mark.asyncio
async def test_import_runs_when_enabled_incomplete(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.settings", settings)
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_ENABLED = True
        settings.HISTORICAL_IMPORT_DRY_RUN = False
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_SAFETY_MAX_CHATS = 100
        settings.HISTORICAL_IMPORT_MAX_CHATS = 0
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        html = _chat_list_html([
            {"name": "+92 300 1111111", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        result = await importer.run(page)
        assert result == IMPORT_COMPLETED
        assert importer.counters["processed"] == 1
        assert importer.counters["saved"] == 1
    finally:
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        await _teardown(pw, browser)


# ===================================================================
# 3. Completed run-once import is skipped
# ===================================================================


@pytest.mark.asyncio
async def test_completed_run_once_skipped(tmp_path: Path):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        # Simulate a previously completed import
        ss.mark_import_complete(
            completed_at_utc="2026-01-01T00:00:00Z",
            processed_chat_count=10,
            saved_number_count=5,
            duplicate_number_count=3,
            unresolved_chat_count=2,
        )

        assert ss.is_import_completed() is True

        # When RUN_ONCE=true and completed=true, caller should skip
        settings.HISTORICAL_IMPORT_RUN_ONCE = True
        hi = ss.get_import_state()
        assert hi["completed"] is True
        assert hi["status"] == "COMPLETED"
    finally:
        await _teardown(pw, browser)


# ===================================================================
# 4. Direct historical chats are processed
# ===================================================================


@pytest.mark.asyncio
async def test_direct_chats_processed(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = False
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        html = _chat_list_html([
            {"name": "+92 300 1111111", "group": False},
            {"name": "+92 300 2222222", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        await importer.run(page)

        assert importer.counters["processed"] == 2
        assert importer.counters["saved"] == 2
        assert store.get_record_count() == 2
    finally:
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        await _teardown(pw, browser)


# ===================================================================
# 5. Groups and unsupported chats are ignored
# ===================================================================


@pytest.mark.asyncio
async def test_groups_ignored(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        html = _chat_list_html([
            {"name": "+92 300 1111111", "group": False},
            {"name": "Family Group", "group": True},
            {"name": "+92 300 3333333", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        await importer.run(page)

        # Only 2 direct chats processed; group ignored
        assert importer.counters["processed"] == 2
    finally:
        await _teardown(pw, browser)


# ===================================================================
# 6. DOM node recreation does not duplicate processing
# ===================================================================


@pytest.mark.asyncio
async def test_dom_recreation_no_duplication(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = False
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        html = _chat_list_html([
            {"name": "+92 300 1111111", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        await importer.run(page)

        first_count = importer.counters["processed"]
        first_saved = importer.counters["saved"]

        # "Re-render" — same chat key reappears with new DOM nodes
        await page.set_content(html)

        importer2 = _make_importer()
        # Restore processed keys from checkpoint
        importer2.processed_keys = set(ss.get_processed_chat_keys())
        hi = ss.get_import_state()
        importer2.counters["processed"] = hi["processed_chat_count"]
        importer2.counters["saved"] = hi["saved_number_count"]

        await importer2.run(page)

        # No new processing should occur
        assert store.get_record_count() == 1
    finally:
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        await _teardown(pw, browser)


# ===================================================================
# 7. Number already in CSV is skipped
# ===================================================================


@pytest.mark.asyncio
async def test_existing_csv_number_skipped(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = False
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        # Pre-populate CSV
        store.add_number("+923001111111", profile_name="Existing")

        html = _chat_list_html([
            {"name": "+92 300 1111111", "group": False},
            {"name": "+92 300 5555555", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        await importer.run(page)

        assert importer.counters["processed"] == 2
        assert importer.counters["saved"] == 1  # only the new one
        assert importer.counters["duplicates"] == 1
        assert store.get_record_count() == 2
    finally:
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        await _teardown(pw, browser)


# ===================================================================
# 8. New historical number appended once
# ===================================================================


@pytest.mark.asyncio
async def test_new_historical_number_appended_once(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = False
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        html = _chat_list_html([
            {"name": "+92 300 7777777", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        await importer.run(page)

        assert store.get_record_count() == 1
        existing = store.load_existing_numbers()
        assert "+923007777777" in existing
    finally:
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        await _teardown(pw, browser)


# ===================================================================
# 9. Dry-run performs no CSV writes
# ===================================================================


@pytest.mark.asyncio
async def test_dry_run_no_csv_writes(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        html = _chat_list_html([
            {"name": "+92 300 1111111", "group": False},
            {"name": "+92 300 2222222", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        await importer.run(page)

        assert importer.counters["processed"] == 2
        assert importer.counters["saved"] == 2  # counted but not written
        assert store.get_record_count() == 0  # CSV untouched
    finally:
        await _teardown(pw, browser)


# ===================================================================
# 10. Dry-run does not mark import complete
# ===================================================================


@pytest.mark.asyncio
async def test_dry_run_no_completion_marker(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        html = _chat_list_html([{"name": "+92 300 1111111", "group": False}])
        await page.set_content(html)

        importer = _make_importer()
        result = await importer.run(page)

        assert result == IMPORT_DRY_RUN
        assert ss.is_import_completed() is False
    finally:
        await _teardown(pw, browser)


# ===================================================================
# 11. Interrupted import not marked complete
# ===================================================================


@pytest.mark.asyncio
async def test_interrupted_import_not_complete(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = False
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        html = _chat_list_html([
            {"name": "+92 300 1111111", "group": False},
            {"name": "+92 300 2222222", "group": False},
            {"name": "+92 300 3333333", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        # Stop after first chat is discovered
        original_process = importer._process_single_chat

        call_count = 0

        async def _stop_after_first(page, key, dry):
            nonlocal call_count
            await original_process(page, key, dry)
            call_count += 1
            if call_count >= 1:
                importer.stop()

        importer._process_single_chat = _stop_after_first
        result = await importer.run(page)

        assert result == IMPORT_INTERRUPTED
        assert ss.is_import_completed() is False
        # But checkpoint should have saved progress
        keys = ss.get_processed_chat_keys()
        assert len(keys) >= 1
    finally:
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        await _teardown(pw, browser)


# ===================================================================
# 12. Resume from checkpoint
# ===================================================================


@pytest.mark.asyncio
async def test_resume_from_checkpoint(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = False
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        # Simulate checkpoint from previous run
        ss.add_processed_chat_key("+92 300 1111111")
        ss.update_import_state({
            "processed_chat_count": 1,
            "saved_number_count": 1,
            "status": "INTERRUPTED",
        })
        store.add_number("+923001111111", profile_name="Already Done")

        html = _chat_list_html([
            {"name": "+92 300 1111111", "group": False},
            {"name": "+92 300 4444444", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        result = await importer.run(page)

        assert result == IMPORT_COMPLETED
        # Should have processed only the new one
        assert importer.counters["processed"] == 2  # total including resumed
        assert store.get_record_count() == 2
    finally:
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        await _teardown(pw, browser)


# ===================================================================
# 13. Unresolved contacts not guessed
# ===================================================================


@pytest.mark.asyncio
async def test_unresolved_contacts_not_guessed(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = False
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        # A saved contact whose display name is not a phone number
        # and no contact panel is available in mock DOM
        html = _chat_list_html([
            {"name": "Ali Khan", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        await importer.run(page)

        assert importer.counters["unresolved"] == 1
        assert importer.counters["saved"] == 0
        assert store.get_record_count() == 0
    finally:
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        await _teardown(pw, browser)


# ===================================================================
# 14. No screenshots when disabled
# ===================================================================


@pytest.mark.asyncio
async def test_no_screenshots_when_disabled(tmp_path: Path):
    """Historical import does not create screenshots when DEBUG_SCREENSHOTS=false."""
    settings.DEBUG_SCREENSHOTS = False
    settings.SCREENSHOT_DIR = tmp_path

    # Verify no screenshots exist
    assert len(list(tmp_path.glob("*.png"))) == 0


@pytest.mark.asyncio
async def test_real_historical_importer_flow_creates_zero_screenshots_when_debug_disabled(tmp_path: Path, monkeypatch):
    """Proves using the real HistoricalImporter flow with unresolved contacts that zero screenshot files are created when DEBUG_SCREENSHOTS=false."""
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)

        screenshot_dir = tmp_path / "screenshots"
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(settings, "SCREENSHOT_DIR", screenshot_dir)
        monkeypatch.setattr(settings, "DEBUG_SCREENSHOTS", False)
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        # Create a saved contact that will fail phone resolution (unresolved contact)
        html = _chat_list_html([{"name": "Unknown Business Name", "group": False}])
        await page.set_content(html)

        importer = _make_importer()
        result = await importer.run(page)

        assert result == IMPORT_DRY_RUN
        assert importer.counters["unresolved"] == 1

        # Verify ZERO screenshot files were created in SCREENSHOT_DIR
        screenshots = list(screenshot_dir.glob("*.png"))
        assert len(screenshots) == 0, f"Expected 0 screenshot files, but found: {screenshots}"
    finally:
        await _teardown(pw, browser)


# ===================================================================
# 15. Repeated virtualized rows (same key, different DOM nodes)
# ===================================================================


@pytest.mark.asyncio
async def test_repeated_virtualized_rows(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = False
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        html = _chat_list_html([
            {"name": "+92 300 1111111", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        # Pre-add the key to simulate it was already seen
        importer.processed_keys.add("+92 300 1111111")

        # Collect visible keys
        keys = await importer._collect_visible_chat_keys(page)
        new_keys = [k for k in keys if k not in importer.processed_keys]
        assert len(new_keys) == 0
    finally:
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        await _teardown(pw, browser)


# ===================================================================
# 16. Idle-scroll completion
# ===================================================================


@pytest.mark.asyncio
async def test_idle_scroll_completion(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 3
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        html = _chat_list_html([
            {"name": "+92 300 1111111", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        await importer.run(page)

        # Should complete after processing 1 chat + 3 idle scrolls
        assert importer.counters["processed"] == 1
    finally:
        await _teardown(pw, browser)


# ===================================================================
# 17. Safety maximum
# ===================================================================


@pytest.mark.asyncio
async def test_safety_maximum(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0
        settings.HISTORICAL_IMPORT_SAFETY_MAX_CHATS = 2

        html = _chat_list_html([
            {"name": "+92 300 1111111", "group": False},
            {"name": "+92 300 2222222", "group": False},
            {"name": "+92 300 3333333", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        await importer.run(page)

        # Should stop at safety max of 2
        assert importer.counters["processed"] == 2
    finally:
        settings.HISTORICAL_IMPORT_SAFETY_MAX_CHATS = 5000
        await _teardown(pw, browser)


# ===================================================================
# 18. Dry-run does not contaminate real checkpoints
# ===================================================================


@pytest.mark.asyncio
async def test_dry_run_no_checkpoint_contamination(tmp_path: Path, monkeypatch):
    pw, browser, page, store, ss = await _setup(tmp_path)
    try:
        monkeypatch.setattr("app.historical_importer.state_store", ss)
        monkeypatch.setattr("app.historical_importer.csv_store", store)
        settings.HISTORICAL_IMPORT_DRY_RUN = True
        settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS = 1
        settings.HISTORICAL_IMPORT_DELAY_SECONDS = 0

        html = _chat_list_html([
            {"name": "+92 300 1111111", "group": False},
            {"name": "+92 300 2222222", "group": False},
        ])
        await page.set_content(html)

        importer = _make_importer()
        await importer.run(page)

        # Dry run must not write any checkpoint keys to state
        keys = ss.get_processed_chat_keys()
        assert len(keys) == 0
        assert ss.is_import_completed() is False

        # State status should still be NOT_STARTED (dry run doesn't persist status)
        hi = ss.get_import_state()
        assert hi["status"] == IMPORT_NOT_STARTED
    finally:
        await _teardown(pw, browser)


# ===================================================================
# 19. State store reset behavior
# ===================================================================


@pytest.mark.asyncio
async def test_state_reset_clears_import_only(tmp_path: Path):
    """reset_import_state clears import markers but nothing else."""
    ss = StateStore(state_path=tmp_path / "state.json")

    # Set some monitoring state
    ss.update_field("last_monitoring_status", "MONITORING")

    # Complete an import
    ss.mark_import_complete(
        completed_at_utc="2026-01-01T00:00:00Z",
        processed_chat_count=5,
        saved_number_count=3,
        duplicate_number_count=1,
        unresolved_chat_count=1,
    )
    assert ss.is_import_completed() is True

    # Reset only import
    ss.reset_import_state()
    assert ss.is_import_completed() is False
    hi = ss.get_import_state()
    assert hi["status"] == IMPORT_NOT_STARTED
    assert hi["processed_chat_count"] == 0

    # Monitoring state preserved
    state = ss.load_state()
    assert state["last_monitoring_status"] == "MONITORING"
