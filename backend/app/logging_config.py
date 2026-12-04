"""Structured logging with secret masking and file rotation."""

from __future__ import annotations

import atexit
import logging
import queue
import re
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler
from pathlib import Path
from typing import Iterable


_REGISTERED_SECRETS: set[str] = set()

_TOKEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sahi_sk_[A-Za-z0-9_\-]+"),
    re.compile(r"eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9_\-\.]+", re.IGNORECASE),
    re.compile(r'("(?:secret|totp_secret|access_token|password|bot_token)"\s*:\s*")[^"]+(")', re.IGNORECASE),
)


def register_masked_secrets(values: Iterable[str | None]) -> None:
    """Register literal secret strings so log filters always redact them."""
    for val in values:
        if val and len(val.strip()) >= 6:
            _REGISTERED_SECRETS.add(val.strip())


def mask_secrets(text: str) -> str:
    """Redact known secret patterns and registered literal secrets from text."""
    if not text:
        return text
    masked = text
    for pat in _TOKEN_PATTERNS:
        if pat.groups >= 2:
            masked = pat.sub(r"\1***REDACTED***\2", masked)
        elif pat.groups == 1:
            masked = pat.sub(r"\1***REDACTED***", masked)
        else:
            masked = pat.sub("***REDACTED***", masked)
    for secret in list(_REGISTERED_SECRETS):
        if secret in masked:
            masked = masked.replace(secret, "***REDACTED***")
    return masked


class SecretMaskFilter(logging.Filter):
    """Logging filter that scrubs credentials from log records before emission."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = mask_secrets(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    mask_secrets(a) if isinstance(a, str) else a for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: mask_secrets(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def setup_logging(log_dir: str, level: str = "INFO") -> None:
    """Configure root logger with rotating file output and secret masking."""
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    log_file = Path(log_dir) / "terminal.log"

    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    # Avoid duplicate handlers on reload
    if getattr(root, "_sahi_configured", False):
        return

    fmt = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    mask_filter = SecretMaskFilter()

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console.addFilter(mask_filter)

    file_handler = RotatingFileHandler(
        filename=str(log_file),
        maxBytes=10 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    file_handler.addFilter(mask_filter)

    log_q: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()
    q_handler = QueueHandler(log_q)
    listener = QueueListener(log_q, console, file_handler, respect_handler_level=True)
    listener.start()
    atexit.register(listener.stop)

    root.addHandler(q_handler)
    setattr(root, "_sahi_configured", True)
