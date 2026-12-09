"""Reads Antigravity transcript.jsonl files to find user-uploaded images."""

from __future__ import annotations

import json
import ntpath
import os
from pathlib import Path
from typing import List, Optional
from urllib.parse import unquote, urlparse


MAX_TRANSCRIPT_LINE_CHARS = 4 * 1024 * 1024


def _is_windows() -> bool:
    """Return True when running on Windows."""
    return os.name == "nt"


def _is_windows_drive_path(value: str) -> bool:
    """Return True for Windows drive-letter paths like C:\\... or D:/..."""
    return len(value) >= 3 and value[0].isalpha() and value[1] == ":" and value[2] in ("\\", "/")


def _is_unc_path(value: str) -> bool:
    """Return True for UNC or network share paths like \\\\server\\share or //server/share."""
    return value.startswith(("\\\\", "//"))


def _resolve_local_image_path(uri: str) -> Optional[Path]:
    """Validate a local image path or file:// URI and reject unsafe targets."""
    if not uri or "\x00" in uri:
        return None

    if _is_windows_drive_path(uri):
        raw_path = uri
    else:
        if _is_unc_path(uri):
            return None

        parsed = urlparse(uri)
        if parsed.scheme not in ("", "file"):
            return None

        if parsed.scheme == "file":
            if parsed.netloc.lower() not in ("", "localhost"):
                return None
            raw_path = unquote(parsed.path)
            if len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[1].isalpha() and raw_path[2] == ":":
                raw_path = raw_path[1:]
        else:
            if parsed.netloc:
                return None
            raw_path = uri

    if not raw_path or "\x00" in raw_path or _is_unc_path(raw_path):
        return None

    is_win_abs = _is_windows_drive_path(raw_path)
    media_path = Path(raw_path)
    if _is_windows():
        if not is_win_abs:
            return None
    elif not (media_path.is_absolute() or is_win_abs):
        return None

    try:
        if media_path.is_symlink() or not media_path.is_file():
            return None
    except OSError:
        return None

    return media_path


def extract_user_image_paths(transcript_path: Path) -> List[Path]:
    """Return unique local image file paths attached in USER_INPUT steps."""
    try:
        if transcript_path.is_symlink() or not transcript_path.is_file():
            return []
    except OSError:
        return []

    seen: set[str] = set()
    image_paths: list[Path] = []

    try:
        with transcript_path.open("r", encoding="utf-8", errors="replace") as handle:
            while True:
                line = handle.readline(MAX_TRANSCRIPT_LINE_CHARS + 1)
                if not line:
                    break
                if len(line) > MAX_TRANSCRIPT_LINE_CHARS:
                    while line and not line.endswith("\n"):
                        line = handle.readline(MAX_TRANSCRIPT_LINE_CHARS)
                    continue
                if '"media"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(entry, dict) or entry.get("type") != "USER_INPUT":
                    continue

                media_list = entry.get("media")
                if not isinstance(media_list, list):
                    continue

                for item in media_list:
                    if not isinstance(item, dict):
                        continue
                    raw_mime = item.get("mime_type")
                    raw_uri = item.get("uri")
                    if not isinstance(raw_mime, str) or not isinstance(raw_uri, str):
                        continue
                    mime_type = raw_mime.strip().lower()
                    uri = raw_uri.strip()
                    if not mime_type.startswith("image/") or not uri:
                        continue

                    media_path = _resolve_local_image_path(uri)
                    if media_path is None:
                        continue

                    key = str(media_path)
                    if key in seen:
                        continue
                    seen.add(key)
                    image_paths.append(media_path)
    except OSError:
        return image_paths

    return image_paths
