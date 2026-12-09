#!/usr/bin/env python3
"""Antigravity Stop hook entry point for antigravity-ss-cleaner.

Reads the Stop hook JSON input from stdin, finds user-uploaded screenshots from
the active chat transcript, moves matching original files in watch_dirs to
Trash, and always prints {"decision": "allow"} on stdout so the stop loop is
never blocked.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Add the repo root to sys.path when this file is run directly.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.config import CleanerConfig, load_config  # noqa: E402
from src.matcher import find_matching_screenshots  # noqa: E402
from src.state import ProcessedState, get_logger, sanitize_log_text  # noqa: E402
from src.transcript import extract_user_image_paths  # noqa: E402
from src.trash import remove_file  # noqa: E402


def run_cleanup(
    payload: dict,
    config: CleanerConfig | None = None,
    state: ProcessedState | None = None,
) -> list[str]:
    """Run screenshot cleanup for a Stop hook input. Returns removed paths."""
    logger = get_logger()
    cfg = config or load_config()
    if not cfg.enabled:
        return []

    raw_transcript = payload.get("transcriptPath", "")
    if not isinstance(raw_transcript, str):
        return []
    raw_transcript = raw_transcript.strip()
    if not raw_transcript or "\x00" in raw_transcript:
        return []

    try:
        transcript_path = Path(raw_transcript).expanduser()
    except (OSError, RuntimeError):
        return []
    uploaded_images = extract_user_image_paths(transcript_path)
    if not uploaded_images:
        return []

    tracker = state or ProcessedState()
    unprocessed = [img for img in uploaded_images if not tracker.contains(str(img))]
    if not unprocessed:
        return []

    matches = find_matching_screenshots(unprocessed, cfg)
    removed: list[str] = []
    failed_uploads: set[Path] = set()

    for match in matches:
        ok, method = remove_file(match.matched_path, delete_mode=cfg.delete_mode)
        if ok:
            removed.append(str(match.matched_path))
            logger.info(
                "Cleaned [%s] via %s (match=%s, dist=%d): %s",
                sanitize_log_text(cfg.delete_mode),
                sanitize_log_text(method),
                sanitize_log_text(match.match_type),
                match.distance,
                sanitize_log_text(match.matched_path),
            )
        else:
            failed_uploads.add(match.uploaded_path)
            logger.warning(
                "Failed to remove %s (method=%s)",
                sanitize_log_text(match.matched_path),
                sanitize_log_text(method),
            )

    for img in unprocessed:
        if img not in failed_uploads:
            tracker.mark_processed(str(img))
    tracker.save()

    return removed


def main() -> int:
    """Read Stop hook input from stdin, run cleanup, and print allow JSON."""
    logger = None
    try:
        logger = get_logger()
        raw_input = sys.stdin.read().strip()
        payload = json.loads(raw_input) if raw_input else {}
        if isinstance(payload, dict):
            run_cleanup(payload)
    except Exception as exc:  # pragma: no cover - defensive guard
        if logger is not None:
            logger.exception(
                "Unexpected error in antigravity-ss-cleaner hook: %s",
                sanitize_log_text(exc),
            )
    finally:
        sys.stdout.write(json.dumps({"decision": "allow"}) + "\n")
        sys.stdout.flush()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
