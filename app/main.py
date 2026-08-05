from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import Depends, FastAPI, HTTPException, Response, status
from fastapi.responses import FileResponse, JSONResponse
from app.auth import verify_admin, verify_export
from app.browser_manager import browser_manager
from app.config import settings
from app.csv_store import csv_store
from app.logging_config import logger
from app.runtime_status import runtime_status
from app.selectors import safe_capture_screenshot
from app.state_store import state_store
from app.whatsapp_monitor import whatsapp_monitor


@asynccontextmanager
async def lifespan(app: FastAPI):
    """FastAPI lifespan event handler managing startup initialization and graceful shutdown."""
    logger.info("Application starting up...")
    settings.ensure_directories()
    csv_store.ensure_file_exists()
    state_store.load_state()

    # Launch background Playwright monitoring task
    await whatsapp_monitor.start()

    yield

    # Shutdown sequence
    logger.info("Application shutting down...")
    await whatsapp_monitor.stop()
    logger.info("Application shutdown complete.")


app = FastAPI(
    title="WhatsApp Number Collector",
    description="Automated production service for monitoring WhatsApp Web incoming messages and collecting unique phone numbers.",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/")
async def root():
    """Root endpoint returning basic service status."""
    return {"service": "whatsapp-number-collector", "status": "running"}


@app.get("/health")
async def health():
    """Health status endpoint reporting operational state and stats without exposing secrets."""
    return runtime_status.to_dict()


@app.get("/admin/qr")
async def get_qr_screenshot(authenticated: bool = Depends(verify_admin)):
    """Protected endpoint returning the current WhatsApp Web QR login screenshot."""
    if runtime_status.login_status == "logged_in":
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "status": "logged_in",
                "message": "WhatsApp Web is already authenticated. No QR scan is required.",
            },
        )

    qr_path = browser_manager.qr_path
    if not qr_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="QR screenshot is not available yet. Please wait for browser startup.",
        )

    return FileResponse(
        path=str(qr_path),
        media_type="image/png",
        filename="qr-login.png",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@app.get("/export.csv")
async def export_csv(authenticated: bool = Depends(verify_export)):
    """Protected endpoint allowing download of the collected CSV phone number list."""
    csv_store.ensure_file_exists()
    return FileResponse(
        path=str(settings.CSV_PATH),
        media_type="text/csv",
        filename="whatsapp_numbers.csv",
        headers={"Content-Disposition": "attachment; filename=whatsapp_numbers.csv"},
    )


@app.get("/admin/screenshot")
async def get_debug_screenshot(authenticated: bool = Depends(verify_admin)):
    """Protected debug endpoint returning a current live screenshot of WhatsApp Web."""
    if not settings.ENABLE_DEBUG_ENDPOINTS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Debug endpoints are disabled. Set ENABLE_DEBUG_ENDPOINTS=true to enable.",
        )

    if not browser_manager.page:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Browser page is not currently initialized.",
        )

    screenshot_path = settings.SCREENSHOT_DIR / "debug_live.png"
    result = await safe_capture_screenshot(browser_manager.page, screenshot_path, force=True)
    if not result:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to capture debug screenshot",
        )
    return FileResponse(
        path=str(screenshot_path),
        media_type="image/png",
        filename="debug_live.png",
    )
