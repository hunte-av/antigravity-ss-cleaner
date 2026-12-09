"""Saved state and log helpers for antigravity-ss-cleaner."""

from __future__ import annotations

import json
import logging
import os
import stat
import tempfile
from pathlib import Path
from typing import Set

if os.name == "nt":
    import msvcrt

    fcntl = None  # type: ignore[assignment]
else:
    import fcntl

    msvcrt = None  # type: ignore[assignment]


def _is_windows() -> bool:
    """Return True when running on Windows."""
    return os.name == "nt"


def get_default_cache_dir() -> Path:
    """Return the platform-appropriate cache directory."""
    if _is_windows():
        from pathlib import PureWindowsPath
        import sys

        cls = Path if sys.platform == "win32" else PureWindowsPath
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return cls(local_app_data) / "antigravity-ss-cleaner"  # type: ignore[return-value]
        return cls.home() / "AppData" / "Local" / "antigravity-ss-cleaner"  # type: ignore[return-value]
    return Path.home() / ".cache" / "antigravity-ss-cleaner"


CACHE_DIR = get_default_cache_dir()
DEFAULT_STATE_PATH = CACHE_DIR / "processed_media.json"
DEFAULT_LOG_PATH = CACHE_DIR / "cleaner.log"
MAX_STORED_ENTRIES = 2000


def sanitize_log_text(value: object) -> str:
    """Escape control characters so untrusted text cannot forge log lines."""
    text = str(value)
    escaped: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch == "\n":
            escaped.append("\\n")
        elif ch == "\r":
            escaped.append("\\r")
        elif ch == "\t":
            escaped.append("\\t")
        elif code < 32 or 127 <= code <= 159 or ch in ("\u2028", "\u2029"):
            escaped.append(f"\\x{code:02x}")
        else:
            escaped.append(ch)
    return "".join(escaped)


def _ensure_private_dir(directory: Path) -> None:
    """Create a directory with owner-only permissions when possible."""
    existed = directory.exists()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if _is_windows():
        return
    if not existed:
        os.chmod(directory, 0o700)
        return
    try:
        mode = stat.S_IMODE(directory.stat().st_mode)
        if mode & 0o077:
            os.chmod(directory, mode & ~0o077)
    except OSError:
        pass


def _lock_file(fd: int) -> None:
    """Acquire an exclusive lock on an open file descriptor."""
    if _is_windows() and msvcrt is not None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
    elif fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX)


def _unlock_file(fd: int) -> None:
    """Release an exclusive lock on an open file descriptor."""
    if _is_windows() and msvcrt is not None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    elif fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)


def get_logger(log_path: Path | None = None) -> logging.Logger:
    """Create or return a file logger that never writes to stdout."""
    target = log_path or DEFAULT_LOG_PATH
    logger = logging.getLogger("antigravity_ss_cleaner")
    logger.propagate = False
    logger.setLevel(logging.INFO)

    resolved_target = os.path.abspath(target)
    for existing in logger.handlers:
        if isinstance(existing, logging.FileHandler) and existing.baseFilename == resolved_target:
            return logger

    for existing in list(logger.handlers):
        logger.removeHandler(existing)
        try:
            existing.close()
        except OSError:
            pass

    try:
        _ensure_private_dir(target.parent)
        if target.is_symlink():
            raise OSError("Refusing symlink log file")
        fd = os.open(
            target,
            os.O_CREAT | os.O_APPEND | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
        finally:
            os.close(fd)

        handler = logging.FileHandler(target, encoding="utf-8")
        formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())

    return logger


class ProcessedState:
    """Tracks uploaded image paths that were already checked."""

    def __init__(self, state_path: Path | None = None) -> None:
        self.path = state_path or DEFAULT_STATE_PATH
        self._items: list[str] = []
        self._lookup: Set[str] = set()
        self._load()

    def _load(self) -> None:
        try:
            if self.path.is_symlink() or not self.path.is_file():
                return
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            self._items = []
            self._lookup = set()
            return

        if isinstance(raw, list):
            self._items = [str(item) for item in raw if isinstance(item, str)][-MAX_STORED_ENTRIES:]
            self._lookup = set(self._items)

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
        """Save state atomically with file locking and owner-only permissions."""
        try:
            _ensure_private_dir(self.path.parent)
            if self.path.is_symlink():
                return
            lock_path = self.path.with_name(f"{self.path.name}.lock")
            if lock_path.is_symlink():
                return

            lock_fd = os.open(
                lock_path,
                os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            try:
                if hasattr(os, "fchmod"):
                    os.fchmod(lock_fd, 0o600)
                _lock_file(lock_fd)
                try:
                    payload = json.dumps(self._items, indent=2, ensure_ascii=False)
                    fd, tmp_name = tempfile.mkstemp(
                        prefix=f".{self.path.name}.",
                        suffix=".tmp",
                        dir=str(self.path.parent),
                    )
                    tmp_path = Path(tmp_name)
                    try:
                        with os.fdopen(fd, "w", encoding="utf-8") as handle:
                            if hasattr(os, "fchmod"):
                                os.fchmod(handle.fileno(), 0o600)
                            handle.write(payload)
                            handle.flush()
                            os.fsync(handle.fileno())
                        os.replace(tmp_path, self.path)
                    except BaseException:
                        try:
                            tmp_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                        raise
                finally:
                    _unlock_file(lock_fd)
            finally:
                os.close(lock_fd)
        except OSError:
            return
