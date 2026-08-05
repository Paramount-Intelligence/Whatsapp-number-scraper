import asyncio
from typing import Dict, Optional, Tuple
from playwright.async_api import Locator, Page
from app.config import settings
from app.logging_config import logger
from app.phone_utils import is_valid_phone_number, normalize_phone_number
from app.selectors import (
    SELECTORS_CHAT_HEADER_CLICKABLE,
    SELECTORS_CHAT_HEADER_TITLE,
    SELECTORS_CONTACT_INFO_CLOSE,
    SELECTORS_CONTACT_INFO_PANEL,
    SELECTORS_CONTACT_INFO_PHONE,
    SELECTORS_GROUP_EXCLUSION,
    SELECTORS_OUTGOING_INDICATOR,
    capture_selector_debug_info,
    find_first_matching_locator,
)
from app.state_store import state_store


class ContactExtractor:
    """Extracts sender phone numbers from confirmed new incoming direct message chats only."""

    unresolved_retries: Dict[str, int] = {}
    MAX_UNRESOLVED_RETRIES = 2

    @staticmethod
    async def is_excluded_chat(chat_locator: Locator) -> bool:
        """Check if chat is a group, community, channel, status update, or system notification."""
        try:
            for selector in SELECTORS_GROUP_EXCLUSION:
                badge = chat_locator.locator(selector)
                if await badge.count() > 0:
                    return True
        except Exception:
            pass
        return False

    @staticmethod
    async def is_outgoing_chat(chat_locator: Locator) -> bool:
        """Check if the latest message in this chat was sent by the connected account (outgoing)."""
        try:
            for selector in SELECTORS_OUTGOING_INDICATOR:
                check_icon = chat_locator.locator(selector)
                if await check_icon.count() > 0:
                    return True
        except Exception:
            pass
        return False

    @classmethod
    async def extract_sender_info(
        cls, page: Page, chat_locator: Locator
    ) -> Tuple[Optional[str], Optional[str]]:
        """Extracts phone number and contact display name ONLY for a confirmed new incoming chat."""
        # 1. Exclude unsupported chats or outgoing messages
        if await cls.is_excluded_chat(chat_locator):
            logger.info("Group or unsupported chat ignored")
            return None, None

        if await cls.is_outgoing_chat(chat_locator):
            logger.info("Outgoing message ignored")
            return None, None

        display_name: Optional[str] = None
        phone_number: Optional[str] = None

        # Read chat row title
        try:
            title_el = chat_locator.locator("span[title], div[title], span[dir='auto']").first
            if await title_el.count() > 0:
                display_name = (
                    await title_el.get_attribute("title")
                    or await title_el.text_content()
                    or ""
                ).strip()
        except Exception:
            pass

        # Case A: Unsaved contact (The title itself is the phone number, e.g. "+92 300 1234567")
        if display_name:
            norm = normalize_phone_number(display_name)
            if norm and is_valid_phone_number(norm):
                logger.info(f"Resolved unsaved contact directly from row title: {norm}")
                return norm, display_name

        # Check bounded retry limit for unresolved contacts
        if display_name:
            retries = cls.unresolved_retries.get(display_name, 0)
            if retries >= cls.MAX_UNRESOLVED_RETRIES:
                logger.debug(f"Skipping contact info panel re-open for max retried contact: '{display_name}'")
                return None, display_name

        # Case B: Saved contact (Title is a contact name, e.g. "Ali Khan"). Click chat to open.
        logger.info(f"New incoming direct message confirmed for contact: '{display_name}'")
        try:
            await chat_locator.click(timeout=3000)
            await page.wait_for_timeout(500)
        except Exception as exc:
            logger.warning(f"Failed to click chat row: {exc}")

        # Check Active Chat Header title
        header_title_loc, _ = await find_first_matching_locator(
            page, SELECTORS_CHAT_HEADER_TITLE, timeout_ms=2000, logical_name="chat_header_title"
        )
        if header_title_loc:
            try:
                ht_text = (
                    await header_title_loc.get_attribute("title")
                    or await header_title_loc.text_content()
                    or ""
                ).strip()
                if ht_text:
                    display_name = display_name or ht_text
                    norm_header = normalize_phone_number(ht_text)
                    if norm_header and is_valid_phone_number(norm_header):
                        logger.info(f"Resolved unsaved contact from header title: {norm_header}")
                        return norm_header, display_name
            except Exception:
                pass

        # Open Contact Info panel ONLY for this confirmed new incoming saved-contact chat
        header_click_loc, _ = await find_first_matching_locator(
            page, SELECTORS_CHAT_HEADER_CLICKABLE, timeout_ms=2000, logical_name="chat_header_area"
        )

        if header_click_loc:
            try:
                await header_click_loc.click(timeout=3000)
                await page.wait_for_timeout(800)
            except Exception as exc:
                logger.warning(f"Failed to click chat header area: {exc}")

        info_panel_loc, _ = await find_first_matching_locator(
            page, SELECTORS_CONTACT_INFO_PANEL, timeout_ms=3000, logical_name="contact_info_panel"
        )

        if info_panel_loc:
            for sel in SELECTORS_CONTACT_INFO_PHONE:
                try:
                    candidates = info_panel_loc.locator(sel)
                    count = await candidates.count()
                    for i in range(count):
                        cand_text = await candidates.nth(i).text_content()
                        norm_cand = normalize_phone_number(cand_text)
                        if norm_cand and is_valid_phone_number(norm_cand):
                            phone_number = norm_cand
                            break
                    if phone_number:
                        break
                except Exception:
                    continue

        # Always close Contact Info panel
        close_btn, _ = await find_first_matching_locator(
            page, SELECTORS_CONTACT_INFO_CLOSE, timeout_ms=2000, logical_name="contact_info_close"
        )
        if close_btn:
            try:
                await close_btn.click(timeout=2000)
            except Exception:
                pass

        if phone_number:
            logger.info(f"Resolved saved contact phone number: {phone_number} (Name: '{display_name}')")
            return phone_number, display_name

        # Unresolved contact processing
        if display_name:
            cls.unresolved_retries[display_name] = cls.unresolved_retries.get(display_name, 0) + 1

        logger.warning(f"New contact number unresolved for display name: '{display_name}'")
        state_store.update_field(
            "last_unresolved_contact_info",
            {
                "display_name": display_name,
                "timestamp": str(asyncio.get_event_loop().time()),
            },
        )

        # Failure screenshot only if DEBUG_SCREENSHOTS=True
        if settings.DEBUG_SCREENSHOTS:
            await capture_selector_debug_info(
                page,
                logical_name="unresolved_contact",
                attempted_selectors=SELECTORS_CONTACT_INFO_PHONE,
            )

        return None, display_name
