import asyncio
from pathlib import Path
from typing import Optional
import portalocker
from playwright.async_api import BrowserContext, Page, async_playwright
from app.config import settings
from app.logging_config import logger
from app.runtime_status import runtime_status
from app.selectors import (
    SELECTORS_MAIN_APP,
    SELECTORS_QR_CANVAS,
    find_first_matching_locator,
    safe_capture_screenshot,
)


class BrowserManager:
    """Manages persistent Chromium browser contexts, single-instance locking, and QR code screenshots."""

    def __init__(self):
        self.playwright = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self._instance_lock_file = None
        self._instance_lock = None

    @property
    def qr_path(self) -> Path:
        return settings.SCREENSHOT_DIR / "qr-login.png"

    def acquire_single_instance_lock(self) -> None:
        """Acquires a cross-platform process lock to prevent concurrent profile corruption."""
        lock_file_path = settings.WA_PROFILE_DIR.parent / ".instance.lock"
        lock_file_path.parent.mkdir(parents=True, exist_ok=True)

        try:
            self._instance_lock_file = open(lock_file_path, "a")
            portalocker.lock(self._instance_lock_file, portalocker.LOCK_EX | portalocker.LOCK_NB)
            logger.info(f"Acquired single-instance profile lock at {lock_file_path}")
        except (portalocker.LockException, IOError):
            logger.error(
                f"ANOTHER INSTANCE IS ALREADY RUNNING USING PROFILE '{settings.WA_PROFILE_DIR}'. Exiting safely to prevent data corruption."
            )
            raise SystemExit(1)

    def release_single_instance_lock(self) -> None:
        """Releases the single-instance lock."""
        if self._instance_lock_file:
            try:
                portalocker.unlock(self._instance_lock_file)
                self._instance_lock_file.close()
            except Exception:
                pass
            self._instance_lock_file = None

    async def launch_browser(self) -> Page:
        """Launches Chromium with persistent user context."""
        self.acquire_single_instance_lock()
        settings.ensure_directories()

        runtime_status.set_browser_status("starting")
        logger.info(
            f"Launching Chromium (Headless={settings.HEADLESS}) with profile: {settings.WA_PROFILE_DIR}"
        )

        self.playwright = await async_playwright().start()

        viewport = {"width": 1280, "height": 800}
        user_agent = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        )

        self.context = await self.playwright.chromium.launch_persistent_context(
            user_data_dir=str(settings.WA_PROFILE_DIR),
            headless=settings.HEADLESS,
            viewport=viewport,
            user_agent=user_agent,
            args=[
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--disable-accelerated-2d-canvas",
                "--disable-gpu",
            ],
        )

        if self.context.pages:
            self.page = self.context.pages[0]
        else:
            self.page = await self.context.new_page()

        runtime_status.set_browser_status("connected")
        logger.info("Chromium persistent context launched successfully.")
        return self.page

    async def check_login_status_and_handle_qr(self) -> bool:
        """Navigates to WhatsApp Web, checks login status, and handles QR code screenshot generation.

        Returns True when logged in, False when QR login is required.
        """
        if not self.page:
            raise RuntimeError("Browser page is not initialized.")

        logger.info(f"Navigating to WhatsApp Web: {settings.WHATSAPP_WEB_URL}")
        runtime_status.set_login_status("checking")

        try:
            await self.page.goto(settings.WHATSAPP_WEB_URL, wait_until="domcontentloaded", timeout=60000)
        except Exception as exc:
            logger.warning(f"Error navigating to WhatsApp Web: {exc}")

        start_time = asyncio.get_event_loop().time()

        while True:
            # Check if main app is loaded (Logged In)
            app_loc, _ = await find_first_matching_locator(
                self.page, SELECTORS_MAIN_APP, timeout_ms=1000, logical_name="main_app"
            )
            if app_loc:
                runtime_status.set_login_status("logged_in")
                logger.info("WhatsApp Web login confirmed: Main chat pane detected.")
                self.clear_qr_screenshot()
                return True

            # Check if QR Canvas is present (Login Required)
            qr_loc, _ = await find_first_matching_locator(
                self.page, SELECTORS_QR_CANVAS, timeout_ms=1000, logical_name="qr_canvas"
            )
            if qr_loc or await self.page.locator("canvas").count() > 0:
                runtime_status.set_login_status("login_required")
                logger.info("WhatsApp Web login required: Capturing QR screenshot.")
                await self.capture_qr_screenshot()

                if not settings.HEADLESS:
                    logger.info("HEADLESS=false: Please scan the QR code in the opened browser window.")

            elapsed = asyncio.get_event_loop().time() - start_time
            if elapsed > settings.LOGIN_TIMEOUT_SECONDS:
                logger.warning("Timed out waiting for WhatsApp Web login status check.")
                break

            await asyncio.sleep(2)

        return False

    async def capture_qr_screenshot(self) -> None:
        """Captures a screenshot of the QR login page for the administrative API."""
        if not self.page:
            return
        await safe_capture_screenshot(self.page, self.qr_path, force=True)

    def clear_qr_screenshot(self) -> None:
        """Removes the QR screenshot after login succeeds."""
        try:
            if self.qr_path.exists():
                self.qr_path.unlink()
                logger.info("QR screenshot cleared after successful login.")
        except Exception as exc:
            logger.debug(f"Failed to remove QR screenshot: {exc}")

    async def close(self) -> None:
        """Safely shuts down Playwright and persistent browser context."""
        runtime_status.set_browser_status("disconnected")
        try:
            if self.context:
                await self.context.close()
            if self.playwright:
                await self.playwright.stop()
            logger.info("Browser context and Playwright stopped safely.")
        except Exception as exc:
            logger.error(f"Error while closing browser resources: {exc}")
        finally:
            self.release_single_instance_lock()


browser_manager = BrowserManager()
