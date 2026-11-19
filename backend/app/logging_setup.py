"""Logging to the console and to a rotating file in <data_dir>/logs/, so the firm can send us logs."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from app.config import Settings

FORMAT = "%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s"


def setup_logging(settings: Settings) -> None:
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in list(root.handlers):
        root.removeHandler(h)

    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter(FORMAT))
    root.addHandler(console)

    # 5 files x 5 MB: months of history at this firm's volume, bounded disk use.
    file = RotatingFileHandler(settings.log_file, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
    file.setFormatter(logging.Formatter(FORMAT))
    root.addHandler(file)

    # Request lines every few seconds from UI polling would drown the useful entries.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
