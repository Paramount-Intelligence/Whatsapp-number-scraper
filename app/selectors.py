"""WhatsApp Web DOM Selectors Registry and Fallback Utilities.

Selector Version: 2026-08-04.1
WhatsApp Web changes its internal HTML structure periodically. This module provides
resilient multi-tier selector fallback lists prioritizing ARIA attributes, semantic roles,
data attributes, and text patterns rather than obfuscated CSS class names.
"""

import asyncio
from pathlib import Path
from typing import List, Optional, Tuple, Union
from playwright.async_api import ElementHandle, Locator, Page
from app.config import settings
from app.logging_config import logger

SELECTOR_VERSION = "2026-08-04.1"

# ---------------------------------------------------------------------------
# SELECTOR DEFINITIONS & FALLBACK LISTS
# ---------------------------------------------------------------------------

# 1. QR Code Login Screen
SELECTORS_QR_CANVAS = [
    "canvas[aria-label*='Scan']",
    "div[data-ref] canvas",
    "canvas",
    "div._akau canvas",
]

# 2. Main App Load Indicator (Chat Pane loaded)
SELECTORS_MAIN_APP = [
    "#pane-side",
    "div[aria-label='Chat list']",
    "div[role='grid']",
    "div[data-testid='chat-list']",
    "header[aria-label='Chat list header']",
]

# 3. Chat List Container
SELECTORS_CHAT_LIST = [
    "div[aria-label='Chat list']",
    "div#pane-side",
    "div[role='grid']",
    "div[data-testid='chat-list']",
]

# 4. Chat Rows / List Items
SELECTORS_CHAT_ITEM = [
    "div[role='listitem']",
    "div[aria-selected]",
    "div[data-testid='cell-frame-container']",
    "div#pane-side div[tabindex='-1']",
]

# 5. Unread Message Badge Indicators
SELECTORS_UNREAD_BADGE = [
    "span[aria-label*='unread']",
    "span[aria-label*='Unread']",
    "span[data-testid='icon-unread-count']",
    "div span[aria-label*='unread message']",
    "span._aria-unread",
]

# 6. Group / Community / Channel / Status Exclusion Indicators
SELECTORS_GROUP_EXCLUSION = [
    "span[data-icon='aria-group']",
    "span[data-icon='community']",
    "span[data-icon='channel']",
    "span[data-icon='newsletter']",
    "span[data-icon='status-v3']",
    "[aria-label*='group']",
    "[aria-label*='Group']",
    "[aria-label*='Community']",
    "[aria-label*='Channel']",
    "[aria-label*='Newsletter']",
    "[aria-label*='Status']",
]

# 7. Outgoing Message Indicators (Tick marks showing latest message was sent by user)
SELECTORS_OUTGOING_INDICATOR = [
    "span[data-icon='msg-dblcheck']",
    "span[data-icon='msg-check']",
    "span[data-icon='status-v3-unread']",
    "span[data-icon='msg-time']",
    "[aria-label*='You:']",
    "[aria-label*='You :']",
]

# 8. Active Chat Header Title / Name
SELECTORS_CHAT_HEADER_TITLE = [
    "header span[title]",
    "header div[role='button'] span[title]",
    "header div[data-testid='conversation-header'] span[title]",
    "header span[dir='auto']",
]

# 9. Active Chat Header Area (Clickable to open Contact Info)
SELECTORS_CHAT_HEADER_CLICKABLE = [
    "header div[role='button']",
    "header div[data-testid='conversation-header']",
    "header span[title]",
    "header",
]

# 10. Contact Info Side Drawer / Panel
SELECTORS_CONTACT_INFO_PANEL = [
    "section",
    "div[data-testid='contact-info']",
    "div[aria-label='Contact info']",
    "div[aria-label='User details']",
    "div[role='region']",
]

# 11. Contact Info Phone Number Selectors inside Panel
SELECTORS_CONTACT_INFO_PHONE = [
    "span:has-text('+')",
    "div[data-testid='contact-info'] span:has-text('+')",
    "section span:has-text('+')",
    "div[role='region'] span:has-text('+')",
    "span[dir='ltr']:has-text('+')",
]

# 12. Contact Info Panel Close Button
SELECTORS_CONTACT_INFO_CLOSE = [
    "div[aria-label='Close']",
    "button[aria-label='Close']",
    "span[data-icon='x']",
    "div[data-testid='btn-close']",
    "span[data-icon='close']",
]


# ---------------------------------------------------------------------------
# SELECTOR HELPER FUNCTIONS
# ---------------------------------------------------------------------------


async def find_first_matching_locator(
    parent: Union[Page, Locator],
    selector_list: List[str],
    timeout_ms: int = 1500,
    logical_name: str = "element",
) -> Tuple[Optional[Locator], Optional[str]]:
    """Tries a list of selectors sequentially until one matches a visible element.

    Returns tuple (Locator, matching_selector_string) or (None, None) if none match.
    """
    attempted: List[str] = []
    for selector in selector_list:
        attempted.append(selector)
        try:
            loc = parent.locator(selector).first
            if await loc.count() > 0 and await loc.is_visible(timeout=timeout_ms):
                return loc, selector
        except Exception:
            continue

    logger.debug(
        f"Failed to find '{logical_name}' using fallbacks: {attempted}"
    )
    return None, None


import time

async def cleanup_old_screenshots() -> None:
    """Removes old debug screenshots exceeding retention hours or max count limits."""
    if not settings.SCREENSHOT_DIR.exists():
        return
    try:
        now = time.time()
        max_age_sec = settings.DEBUG_SCREENSHOT_RETENTION_HOURS * 3600
        png_files = sorted(
            [f for f in settings.SCREENSHOT_DIR.glob("*.png") if f.name != "qr-login.png"],
            key=lambda f: f.stat().st_mtime,
        )

        for f in png_files:
            if now - f.stat().st_mtime > max_age_sec:
                try:
                    f.unlink()
                except Exception:
                    pass

        # Apply maximum file count limit
        remaining = sorted(
            [f for f in settings.SCREENSHOT_DIR.glob("*.png") if f.name != "qr-login.png"],
            key=lambda f: f.stat().st_mtime,
        )
        if len(remaining) > settings.MAX_DEBUG_SCREENSHOTS:
            excess = len(remaining) - settings.MAX_DEBUG_SCREENSHOTS
            for f in remaining[:excess]:
                try:
                    f.unlink()
                except Exception:
                    pass
    except Exception:
        pass


async def safe_capture_screenshot(
    page: Optional[Page],
    file_path: Path,
    force: bool = False,
) -> Optional[Path]:
    """Single shared screenshot helper.

    No screenshot is created when settings.DEBUG_SCREENSHOTS is False unless force=True.
    """
    if not force and not settings.DEBUG_SCREENSHOTS:
        return None

    if not page:
        return None

    try:
        await cleanup_old_screenshots()
        file_path.parent.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(file_path), full_page=False)
        logger.debug(f"Screenshot saved to {file_path}")
        return file_path
    except Exception as exc:
        logger.error(f"Failed to capture screenshot at '{file_path}': {exc}")
        return None


async def capture_selector_debug_info(
    page: Page,
    logical_name: str,
    attempted_selectors: List[str],
) -> Optional[Path]:
    """Saves a debug screenshot when a critical selector fails, if enabled."""
    if not settings.DEBUG_SCREENSHOTS:
        return None

    filename = f"selector_fail_{logical_name}_{int(time.time())}.png"
    file_path = settings.SCREENSHOT_DIR / filename
    logger.warning(
        f"Selector failure diagnostic saved for '{logical_name}' to {file_path}. Tried: {attempted_selectors}"
    )
    return await safe_capture_screenshot(page, file_path, force=False)
