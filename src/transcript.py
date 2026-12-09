"""Parses Antigravity transcript.jsonl files for user-uploaded image media."""

from __future__ import annotations

import json
from pathlib import Path
from typing import List


def extract_user_image_paths(transcript_path: Path) -> List[Path]:
    """Extract existing local image file paths attached in USER_INPUT steps."""
    if not transcript_path.is_file():
        return []

    seen: set[str] = set()
    image_paths: list[Path] = []

    with transcript_path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if '"media"' not in line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue

            if entry.get("type") != "USER_INPUT":
                continue

            media_list = entry.get("media")
            if not isinstance(media_list, list):
                continue

            for item in media_list:
                if not isinstance(item, dict):
                    continue
                mime_type = str(item.get("mime_type", "")).lower()
                uri = str(item.get("uri", "")).strip()
                if not mime_type.startswith("image/") or not uri:
                    continue

                if uri.startswith("file://"):
                    uri = uri[len("file://") :]

                if uri in seen:
                    continue
                seen.add(uri)

                media_path = Path(uri)
                if media_path.is_file():
                    image_paths.append(media_path)

    return image_paths
