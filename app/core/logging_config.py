# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI — centralized logging configuration.

Call setup_logging() once at startup, before the app starts handling
requests. Honors LOG_LEVEL / LOG_TO_FILE / LOG_FILE from settings and
unifies the module loggers that already use logging.getLogger(__name__).
"""

import logging
import logging.config
import os

from app.core.config import settings


def setup_logging() -> None:
    """Configure root + uvicorn loggers from settings. Safe to call once at startup."""
    handlers: dict = {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
            "stream": "ext://sys.stdout",
        }
    }
    root_handlers = ["console"]

    if settings.log_to_file:
        log_dir = os.path.dirname(settings.log_file)
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
        handlers["file"] = {
            "class": "logging.handlers.RotatingFileHandler",
            "formatter": "standard",
            "filename": settings.log_file,
            "maxBytes": 10 * 1024 * 1024,
            "backupCount": 5,
            "encoding": "utf-8",
        }
        root_handlers.append("file")

    logging.config.dictConfig({
        "version": 1,
        # Keep the getLogger(__name__) loggers already created at import time.
        "disable_existing_loggers": False,
        "formatters": {
            "standard": {
                "format": "%(asctime)s %(levelname)-8s %(name)s: %(message)s",
                "datefmt": "%Y-%m-%d %H:%M:%S",
            },
        },
        "handlers": handlers,
        "root": {
            "level": settings.log_level,
            "handlers": root_handlers,
        },
        "loggers": {
            "uvicorn": {"level": settings.log_level},
            "uvicorn.error": {"level": settings.log_level},
            "uvicorn.access": {"level": settings.log_level},
        },
    })
