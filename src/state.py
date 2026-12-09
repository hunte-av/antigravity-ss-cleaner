"""Persistent state and logging utilities for antigravity-ss-cleaner."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Set


CACHE_DIR = Path.home() / ".cache" / "antigravity-ss-cleaner"
DEFAULT_STATE_PATH = CACHE_DIR / "processed_media.json"
DEFAULT_LOG_PATH = CACHE_DIR / "cleaner.log"
MAX_STORED_ENTRIES = 2000


def get_logger(log_path: Path | None = None) -> logging.Logger:
    """Create or return a file-backed logger that never writes to stdout."""
    target = log_path or DEFAULT_LOG_PATH
    target.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("antigravity_ss_cleaner")
    if not logger.handlers:
        handler = logging.FileHandler(target, encoding="utf-8")
        formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


class ProcessedState:
    """Tracks already-processed uploaded media URIs to avoid redundant scans."""

    def __init__(self, state_path: Path | None = None) -> None:
        self.path = state_path or DEFAULT_STATE_PATH
        self._items: list[str] = []
        self._lookup: Set[str] = set()
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                self._items = [str(item) for item in raw][-MAX_STORED_ENTRIES:]
                self._lookup = set(self._items)
        except (OSError, json.JSONDecodeError):
            self._items = []
            self._lookup = set()

    def contains(self, uri: str) -> bool:
        return uri in self._lookup

    def mark_processed(self, uri: str) -> None:
        if uri not in self._lookup:
            self._items.append(uri)
            self._lookup.add(uri)
            if len(self._items) > MAX_STORED_ENTRIES:
                self._items = self._items[-MAX_STORED_ENTRIES:]
                self._lookup = set(self._items)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self._items, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
