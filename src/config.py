"""Settings loader and validator for antigravity-ss-cleaner."""

from __future__ import annotations

import json
import math
import ntpath
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List


def _is_windows() -> bool:
    """Return True when running on Windows."""
    return os.name == "nt"


def get_default_config_path() -> Path:
    """Return the platform-appropriate config file path."""
    if _is_windows():
        from pathlib import PureWindowsPath

        cls = Path if sys.platform == "win32" else PureWindowsPath
        app_data = os.environ.get("APPDATA")
        if app_data:
            return cls(app_data) / "antigravity-ss-cleaner" / "config.json"  # type: ignore[return-value]
        return cls.home() / "AppData" / "Roaming" / "antigravity-ss-cleaner" / "config.json"  # type: ignore[return-value]
    return Path.home() / ".config" / "antigravity-ss-cleaner" / "config.json"


DEFAULT_CONFIG_PATH = get_default_config_path()
REPO_DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config.default.json"
DEFAULT_EXTENSIONS: tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
_WIN_ENV_RE = re.compile(r"%([^%]+)%")


@dataclass(frozen=True)
class CleanerConfig:
    """Checked settings for the screenshot cleaner."""

    watch_dirs: List[Path] = field(default_factory=list)
    recursive: bool = False
    delete_mode: str = "trash"
    dhash_size: int = 16
    dhash_max_distance: int = 12
    aspect_ratio_tolerance: float = 0.03
    supported_extensions: tuple[str, ...] = DEFAULT_EXTENSIONS
    enabled: bool = True


def _parse_bool(value: object, default: bool) -> bool:
    """Parse a bool or common yes/no string without unsafe truthiness checks."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes"}:
            return True
        if normalized in {"false", "0", "no"}:
            return False
    return default


def _parse_bounded_int(value: object, default: int, min_val: int, max_val: int) -> int:
    """Parse an integer and clamp it to [min_val, max_val], or return default."""
    if isinstance(value, bool):
        return default
    if isinstance(value, float) and not math.isfinite(value):
        return default
    try:
        parsed = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return default
    return max(min_val, min(max_val, parsed))


def _parse_bounded_float(value: object, default: float, min_val: float, max_val: float) -> float:
    """Parse a finite float and clamp it to [min_val, max_val], or return default."""
    if isinstance(value, bool):
        return default
    try:
        parsed = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if not math.isfinite(parsed):
        return default
    return max(min_val, min(max_val, parsed))


def _parse_extensions(raw_exts: object) -> tuple[str, ...]:
    """Validate supported_extensions as a list of strings."""
    if not isinstance(raw_exts, list) or not all(isinstance(item, str) for item in raw_exts):
        return DEFAULT_EXTENSIONS
    cleaned: list[str] = []
    for item in raw_exts:
        ext = item.strip().lower()
        if not ext or "\x00" in ext:
            continue
        cleaned.append(ext if ext.startswith(".") else f".{ext}")
    return tuple(cleaned) if cleaned else DEFAULT_EXTENSIONS


def _expand_windows_vars(value: str) -> str:
    """Expand %VAR% placeholders on Windows without touching unknown variables."""
    return _WIN_ENV_RE.sub(lambda match: os.environ.get(match.group(1), match.group(0)), value)


def _is_windows_drive_path(value: str) -> bool:
    """Return True for Windows drive-letter paths like C:\\... or D:/..."""
    return len(value) >= 3 and value[0].isalpha() and value[1] == ":" and value[2] in ("\\", "/")


def _expand_dirs(raw_dirs: object) -> list[Path]:
    """Expand and resolve valid absolute or home-relative directory paths."""
    if not isinstance(raw_dirs, list):
        return []
    resolved: list[Path] = []
    for entry in raw_dirs:
        if not isinstance(entry, str):
            continue
        stripped = entry.strip()
        if not stripped or "\x00" in stripped or stripped.startswith(("\\\\", "//")):
            continue
        if _is_windows():
            expanded_str = os.path.expandvars(_expand_windows_vars(stripped))
            if expanded_str.startswith("~"):
                expanded_str = os.path.expanduser(expanded_str)
            if expanded_str.startswith(("\\\\", "//")) or not _is_windows_drive_path(expanded_str):
                continue
            try:
                if sys.platform == "win32":
                    resolved.append(Path(expanded_str).resolve())
                else:
                    from pathlib import PureWindowsPath

                    resolved.append(PureWindowsPath(ntpath.normpath(expanded_str)))  # type: ignore[arg-type]
            except (OSError, RuntimeError):
                continue
        else:
            if not stripped.startswith(("~", "/")):
                continue
            try:
                expanded = Path(stripped).expanduser()
                if not expanded.is_absolute():
                    continue
                resolved.append(expanded.resolve())
            except (OSError, RuntimeError):
                continue
    return resolved


def load_config(config_path: Path | None = None) -> CleanerConfig:
    """Load user settings and fill missing fields from default settings."""
    target = config_path or DEFAULT_CONFIG_PATH
    data: dict = {}

    try:
        if REPO_DEFAULT_CONFIG.is_file():
            default_data = json.loads(REPO_DEFAULT_CONFIG.read_text(encoding="utf-8"))
            if isinstance(default_data, dict):
                data.update(default_data)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        pass

    try:
        user_exists = target.is_file() or target.is_symlink()
    except OSError:
        return CleanerConfig(enabled=False)

    if user_exists:
        try:
            user_data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return CleanerConfig(enabled=False)
        if not isinstance(user_data, dict):
            return CleanerConfig(enabled=False)
        data.update(user_data)

    raw_mode = data.get("delete_mode", "trash")
    delete_mode = raw_mode.strip().lower() if isinstance(raw_mode, str) else "trash"
    if delete_mode not in {"trash", "permanent"}:
        delete_mode = "trash"

    enabled = _parse_bool(data["enabled"], False) if "enabled" in data else True

    return CleanerConfig(
        watch_dirs=_expand_dirs(data.get("watch_dirs", ["~/Pictures/Screenshots"])),
        recursive=_parse_bool(data.get("recursive", False), False),
        delete_mode=delete_mode,
        dhash_size=_parse_bounded_int(data.get("dhash_size", 16), 16, 8, 64),
        dhash_max_distance=_parse_bounded_int(data.get("dhash_max_distance", 12), 12, 0, 256),
        aspect_ratio_tolerance=_parse_bounded_float(
            data.get("aspect_ratio_tolerance", 0.03),
            0.03,
            0.0,
            1.0,
        ),
        supported_extensions=_parse_extensions(data.get("supported_extensions")),
        enabled=enabled,
    )
