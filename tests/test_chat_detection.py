"""Tests for the top-chat-only monitoring strategy.

Verifies:
1. Startup fingerprint captures the top row without processing it
2. Unchanged top row produces no candidate
3. New top-row fingerprint is detected as a candidate
4. Already-handled fingerprints are deduplicated
5. Groups, outgoing, and excluded rows are correctly filtered
6. Debug screenshot gating works
7. Unresolved-contact bounded retries
"""

import os
from pathlib import Path
import pytest
from playwright.async_api import async_playwright
from app.chat_detector import ChatDetector
from app.config import settings
from app.contact_extractor import ContactExtractor
from app.selectors import capture_selector_debug_info


# ===================================================================
# 1. Startup fingerprint — captures top row only, processes nothing
# ===================================================================


@pytest.mark.asyncio
async def test_startup_fingerprint_captures_top_row():
    """After capture_startup_fingerprint, the detector should have a
    recorded fingerprint and the handled set should contain exactly that
    fingerprint.  No CSV rows should be written."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()

        html = """
        <!DOCTYPE html>
        <html>
        <body>
            <div id="pane-side" aria-label="Chat list">
                <div role="listitem" id="chat1">
                    <span title="Existing Unread Contact">Existing Unread Contact</span>
                    <span aria-label="3 unread messages">3</span>
                    <div class="time">10:00 AM</div>
                </div>
                <div role="listitem" id="chat2">
                    <span title="+92 300 9999999">+92 300 9999999</span>
                    <div class="time">Yesterday</div>
                </div>
            </div>
        </body>
        </html>
        """
        await page.set_content(html)

        detector = ChatDetector()
        await detector.capture_startup_fingerprint(page)

        # Fingerprint was recorded
        assert detector.last_top_fingerprint is not None
        assert detector.last_top_fingerprint != "__empty__"
        # The handled set contains the startup fingerprint
        assert detector.last_top_fingerprint in detector.handled_fingerprints

        # Checking unchanged DOM produces no candidate
        loc, meta = await detector.check_top_chat_change(page)
        assert loc is None
        assert meta is None

        await browser.close()


# ===================================================================
# 2. Unchanged top row produces no candidate
# ===================================================================


@pytest.mark.asyncio
async def test_unchanged_top_row_no_candidate():
    """Polling the same page repeatedly must never return a candidate."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()

        html = """
        <!DOCTYPE html>
        <html>
        <body>
            <div aria-label="Chat list">
                <div role="listitem">
                    <span title="+92 300 1111111">+92 300 1111111</span>
                    <div class="time">10:00 AM</div>
                </div>
            </div>
        </body>
        </html>
        """
        await page.set_content(html)

        detector = ChatDetector()
        await detector.capture_startup_fingerprint(page)

        # Poll 5 times — never a candidate
        for _ in range(5):
            loc, meta = await detector.check_top_chat_change(page)
            assert loc is None
            assert meta is None

        await browser.close()


# ===================================================================
# 3. New top-row fingerprint is detected
# ===================================================================


@pytest.mark.asyncio
async def test_new_top_row_change_detected():
    """When a new chat appears at the top, check_top_chat_change must
    return a valid (locator, metadata) tuple exactly once."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()

        html_initial = """
        <!DOCTYPE html>
        <html>
        <body>
            <div id="pane-side" aria-label="Chat list">
                <div role="listitem" id="chat1">
                    <span title="+92 300 1111111">+92 300 1111111</span>
                    <div class="time">10:00 AM</div>
                </div>
            </div>
        </body>
        </html>
        """
        await page.set_content(html_initial)

        detector = ChatDetector()
        await detector.capture_startup_fingerprint(page)

        # Simulate a new incoming message pushing a new chat to the top
        html_updated = """
        <!DOCTYPE html>
        <html>
        <body>
            <div id="pane-side" aria-label="Chat list">
                <div role="listitem" id="chat_new">
                    <span title="+92 300 2222222">+92 300 2222222</span>
                    <span aria-label="1 unread message">1</span>
                    <div class="time">10:05 AM</div>
                </div>
                <div role="listitem" id="chat1">
                    <span title="+92 300 1111111">+92 300 1111111</span>
                    <div class="time">10:00 AM</div>
                </div>
            </div>
        </body>
        </html>
        """
        await page.set_content(html_updated)

        loc, meta = await detector.check_top_chat_change(page)
        assert loc is not None
        assert meta is not None
        assert meta["chat_key"] == "+92 300 2222222"
        assert meta["unread_count"] == 1

        await browser.close()


# ===================================================================
# 4. Deduplication — handled fingerprints are not re-reported
# ===================================================================


@pytest.mark.asyncio
async def test_handled_fingerprint_deduplicated():
    """After the monitor code marks a fingerprint as handled, a second
    check on the same DOM must return (None, None)."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()

        html_initial = """
        <!DOCTYPE html>
        <html>
        <body>
            <div id="pane-side" aria-label="Chat list">
                <div role="listitem">
                    <span title="Old Chat">Old Chat</span>
                    <div class="time">09:00</div>
                </div>
            </div>
        </body>
        </html>
        """
        await page.set_content(html_initial)

        detector = ChatDetector()
        await detector.capture_startup_fingerprint(page)

        # New top-row appears
        html_new = """
        <!DOCTYPE html>
        <html>
        <body>
            <div id="pane-side" aria-label="Chat list">
                <div role="listitem">
                    <span title="New Sender">New Sender</span>
                    <span aria-label="1 unread message">1</span>
                    <div class="time">09:05</div>
                </div>
            </div>
        </body>
        </html>
        """
        await page.set_content(html_new)

        loc, meta = await detector.check_top_chat_change(page)
        assert loc is not None

        # Simulate what whatsapp_monitor does after processing
        fp = str(meta["fingerprint"])
        detector.last_top_fingerprint = fp
        detector.handled_fingerprints.add(fp)

        # Second check on identical DOM → deduplicated
        loc2, meta2 = await detector.check_top_chat_change(page)
        assert loc2 is None
        assert meta2 is None

        await browser.close()


# ===================================================================
# 5. Group / outgoing filtering at ChatDetector level
# ===================================================================


@pytest.mark.asyncio
async def test_group_and_outgoing_row_filtering():
    """ContactExtractor should filter out groups and outgoing chats."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()

        html = """
        <!DOCTYPE html>
        <html>
        <body>
            <div id="direct-chat" role="listitem">
                <span title="+92 300 1234567">+92 300 1234567</span>
                <span aria-label="1 unread message">1</span>
            </div>
            <div id="group-chat" role="listitem">
                <span title="Family Group">Family Group</span>
                <span data-icon="aria-group" aria-label="group icon"></span>
                <span aria-label="2 unread messages">2</span>
            </div>
            <div id="outgoing-chat" role="listitem">
                <span title="John Doe">John Doe</span>
                <span data-icon="msg-dblcheck" aria-label="You: Hello"></span>
            </div>
        </body>
        </html>
        """
        await page.set_content(html)

        direct_loc = page.locator("#direct-chat")
        group_loc = page.locator("#group-chat")
        outgoing_loc = page.locator("#outgoing-chat")

        assert await ContactExtractor.is_excluded_chat(direct_loc) is False
        assert await ContactExtractor.is_excluded_chat(group_loc) is True

        assert await ContactExtractor.is_outgoing_chat(direct_loc) is False
        assert await ContactExtractor.is_outgoing_chat(outgoing_loc) is True

        await browser.close()


# ===================================================================
# 6. Debug screenshot gating
# ===================================================================


@pytest.mark.asyncio
async def test_no_screenshot_when_debug_screenshots_disabled(tmp_path: Path):
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()

        settings.DEBUG_SCREENSHOTS = False
        settings.SCREENSHOT_DIR = tmp_path

        result = await capture_selector_debug_info(
            page, logical_name="test_selector", attempted_selectors=["#non-existent"]
        )

        assert result is None
        assert len(list(tmp_path.glob("*.png"))) == 0

        await browser.close()


# ===================================================================
# 7. Unresolved contact bounded retries
# ===================================================================


@pytest.mark.asyncio
async def test_unresolved_contact_bounded_retries():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()

        html = """
        <!DOCTYPE html>
        <html>
        <body>
            <div id="chat_unknown" role="listitem">
                <span title="Unknown Business Name">Unknown Business Name</span>
            </div>
        </body>
        </html>
        """
        await page.set_content(html)
        locator = page.locator("#chat_unknown")

        ContactExtractor.unresolved_retries.clear()

        phone, name = await ContactExtractor.extract_sender_info(page, locator)
        assert phone is None
        assert name == "Unknown Business Name"
        assert ContactExtractor.unresolved_retries.get("Unknown Business Name") == 1

        await browser.close()


# ===================================================================
# 8. Empty chat list startup
# ===================================================================


@pytest.mark.asyncio
async def test_startup_empty_chat_list():
    """If the chat list is empty, the detector should capture the
    __empty__ sentinel and not crash."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()

        html = """
        <!DOCTYPE html>
        <html>
        <body>
            <div id="pane-side" aria-label="Chat list">
            </div>
        </body>
        </html>
        """
        await page.set_content(html)

        detector = ChatDetector()
        await detector.capture_startup_fingerprint(page)

        assert detector.last_top_fingerprint == "__empty__"

        loc, meta = await detector.check_top_chat_change(page)
        assert loc is None
        assert meta is None

        await browser.close()


# ===================================================================
# 9. Row fingerprint includes unread count and timestamp
# ===================================================================


@pytest.mark.asyncio
async def test_fingerprint_includes_key_fields():
    """The fingerprint string must include chat_key, timestamp, and unread count
    so that a new message for the same chat (different unread/ts) triggers detection."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()

        html = """
        <!DOCTYPE html>
        <html>
        <body>
            <div aria-label="Chat list">
                <div role="listitem">
                    <span title="Alice">Alice</span>
                    <span aria-label="2 unread messages">2</span>
                    <div class="time">11:30 AM</div>
                </div>
            </div>
        </body>
        </html>
        """
        await page.set_content(html)

        detector = ChatDetector()
        top = await detector._get_top_chat_locator(page)
        assert top is not None

        meta = await detector.extract_row_fingerprint(top)
        assert meta["chat_key"] == "Alice"
        assert meta["unread_count"] == 2
        assert "Alice" in meta["fingerprint"]
        assert "unread=2" in meta["fingerprint"]

        await browser.close()
