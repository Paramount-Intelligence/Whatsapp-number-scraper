"""One-time historical import of phone numbers from existing WhatsApp direct chats.

This module is completely separate from the top-chat monitoring detector.
It uses its own chat-list traversal, its own contact extraction logic,
and its own state management.

It does NOT import the phone's complete address book — only contacts that
have an existing direct one-to-one WhatsApp chat visible in WhatsApp Web.

NOTE: Opening chats in headless mode will still mark messages as read
on WhatsApp's servers.  This is inherent to WhatsApp Web and cannot
be prevented.
"""

import asyncio
import re
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set, Tuple

from playwright.async_api import Locator, Page

from app.config import settings
from app.csv_store import csv_store
from app.logging_config import logger
from app.phone_utils import is_valid_phone_number, normalize_phone_number
from app.runtime_status import runtime_status
from app.selectors import (
    SELECTORS_CHAT_HEADER_CLICKABLE,
    SELECTORS_CHAT_HEADER_TITLE,
    SELECTORS_CHAT_ITEM,
    SELECTORS_CHAT_LIST,
    SELECTORS_CONTACT_INFO_CLOSE,
    SELECTORS_CONTACT_INFO_PANEL,
    SELECTORS_CONTACT_INFO_PHONE,
    SELECTORS_GROUP_EXCLUSION,
    capture_selector_debug_info,
    find_first_matching_locator,
)
from app.state_store import state_store


# ---------------------------------------------------------------------------
# Import status constants
# ---------------------------------------------------------------------------

IMPORT_NOT_STARTED = "NOT_STARTED"
IMPORT_DRY_RUN = "DRY_RUN"
IMPORT_RUNNING = "RUNNING"
IMPORT_COMPLETED = "COMPLETED"
IMPORT_FAILED = "FAILED"
IMPORT_INTERRUPTED = "INTERRUPTED"


class HistoricalImporter:
    """Scans existing direct WhatsApp chats and extracts unique phone numbers.

    Uses a deterministic scroll-completion strategy:
    - Tracks logical chat-key set across scrolls
    - Detects bottom-of-list via consecutive idle scrolls (no new keys)
    - Enforces HISTORICAL_IMPORT_SAFETY_MAX_CHATS hard cap

    Chat keys are display-name strings (e.g. "Ali Khan" or "+92 300 1234567"),
    never DOM node identity or row position.
    """

    def __init__(self) -> None:
        self.processed_keys: Set[str] = set()
        self.unresolved_retries: Dict[str, int] = {}
        self.counters = {
            "processed": 0,
            "saved": 0,
            "duplicates": 0,
            "unresolved": 0,
        }
        self._running = False

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    async def run(self, page: Page) -> str:
        """Execute the historical import.  Returns final status string."""
        self._running = True
        is_dry_run = settings.HISTORICAL_IMPORT_DRY_RUN

        status_label = IMPORT_DRY_RUN if is_dry_run else IMPORT_RUNNING
        runtime_status.set_historical_import_status(status_label)

        if not is_dry_run:
            state_store.update_import_state({"status": status_label})

        # Restore checkpoint (only for real runs, not dry-run)
        if not is_dry_run:
            checkpoint_keys = state_store.get_processed_chat_keys()
            self.processed_keys = set(checkpoint_keys)
            hi = state_store.get_import_state()
            self.counters["processed"] = hi.get("processed_chat_count", 0)
            self.counters["saved"] = hi.get("saved_number_count", 0)
            self.counters["duplicates"] = hi.get("duplicate_number_count", 0)
            self.counters["unresolved"] = hi.get("unresolved_chat_count", 0)
            if self.processed_keys:
                logger.info(
                    f"Resuming historical import from checkpoint: "
                    f"{len(self.processed_keys)} chats already processed"
                )
        else:
            self.processed_keys = set()

        logger.info(
            f"Historical import started (dry_run={is_dry_run}, "
            f"max_chats={settings.HISTORICAL_IMPORT_MAX_CHATS}, "
            f"safety_max={settings.HISTORICAL_IMPORT_SAFETY_MAX_CHATS})"
        )

        try:
            await self._traverse_chat_list(page)

            if not self._running:
                logger.warning("Historical import interrupted by stop signal")
                if not is_dry_run:
                    state_store.update_import_state({"status": IMPORT_INTERRUPTED})
                runtime_status.set_historical_import_status(IMPORT_INTERRUPTED)
                return IMPORT_INTERRUPTED

            # Mark completed only for real runs
            if not is_dry_run:
                now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                state_store.mark_import_complete(
                    completed_at_utc=now_utc,
                    processed_chat_count=self.counters["processed"],
                    saved_number_count=self.counters["saved"],
                    duplicate_number_count=self.counters["duplicates"],
                    unresolved_chat_count=self.counters["unresolved"],
                )
                logger.info(
                    f"Historical import COMPLETED: "
                    f"{self.counters['processed']} chats processed, "
                    f"{self.counters['saved']} saved, "
                    f"{self.counters['duplicates']} duplicates, "
                    f"{self.counters['unresolved']} unresolved"
                )
            else:
                logger.info(
                    f"Historical import DRY RUN finished: "
                    f"{self.counters['processed']} chats inspected, "
                    f"{self.counters['saved']} would be saved, "
                    f"{self.counters['duplicates']} duplicates, "
                    f"{self.counters['unresolved']} unresolved "
                    f"(no CSV writes, no completion marker)"
                )

            runtime_status.set_historical_import_status(
                IMPORT_COMPLETED if not is_dry_run else IMPORT_DRY_RUN
            )
            self._update_runtime_counters()
            return IMPORT_COMPLETED if not is_dry_run else IMPORT_DRY_RUN

        except Exception as exc:
            logger.error(f"Historical import FAILED: {exc}")
            if not is_dry_run:
                state_store.update_import_state({"status": IMPORT_FAILED})
            runtime_status.set_historical_import_status(IMPORT_FAILED)
            self._update_runtime_counters()
            return IMPORT_FAILED

    def stop(self) -> None:
        """Signal the importer to stop gracefully."""
        self._running = False

    # ------------------------------------------------------------------
    # Chat-list traversal with scroll completion detection
    # ------------------------------------------------------------------

    async def _traverse_chat_list(self, page: Page) -> None:
        """Scroll through the chat list, discover direct chat keys, process each."""
        idle_scrolls = 0
        max_idle = settings.HISTORICAL_IMPORT_MAX_IDLE_SCROLLS
        safety_max = settings.HISTORICAL_IMPORT_SAFETY_MAX_CHATS
        user_max = settings.HISTORICAL_IMPORT_MAX_CHATS
        delay = settings.HISTORICAL_IMPORT_DELAY_SECONDS
        is_dry_run = settings.HISTORICAL_IMPORT_DRY_RUN

        known_keys_before_scroll: Set[str] = set()

        while self._running:
            # Enforce safety cap
            if self.counters["processed"] >= safety_max:
                logger.warning(
                    f"Safety maximum reached ({safety_max}). Stopping import."
                )
                break

            # Enforce user-configured cap
            if user_max > 0 and self.counters["processed"] >= user_max:
                logger.info(
                    f"User-configured maximum reached ({user_max}). Stopping import."
                )
                break

            # Discover chat rows currently visible in the DOM
            chat_keys = await self._collect_visible_chat_keys(page)

            # Filter to unprocessed direct chats only
            new_keys = [k for k in chat_keys if k not in self.processed_keys]

            if not new_keys:
                idle_scrolls += 1
                logger.debug(
                    f"No new chats found after scroll (idle={idle_scrolls}/{max_idle})"
                )
                if idle_scrolls >= max_idle:
                    logger.info(
                        f"Scroll completion: {max_idle} consecutive idle scrolls. "
                        f"All reachable chats processed."
                    )
                    break

                # Scroll down to reveal more chats
                await self._scroll_chat_list(page)
                await asyncio.sleep(delay)
                continue

            # Reset idle counter when we find new chats
            idle_scrolls = 0

            for chat_key in new_keys:
                if not self._running:
                    break
                if self.counters["processed"] >= safety_max:
                    break
                if user_max > 0 and self.counters["processed"] >= user_max:
                    break

                await self._process_single_chat(page, chat_key, is_dry_run)
                await asyncio.sleep(delay)

            # After processing visible chats, scroll for more
            await self._scroll_chat_list(page)
            await asyncio.sleep(delay)

    async def _collect_visible_chat_keys(self, page: Page) -> List[str]:
        """Extract display-name chat keys from all currently visible chat rows.

        Skips groups, communities, channels, status, and broadcast lists.
        Returns a list of unique string keys (display names / phone numbers).
        """
        keys: List[str] = []

        chat_list_loc, _ = await find_first_matching_locator(
            page, SELECTORS_CHAT_LIST, timeout_ms=3000, logical_name="chat_list_container"
        )
        if not chat_list_loc:
            return keys

        for item_selector in SELECTORS_CHAT_ITEM:
            items = chat_list_loc.locator(item_selector)
            count = await items.count()
            if count == 0:
                continue

            for i in range(count):
                try:
                    row = items.nth(i)
                    if not await row.is_visible(timeout=500):
                        continue

                    # Check exclusions (group, channel, etc.)
                    excluded = False
                    for sel in SELECTORS_GROUP_EXCLUSION:
                        try:
                            if await row.locator(sel).count() > 0:
                                excluded = True
                                break
                        except Exception:
                            continue
                    if excluded:
                        continue

                    # Extract the chat key (display name)
                    chat_key = await self._extract_chat_key_from_row(row)
                    if chat_key and chat_key not in keys:
                        keys.append(chat_key)
                except Exception:
                    continue

            if keys:
                break  # Use first matching item selector that yields results

        return keys

    async def _extract_chat_key_from_row(self, row: Locator) -> Optional[str]:
        """Get the display name from a chat row element."""
        try:
            title_el = row.locator("span[title], div[title], span[dir='auto']").first
            if await title_el.count() > 0:
                key = (
                    await title_el.get_attribute("title")
                    or await title_el.text_content()
                    or ""
                ).strip()
                return key if key else None
        except Exception:
            pass
        return None

    async def _scroll_chat_list(self, page: Page) -> None:
        """Scroll the chat list pane down to reveal more chats."""
        try:
            chat_list_loc, _ = await find_first_matching_locator(
                page, SELECTORS_CHAT_LIST, timeout_ms=2000, logical_name="chat_list_scroll"
            )
            if chat_list_loc:
                await chat_list_loc.evaluate("el => el.scrollTop += el.clientHeight")
        except Exception as exc:
            logger.debug(f"Scroll failed: {exc}")

    # ------------------------------------------------------------------
    # Per-chat processing with dedicated extraction
    # ------------------------------------------------------------------

    async def _process_single_chat(
        self, page: Page, chat_key: str, is_dry_run: bool
    ) -> None:
        """Click a single chat row by its key, extract the phone number, save if appropriate."""
        self.processed_keys.add(chat_key)
        self.counters["processed"] += 1

        logger.info(
            f"Historical import: processing chat '{chat_key}' "
            f"({self.counters['processed']} total)"
        )

        # First check: is the chat key itself a phone number (unsaved contact)?
        norm = normalize_phone_number(chat_key)
        if norm and is_valid_phone_number(norm):
            self._record_number(norm, chat_key, is_dry_run)
            self._checkpoint(is_dry_run, chat_key)
            self._update_runtime_counters()
            return

        # Need to click the chat and extract from header / contact info panel
        phone = await self._extract_historical_contact(page, chat_key)
        if phone:
            self._record_number(phone, chat_key, is_dry_run)
        else:
            self.counters["unresolved"] += 1
            retries = self.unresolved_retries.get(chat_key, 0)
            logger.info(f"Historical contact unresolved: '{chat_key}' (attempt {retries + 1})")
            if retries == 0 and settings.DEBUG_SCREENSHOTS:
                safe_name = re.sub(r"\W+", "_", chat_key)
                await capture_selector_debug_info(
                    page,
                    logical_name=f"historical_unresolved_{safe_name}",
                    attempted_selectors=SELECTORS_CONTACT_INFO_PHONE,
                )
            self.unresolved_retries[chat_key] = retries + 1

        self._checkpoint(is_dry_run, chat_key)
        self._update_runtime_counters()

    async def _extract_historical_contact(
        self, page: Page, chat_key: str
    ) -> Optional[str]:
        """Dedicated historical-contact extraction method.

        Unlike extract_sender_info() which is designed for new incoming messages,
        this method:
        - Finds and clicks a chat row by its display name
        - Reads the header title for phone numbers
        - Opens the contact info panel when necessary
        - Closes the panel before returning
        - Does not require an unread badge or incoming message indicator
        """
        # Find and click the chat row
        clicked = await self._click_chat_by_key(page, chat_key)
        if not clicked:
            logger.debug(f"Could not click chat row for '{chat_key}'")
            return None

        await page.wait_for_timeout(500)

        # Try reading the header title (works for unsaved contacts)
        phone = await self._read_header_phone(page)
        if phone:
            return phone

        # Open contact info panel for saved contacts
        phone = await self._extract_from_contact_panel(page)
        return phone

    async def _click_chat_by_key(self, page: Page, chat_key: str) -> bool:
        """Find a chat row with matching title and click it."""
        chat_list_loc, _ = await find_first_matching_locator(
            page, SELECTORS_CHAT_LIST, timeout_ms=3000, logical_name="chat_list_container"
        )
        if not chat_list_loc:
            return False

        for item_selector in SELECTORS_CHAT_ITEM:
            items = chat_list_loc.locator(item_selector)
            count = await items.count()
            for i in range(count):
                try:
                    row = items.nth(i)
                    row_key = await self._extract_chat_key_from_row(row)
                    if row_key == chat_key:
                        await row.click(timeout=3000)
                        return True
                except Exception:
                    continue
        return False

    async def _read_header_phone(self, page: Page) -> Optional[str]:
        """Read the active chat header and check if it contains a phone number."""
        header_loc, _ = await find_first_matching_locator(
            page, SELECTORS_CHAT_HEADER_TITLE, timeout_ms=2000,
            logical_name="chat_header_title"
        )
        if not header_loc:
            return None

        try:
            text = (
                await header_loc.get_attribute("title")
                or await header_loc.text_content()
                or ""
            ).strip()
            norm = normalize_phone_number(text)
            if norm and is_valid_phone_number(norm):
                return norm
        except Exception:
            pass
        return None

    async def _extract_from_contact_panel(self, page: Page) -> Optional[str]:
        """Open the contact info panel, extract the phone number, and close it."""
        phone: Optional[str] = None

        # Click header to open panel
        header_click_loc, _ = await find_first_matching_locator(
            page, SELECTORS_CHAT_HEADER_CLICKABLE, timeout_ms=2000,
            logical_name="chat_header_area"
        )
        if header_click_loc:
            try:
                await header_click_loc.click(timeout=3000)
                await page.wait_for_timeout(800)
            except Exception as exc:
                logger.debug(f"Failed to open contact info: {exc}")

        # Read phone from panel
        info_panel_loc, _ = await find_first_matching_locator(
            page, SELECTORS_CONTACT_INFO_PANEL, timeout_ms=3000,
            logical_name="contact_info_panel"
        )
        if info_panel_loc:
            for sel in SELECTORS_CONTACT_INFO_PHONE:
                try:
                    candidates = info_panel_loc.locator(sel)
                    count = await candidates.count()
                    for i in range(count):
                        cand_text = await candidates.nth(i).text_content()
                        norm = normalize_phone_number(cand_text)
                        if norm and is_valid_phone_number(norm):
                            phone = norm
                            break
                    if phone:
                        break
                except Exception:
                    continue

        # Always close panel
        close_btn, _ = await find_first_matching_locator(
            page, SELECTORS_CONTACT_INFO_CLOSE, timeout_ms=2000,
            logical_name="contact_info_close"
        )
        if close_btn:
            try:
                await close_btn.click(timeout=2000)
            except Exception:
                pass

        return phone

    # ------------------------------------------------------------------
    # CSV and checkpoint helpers
    # ------------------------------------------------------------------

    def _record_number(self, phone: str, display_name: str, is_dry_run: bool) -> None:
        """Save or log a discovered phone number."""
        if is_dry_run:
            logger.info(f"[DRY_RUN] Historical number found: {phone} ('{display_name}')")
            self.counters["saved"] += 1
            return

        added = csv_store.add_number(phone_number=phone, profile_name=display_name)
        if added:
            self.counters["saved"] += 1
            logger.info(f"Historical number saved: {phone} ('{display_name}')")
        else:
            self.counters["duplicates"] += 1
            logger.info(f"Historical duplicate skipped: {phone}")

    def _checkpoint(self, is_dry_run: bool, chat_key: str) -> None:
        """Persist progress checkpoint.  Dry-run never writes checkpoints."""
        if is_dry_run:
            return
        state_store.add_processed_chat_key(chat_key)
        state_store.update_import_state({
            "processed_chat_count": self.counters["processed"],
            "saved_number_count": self.counters["saved"],
            "duplicate_number_count": self.counters["duplicates"],
            "unresolved_chat_count": self.counters["unresolved"],
        })

    def _update_runtime_counters(self) -> None:
        """Push current counters to the in-memory runtime status."""
        runtime_status.update_historical_counters(
            processed=self.counters["processed"],
            saved=self.counters["saved"],
            duplicates=self.counters["duplicates"],
            unresolved=self.counters["unresolved"],
        )
