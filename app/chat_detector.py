"""Top-chat-only change detector for WhatsApp Web.

WhatsApp Web virtualizes its chat list — old rows are destroyed and recreated
as the user scrolls or as the framework re-renders.  Scanning *all* visible
rows therefore misidentifies historical chats as "new".

This module uses a strict **top-chat strategy**: only the first (topmost)
direct-chat row is inspected each polling cycle.  A new incoming message
almost always promotes its chat to position 1.  If the top-row fingerprint
has not changed since the last poll, nothing happens.
"""

import re
import uuid
from typing import Dict, Optional, Tuple
from playwright.async_api import Locator, Page
from app.config import settings
from app.logging_config import logger
from app.selectors import (
    SELECTORS_CHAT_ITEM,
    SELECTORS_CHAT_LIST,
    SELECTORS_GROUP_EXCLUSION,
    SELECTORS_OUTGOING_INDICATOR,
    SELECTORS_UNREAD_BADGE,
    find_first_matching_locator,
)

JS_MUTATION_OBSERVER = """
() => {
    if (window.__wa_observer_injected) return;
    window.__wa_observer_injected = true;
    window.__wa_dom_mutated = false;

    const targetNode = document.querySelector('#pane-side') || document.querySelector("div[aria-label='Chat list']");
    if (!targetNode) return;

    const observer = new MutationObserver((mutations) => {
        window.__wa_dom_mutated = true;
    });

    observer.observe(targetNode, {
        childList: true,
        subtree: true,
        attributes: true,
        attributeFilter: ['aria-label', 'title', 'class']
    });
}
"""


class ChatDetector:
    """Monitors only the top chat row for incoming-message changes."""

    def __init__(self) -> None:
        # Unique per-process session — prevents stale state from triggering events
        self.session_id: str = uuid.uuid4().hex[:12]
        # The fingerprint recorded at startup (or after each processed event)
        self.last_top_fingerprint: Optional[str] = None
        # Set of fingerprints already handled in this session
        self.handled_fingerprints: set = set()

    # ------------------------------------------------------------------
    # MutationObserver helpers
    # ------------------------------------------------------------------

    async def inject_mutation_observer(self, page: Page) -> None:
        try:
            await page.evaluate(JS_MUTATION_OBSERVER)
        except Exception as exc:
            logger.debug(f"MutationObserver injection: {exc}")

    async def has_dom_mutated(self, page: Page) -> bool:
        try:
            mutated = await page.evaluate(
                "() => { const m = window.__wa_dom_mutated; window.__wa_dom_mutated = false; return !!m; }"
            )
            return bool(mutated)
        except Exception:
            return True

    # ------------------------------------------------------------------
    # Top-row metadata extraction
    # ------------------------------------------------------------------

    async def _get_top_chat_locator(self, page: Page) -> Optional[Locator]:
        """Return the first (topmost) chat-row locator, or None."""
        chat_list_loc, _ = await find_first_matching_locator(
            page, SELECTORS_CHAT_LIST, timeout_ms=3000, logical_name="chat_list_container"
        )
        if not chat_list_loc:
            return None

        for item_selector in SELECTORS_CHAT_ITEM:
            items = chat_list_loc.locator(item_selector)
            if await items.count() > 0:
                return items.first
        return None

    async def extract_row_fingerprint(self, row: Locator) -> Dict[str, object]:
        """Build a stable, non-content fingerprint for a single chat row.

        Fields:  chat_key, timestamp, unread_count, is_outgoing, is_excluded, fingerprint
        """
        chat_key = ""
        unread_count = 0
        timestamp = ""
        is_outgoing = False
        is_excluded = False

        try:
            title_el = row.locator("span[title], div[title], span[dir='auto']").first
            if await title_el.count() > 0:
                chat_key = (
                    await title_el.get_attribute("title")
                    or await title_el.text_content()
                    or ""
                ).strip()
        except Exception:
            pass

        if not chat_key:
            chat_key = "__unknown__"

        # Unread badge
        for sel in SELECTORS_UNREAD_BADGE:
            try:
                badge = row.locator(sel)
                if await badge.count() > 0 and await badge.is_visible():
                    txt = (await badge.text_content() or "").strip()
                    digits = re.sub(r"\D", "", txt)
                    unread_count = int(digits) if digits else 1
                    break
            except Exception:
                continue

        # Timestamp
        try:
            time_el = row.locator(
                "div._ak8i, span:has-text(':'), span:has-text('/'), "
                "div[class*='time'], span[class*='time']"
            ).first
            if await time_el.count() > 0:
                timestamp = (await time_el.text_content() or "").strip()
        except Exception:
            pass

        # Outgoing indicator
        for sel in SELECTORS_OUTGOING_INDICATOR:
            try:
                if await row.locator(sel).count() > 0:
                    is_outgoing = True
                    break
            except Exception:
                continue

        # Excluded (group / channel / community / status)
        for sel in SELECTORS_GROUP_EXCLUSION:
            try:
                if await row.locator(sel).count() > 0:
                    is_excluded = True
                    break
            except Exception:
                continue

        fingerprint = f"{chat_key}|ts={timestamp}|unread={unread_count}|out={is_outgoing}"

        return {
            "chat_key": chat_key,
            "timestamp": timestamp,
            "unread_count": unread_count,
            "is_outgoing": is_outgoing,
            "is_excluded": is_excluded,
            "fingerprint": fingerprint,
        }

    # ------------------------------------------------------------------
    # Startup — capture the current top-row fingerprint, nothing else
    # ------------------------------------------------------------------

    async def capture_startup_fingerprint(self, page: Page) -> None:
        """Record the top-row fingerprint so we can detect future changes."""
        top = await self._get_top_chat_locator(page)
        if top is not None:
            meta = await self.extract_row_fingerprint(top)
            self.last_top_fingerprint = str(meta["fingerprint"])
            self.handled_fingerprints.add(self.last_top_fingerprint)
            logger.info(
                f"Startup baseline captured (session {self.session_id}): "
                f"top_chat='{meta['chat_key']}'"
            )
        else:
            self.last_top_fingerprint = "__empty__"
            logger.info("Startup baseline captured: chat list empty or not found")

    # ------------------------------------------------------------------
    # Monitoring — inspect only the top row
    # ------------------------------------------------------------------

    async def check_top_chat_change(
        self, page: Page
    ) -> Tuple[Optional[Locator], Optional[Dict[str, object]]]:
        """Compare the current top-row fingerprint with the stored one.

        Returns (locator, metadata) if a *new* candidate is detected,
        otherwise (None, None).
        """
        top = await self._get_top_chat_locator(page)
        if top is None:
            return None, None

        meta = await self.extract_row_fingerprint(top)
        fp = str(meta["fingerprint"])

        # Unchanged — nothing to do
        if fp == self.last_top_fingerprint:
            return None, None

        # Already handled in this session (e.g. re-render of same event)
        if fp in self.handled_fingerprints:
            # Silently update the stored pointer so we don't keep comparing
            self.last_top_fingerprint = fp
            logger.debug(f"Duplicate event fingerprint ignored: '{fp}'")
            return None, None

        logger.info(f"Post-baseline chat change detected: top_chat='{meta['chat_key']}'")
        return top, meta
