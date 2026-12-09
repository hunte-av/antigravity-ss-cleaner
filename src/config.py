"""Configuration loading and validation for antigravity-ss-cleaner."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import List


DEFAULT_CONFIG_PATH = Path.home() / ".config" / "antigravity-ss-cleaner" / "config.json"
REPO_DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config.default.json"


@dataclass(frozen=True)
class CleanerConfig:
    """Validated runtime configuration for the screenshot cleaner."""

    watch_dirs: List[Path] = field(default_factory=list)
    recursive: bool = False
    delete_mode: str = "trash"
    dhash_size: int = 16
    dhash_max_distance: int = 12
    aspect_ratio_tolerance: float = 0.03
    supported_extensions: tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
    enabled: bool = True


def _expand_dirs(raw_dirs: list[str]) -> list[Path]:
    resolved: list[Path] = []
    for entry in raw_dirs:
        expanded = Path(entry).expanduser().resolve()
        resolved.append(expanded)
    return resolved


def load_config(config_path: Path | None = None) -> CleanerConfig:
    """Load user config, falling back to repository defaults."""
    target = config_path or DEFAULT_CONFIG_PATH
    data: dict = {}

    if REPO_DEFAULT_CONFIG.is_file():
        data.update(json.loads(REPO_DEFAULT_CONFIG.read_text(encoding="utf-8")))

    if target.is_file():
        user_data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(user_data, dict):
            data.update(user_data)

    delete_mode = str(data.get("delete_mode", "trash")).lower()
    if delete_mode not in {"trash", "permanent"}:
        delete_mode = "trash"

    extensions = tuple(
        ext.lower() if ext.startswith(".") else f".{ext.lower()}"
        for ext in data.get("supported_extensions", [".png", ".jpg", ".jpeg", ".webp", ".bmp"])
    )

    return CleanerConfig(
        watch_dirs=_expand_dirs(data.get("watch_dirs", ["~/Pictures/Screenshots"])),
        recursive=bool(data.get("recursive", False)),
        delete_mode=delete_mode,
        dhash_size=max(8, int(data.get("dhash_size", 16))),
        dhash_max_distance=max(0, int(data.get("dhash_max_distance", 12))),
        aspect_ratio_tolerance=max(0.0, float(data.get("aspect_ratio_tolerance", 0.03))),
        supported_extensions=extensions,
        enabled=bool(data.get("enabled", True)),
    )
