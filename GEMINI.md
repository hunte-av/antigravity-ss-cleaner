# Project Context Snapshot: antigravity-ss-cleaner

## Tech Stack & Runtime
- **Language:** Python 3 (stdlib + optional `Pillow` for resize-tolerant perceptual dHash matching)
- **Platform:** Linux (Freedesktop Trash via `gio trash`, fallback `trash-put`, fallback `~/.local/share/Trash`)
- **Integration:** Global Antigravity `Stop` lifecycle hook in `~/.gemini/config/hooks.json`

## Directory & Module Responsibilities
- `src/hook_runner.py`: Stop hook CLI entry point. Reads JSON payload from `stdin`, orchestrates cleanup, always prints `{"decision": "allow"}` to `stdout`.
- `src/config.py`: Loads and validates `CleanerConfig` from `~/.config/antigravity-ss-cleaner/config.json` merged over `config.default.json`.
- `src/transcript.py`: Extracts existing local image paths from `USER_INPUT` entries in Antigravity `transcript.jsonl`.
- `src/matcher.py`: 2-stage hybrid matcher (exact SHA-256 + header-only aspect-ratio filter + 256-bit dHash) restricted strictly to `watch_dirs` (no symlink traversal).
- `src/trash.py`: Safe removal via `gio trash -- <path>`, `trash-put -- <path>`, Freedesktop Trash fallback, or explicit `permanent` mode.
- `src/state.py`: Deduplication cache (`~/.cache/antigravity-ss-cleaner/processed_media.json`) and file logger (`cleaner.log`).
- `install.sh` / `uninstall.sh`: Idempotent global hook registration/removal in `~/.gemini/config/hooks.json`.
- `tests/test_matcher_and_hook.py`: Unit & integration tests covering exact match, downscaled match, unrelated file safety, deduplication, and hook stdout contract.

## Architectural Decisions & Security Invariants
- Never touches `~/.gemini/antigravity/` uploaded media so chat history and follow-up image recall remain intact.
- Never invokes shell string interpolation (`shell=False`, `--` separator before file paths).
- Never blocks Antigravity stop loop: all exceptions are logged to file and `stdout` always emits `{"decision": "allow"}`.
