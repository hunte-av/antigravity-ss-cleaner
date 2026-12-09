#!/usr/bin/env python3
"""Antigravity Stop hook entry point for antigravity-ss-cleaner.

Reads Stop hook JSON payload from stdin, finds user-uploaded screenshots from
the active conversation transcript, moves matching original files in configured
watch_dirs to Trash, and always outputs {"decision": "allow"} on stdout so the
agent stop loop is never blocked.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Ensure repository root is importable when executed directly as a script.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.config import CleanerConfig, load_config  # noqa: E402
from src.matcher import find_matching_screenshots  # noqa: E402
from src.state import ProcessedState, get_logger  # noqa: E402
from src.transcript import extract_user_image_paths  # noqa: E402
from src.trash import remove_file  # noqa: E402


def run_cleanup(
    payload: dict,
    config: CleanerConfig | None = None,
    state: ProcessedState | None = None,
) -> list[str]:
    """Execute screenshot cleanup for a Stop hook payload. Returns removed paths."""
    logger = get_logger()
    cfg = config or load_config()
    if not cfg.enabled:
        return []

    raw_transcript = str(payload.get("transcriptPath", "")).strip()
    if not raw_transcript:
        return []

    transcript_path = Path(raw_transcript).expanduser()
    uploaded_images = extract_user_image_paths(transcript_path)
    if not uploaded_images:
        return []

    tracker = state or ProcessedState()
    unprocessed = [img for img in uploaded_images if not tracker.contains(str(img))]
    if not unprocessed:
        return []

    matches = find_matching_screenshots(unprocessed, cfg)
    removed: list[str] = []

    for match in matches:
        ok, method = remove_file(match.matched_path, delete_mode=cfg.delete_mode)
        if ok:
            removed.append(str(match.matched_path))
            logger.info(
                "Cleaned [%s] via %s (match=%s, dist=%d): %s",
                cfg.delete_mode,
                method,
                match.match_type,
                match.distance,
                match.matched_path,
            )
        else:
            logger.warning("Failed to remove %s (method=%s)", match.matched_path, method)

    for img in unprocessed:
        tracker.mark_processed(str(img))
    tracker.save()

    return removed


def main() -> int:
    """Read Stop hook payload from stdin, run cleanup, and emit allow JSON."""
    logger = get_logger()
    try:
        raw_input = sys.stdin.read().strip()
        payload = json.loads(raw_input) if raw_input else {}
        if isinstance(payload, dict):
            run_cleanup(payload)
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unhandled error in antigravity-ss-cleaner hook: %s", exc)

    sys.stdout.write(json.dumps({"decision": "allow"}) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
