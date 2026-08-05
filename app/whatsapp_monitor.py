"""Core monitoring loop for WhatsApp Web number collection.

State machine:
  STARTING → WAITING_FOR_LOGIN → CHECKING_IMPORT_STATUS
    → HISTORICAL_IMPORT (if enabled and not completed)
    → BUILDING_MONITORING_BASELINE → STARTUP_GRACE → MONITORING

Historical import and continuous monitoring never run simultaneously.
During HISTORICAL_IMPORT the top-chat scanner is completely inactive.
After import completes (or is skipped), a fresh ChatDetector is created
and the existing top-chat-only monitoring begins.
"""

import asyncio
from typing import Optional
from app.browser_manager import browser_manager
from app.chat_detector import ChatDetector
from app.config import settings
from app.contact_extractor import ContactExtractor
from app.csv_store import csv_store
from app.historical_importer import (
    IMPORT_COMPLETED,
    IMPORT_DRY_RUN,
    IMPORT_FAILED,
    IMPORT_INTERRUPTED,
    HistoricalImporter,
)
from app.logging_config import logger
from app.runtime_status import runtime_status
from app.state_store import state_store


class WhatsAppMonitor:
    """Background task managing the state machine and top-chat monitoring."""

    def __init__(self) -> None:
        self.chat_detector = ChatDetector()
        self._running: bool = False
        self._task: Optional[asyncio.Task] = None
        self._historical_importer: Optional[HistoricalImporter] = None

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._monitor_loop())
        logger.info("WhatsApp monitoring task started.")

    async def stop(self) -> None:
        self._running = False
        # Stop any running historical import
        if self._historical_importer is not None:
            self._historical_importer.stop()
        runtime_status.set_monitoring_status("idle")
        runtime_status.set_app_status("stopping")
        state_store.update_field("last_monitoring_status", "idle")
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await browser_manager.close()
        runtime_status.set_app_status("stopped")
        logger.info("WhatsApp monitoring task stopped.")

    # ------------------------------------------------------------------

    async def _monitor_loop(self) -> None:
        retry_delay = 5

        runtime_status.set_app_status("running")
        runtime_status.set_csv_count(csv_store.get_record_count())
        runtime_status.historical_import_enabled = settings.HISTORICAL_IMPORT_ENABLED

        while self._running:
            try:
                # ---- STARTING ----
                runtime_status.set_monitoring_status("STARTING")
                state_store.update_field("last_monitoring_status", "STARTING")

                page = await browser_manager.launch_browser()

                # ---- WAITING_FOR_LOGIN ----
                runtime_status.set_monitoring_status("WAITING_FOR_LOGIN")
                state_store.update_field("last_monitoring_status", "WAITING_FOR_LOGIN")

                logged_in = await browser_manager.check_login_status_and_handle_qr()
                while self._running and not logged_in:
                    logger.info("Waiting for WhatsApp Web QR code scan...")
                    await asyncio.sleep(5)
                    logged_in = await browser_manager.check_login_status_and_handle_qr()
                if not self._running:
                    break

                logger.info("WhatsApp authenticated")

                # ---- CHECKING_IMPORT_STATUS ----
                runtime_status.set_monitoring_status("CHECKING_IMPORT_STATUS")
                state_store.update_field("last_monitoring_status", "CHECKING_IMPORT_STATUS")
                logger.info("Checking historical import status")

                import_ran = await self._maybe_run_historical_import(page)

                if not self._running:
                    break

                # ---- BUILDING_MONITORING_BASELINE ----
                runtime_status.set_monitoring_status("BUILDING_MONITORING_BASELINE")
                state_store.update_field("last_monitoring_status", "BUILDING_MONITORING_BASELINE")

                # Always create a completely fresh ChatDetector after import
                # to discard any DOM state accumulated during import navigation
                self.chat_detector = ChatDetector()
                await self.chat_detector.capture_startup_fingerprint(page)
                if import_ran:
                    logger.info("Building fresh post-import monitoring baseline")
                else:
                    logger.info("Building startup monitoring baseline")

                # ---- STARTUP_GRACE ----
                runtime_status.set_monitoring_status("STARTUP_GRACE")
                state_store.update_field("last_monitoring_status", "STARTUP_GRACE")
                grace = settings.STARTUP_GRACE_SECONDS
                logger.info(f"Startup grace period: {grace}s — ignoring all DOM activity")
                await asyncio.sleep(grace)

                if not self._running:
                    break

                # Re-capture after grace so we have the truly stable fingerprint
                await self.chat_detector.capture_startup_fingerprint(page)

                # ---- MONITORING ----
                runtime_status.set_monitoring_status("MONITORING")
                state_store.update_field("last_monitoring_status", "MONITORING")
                logger.info("Monitoring new incoming messages (top-chat-only)")

                retry_delay = 5
                await self.chat_detector.inject_mutation_observer(page)

                while self._running and runtime_status.login_status == "logged_in":
                    try:
                        await self.chat_detector.inject_mutation_observer(page)

                        top_loc, meta = await self.chat_detector.check_top_chat_change(page)

                        if top_loc is not None and meta is not None:
                            await self._handle_candidate(page, top_loc, meta)

                        runtime_status.update_scan_time()
                        state_store.update_field(
                            "last_successful_scan_utc", runtime_status.last_scan_time
                        )
                        runtime_status.set_error(None)

                    except Exception as tick_err:
                        logger.error(f"Error in monitoring tick: {tick_err}")
                        runtime_status.set_error(str(tick_err))

                    await asyncio.sleep(settings.POLL_INTERVAL_SECONDS)

            except asyncio.CancelledError:
                break
            except Exception as crash_err:
                logger.error(f"Browser error: {crash_err}")
                runtime_status.set_browser_status("error")
                runtime_status.set_monitoring_status("error")
                state_store.update_field("last_monitoring_status", "error")
                runtime_status.set_error(str(crash_err))
                await browser_manager.close()
                if not self._running:
                    break
                logger.info(f"Retrying in {retry_delay}s...")
                await asyncio.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, settings.MAX_RETRY_DELAY_SECONDS)

    # ------------------------------------------------------------------
    # Historical import decision logic
    # ------------------------------------------------------------------

    async def _maybe_run_historical_import(self, page) -> bool:
        """Check whether historical import should run and execute it if so.

        Returns True if an import was actually executed (regardless of
        success/failure/dry-run), False if it was skipped.
        """
        if not settings.HISTORICAL_IMPORT_ENABLED:
            logger.info("Historical import disabled; skipping")
            runtime_status.set_historical_import_status("NOT_STARTED")
            return False

        # Check run-once completion
        if settings.HISTORICAL_IMPORT_RUN_ONCE and state_store.is_import_completed():
            logger.info("Historical import already completed; skipping (run-once)")
            runtime_status.set_historical_import_status("COMPLETED")
            # Load counters from persisted state for display
            hi = state_store.get_import_state()
            runtime_status.update_historical_counters(
                processed=hi.get("processed_chat_count", 0),
                saved=hi.get("saved_number_count", 0),
                duplicates=hi.get("duplicate_number_count", 0),
                unresolved=hi.get("unresolved_chat_count", 0),
            )
            return False

        # ---- HISTORICAL_IMPORT ----
        runtime_status.set_monitoring_status("HISTORICAL_IMPORT")
        state_store.update_field("last_monitoring_status", "HISTORICAL_IMPORT")
        logger.info("Historical import starting")

        self._historical_importer = HistoricalImporter()
        try:
            result = await self._historical_importer.run(page)
        finally:
            self._historical_importer = None

        if result == IMPORT_COMPLETED:
            logger.info("Historical import finished successfully")
            runtime_status.set_csv_count(csv_store.get_record_count())
        elif result == IMPORT_DRY_RUN:
            logger.info("Historical import dry run finished")
        elif result == IMPORT_FAILED:
            logger.error("Historical import failed; checkpoints preserved for resume")
            runtime_status.set_error("Historical import failed")
        elif result == IMPORT_INTERRUPTED:
            logger.warning("Historical import interrupted; checkpoints preserved")

        return True

    # ------------------------------------------------------------------
    # Top-chat candidate handler (monitoring phase only)
    # ------------------------------------------------------------------

    async def _handle_candidate(self, page, top_loc, meta) -> None:
        """Process a single changed top-row candidate."""
        chat_key = str(meta["chat_key"])
        fp = str(meta["fingerprint"])

        # Skip excluded chats (group, channel, community, status)
        if meta["is_excluded"]:
            logger.info(f"Group or unsupported chat ignored: '{chat_key}'")
            self.chat_detector.last_top_fingerprint = fp
            self.chat_detector.handled_fingerprints.add(fp)
            return

        # Skip outgoing (latest message sent by monitored account)
        if meta["is_outgoing"]:
            logger.info(f"Outgoing message ignored for top chat: '{chat_key}'")
            self.chat_detector.last_top_fingerprint = fp
            self.chat_detector.handled_fingerprints.add(fp)
            return

        # Confirmed new incoming candidate
        logger.info(f"New incoming direct message confirmed: '{chat_key}'")

        if settings.DRY_RUN:
            logger.info(f"[DRY_RUN] Would process top chat: '{chat_key}' — CSV write skipped")
            self.chat_detector.last_top_fingerprint = fp
            self.chat_detector.handled_fingerprints.add(fp)
            return

        # Extract sender number (opens only this one chat)
        try:
            phone, name = await ContactExtractor.extract_sender_info(page, top_loc)
            if phone:
                added = csv_store.add_number(phone_number=phone, profile_name=name)
                if added:
                    runtime_status.update_detected_time()
                    runtime_status.set_csv_count(csv_store.get_record_count())
                    logger.info(f"Unique phone number saved: {phone}")
                else:
                    logger.info(f"Existing phone number skipped: {phone}")
            else:
                logger.warning(f"New contact number unresolved: '{name}'")
        except Exception as exc:
            logger.error(f"Error extracting sender info: {exc}")

        # Always update fingerprint so we don't reprocess
        self.chat_detector.last_top_fingerprint = fp
        self.chat_detector.handled_fingerprints.add(fp)


whatsapp_monitor = WhatsAppMonitor()
