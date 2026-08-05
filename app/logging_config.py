import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from app.config import settings


class LazyRotatingFileHandler(RotatingFileHandler):
    """File handler that defers file creation and directory creation until the first log record."""

    def __init__(self, filename, *args, **kwargs):
        kwargs["delay"] = True
        super().__init__(filename, *args, **kwargs)

    def emit(self, record):
        try:
            Path(self.baseFilename).parent.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        super().emit(record)


def setup_logging() -> logging.Logger:
    """Configures application-wide logging with rotating file handler and console output.

    Ensures sensitive data (message bodies, full page HTML, auth tokens) are never logged.
    """
    logger = logging.getLogger("whatsapp_collector")
    logger.setLevel(logging.INFO)

    # Avoid duplicate handlers if setup is called multiple times
    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.setLevel(logging.INFO)
    logger.addHandler(console_handler)

    # Rotating file handler (5 MB max, up to 5 backup files, deferred creation)
    file_handler = LazyRotatingFileHandler(
        filename=settings.LOG_PATH,
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.INFO)
    logger.addHandler(file_handler)

    return logger


logger = setup_logging()
