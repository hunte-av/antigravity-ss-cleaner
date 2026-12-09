# Project Snapshot: antigravity-ss-cleaner

## Tech Stack and Runtime
- **Language:** Python 3.10+ (standard library + optional `Pillow` for matching resized images with dHash)
- **Platform:** Linux (`gio trash`, `trash-put`, `~/.local/share/Trash`), macOS (`/usr/bin/trash`, `~/.Trash`), and Windows (Recycle Bin via `SHFileOperationW`)
- **Integration:** Global Antigravity `Stop` hook in `~/.gemini/config/hooks.json` (`%USERPROFILE%\.gemini\config\hooks.json` on Windows)

## Files and Module Responsibilities
- `src/hook_runner.py`: Global `Stop` hook CLI entry point. Reads JSON input from `stdin`, runs cleanup, logs safe text, and always prints `{"decision": "allow"}` to `stdout` with exit code `0`.
- `src/config.py`: Loads `config.default.json` and user settings (`~/.config/antigravity-ss-cleaner/config.json` on Linux/macOS, `%APPDATA%\antigravity-ss-cleaner\config.json` on Windows). Checks types and ranges, allows Windows drive and `%VAR%` paths on Windows, rejects relative or blank `watch_dirs`, and turns cleanup off (`enabled=False`) if the user config is broken.
- `src/transcript.py`: Streams Antigravity `transcript.jsonl` files, ignores oversized lines (`> 4 MiB`), and collects safe local image paths (POSIX and Windows `file:///C:/...` URIs) from `USER_INPUT` entries.
- `src/matcher.py`: Two-step image matcher (exact SHA-256 + image shape check and 256-bit dHash) that scans only real files inside `watch_dirs`, rejects symlinks and flat/solid-color dHash matches, and catches image parser errors.
- `src/trash.py`: Safe cross-platform file removal (Linux `gio trash` / `trash-put` / Freedesktop Trash, macOS `/usr/bin/trash` / `~/.Trash`, Windows Recycle Bin via `SHFileOperationW`, or explicit `permanent` mode). Rejects symlinks and uses a 5-second subprocess timeout with a safe `PATH`.
- `src/state.py`: Saves checked uploaded image paths (`~/.cache/antigravity-ss-cleaner/processed_media.json` on Linux/macOS, `%LOCALAPPDATA%\antigravity-ss-cleaner\processed_media.json` on Windows, max 2000 entries) with `fcntl.flock` / `msvcrt.locking` file locking and atomic writes (`0600` on POSIX), and manages `cleaner.log` safely.
- `install.sh` / `uninstall.sh` / `install.ps1` / `uninstall.ps1`: Safely add or remove the global hook in `hooks.json` on Linux, macOS, and Windows PowerShell, quote paths safely, and write JSON atomically.
- `config.default.json`: Default configuration template.
- `SECURITY_AUDIT.md`: Security audit report covering all checked areas, verified findings, fixes, false positives, and test results.
- `tests/test_config_transcript_state_hook.py`: Unit and regression tests for `config.py`, `transcript.py`, `state.py`, and `hook_runner.py`.
- `tests/test_matcher_and_hook.py`: Unit and regression tests for `matcher.py`, `trash.py`, and hook cleanup behavior.
- `tests/test_installer.py`: Unit and regression tests for `install.sh` and `uninstall.sh`.
- `tests/e2e/test_e2e_tiers.py`: End-to-end tests covering full workflows, error recovery, and user scenarios.
- `tests/e2e/test_e2e_tier5_adversarial.py`: White-box edge-case and stress tests for defensive branches across all modules.

## Key Design and Security Rules
- Never touch uploaded images inside Antigravity's own folders so chat history and follow-up questions about images still work.
- Never run shell commands from strings (`shell=False`, explicit argument lists, and `--` before file paths).
- Never block Antigravity when stopping: all errors are handled safely and `stdout` always prints `{"decision": "allow"}` with exit code `0`.
- Reject symlinks everywhere (watched folders, transcripts, Trash targets, logs, and state files).
- Reject flat/low-contrast images in dHash matching so solid-color screenshots never match each other by mistake.
- Fail closed (`enabled=False`) when user `config.json` cannot be read or parsed, and never mark an uploaded image as processed if removing a matched file failed.
