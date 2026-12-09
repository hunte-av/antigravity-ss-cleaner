# Security Audit Report: antigravity-ss-cleaner

## 1. Audit Scope and Tools

This security audit covers the entire `antigravity-ss-cleaner` repository (`src/`, `tests/`, `install.sh`, `uninstall.sh`, `install.ps1`, `uninstall.ps1`, `config.default.json`, `README.md`, `GEMINI.md`, and `.gitignore`) across Linux, macOS, and Windows.
- Cross-platform hardening: `fcntl` and `os.fchmod` are guarded on Windows (`msvcrt.locking` fallback), `SHFileOperationW` uses `shell=False` in-process Win32 API calls, macOS `~/.Trash` uses `lexists` collision guards and rejects symlinks, and Windows drive-letter / `file:///C:/...` paths are validated while still rejecting relative paths.

The audit used four security skills and one static scanner:
1. **`vibesec`**: Web, input, file, path, and subprocess safety review.
2. **`insecure-defaults`**: Check for weak cryptography, hardcoded secrets, permissive file permissions, and fail-open settings.
3. **`differential-review`**: Review of code changes, impact area, and missing test coverage.
4. **`bug-hunter`**: Evidence-based logic and security bug hunting (Hunter / Skeptic / Referee process) plus runtime proof-of-concept checks.
5. **`~/.local/bin/skillspector` (v2.13.9)**: Static security scan run with `--no-llm` because no external LLM API key is configured in the local environment.
   - **Full workspace scan vs. clean tracked-file scan:** Scanning the live working folder directly includes Python bytecode (`__pycache__/*.pyc`, which triggers `SC8`/`SC9` binary flags) and local agent workspace metadata (`.agents/teamwork/*.md`). Therefore, clean tracked-file scans were run on a temporary copy containing only repository-tracked deliverables without `__pycache__/`, `.agents/`, `graphify-out/`, `PROJECT.md`, or temporary test status files.

---

## 2. Baseline vs. Post-Fix `skillspector` Results

| Scan Target | Mode | Coverage | Risk Score / Severity | Findings Summary |
|---|---|---|---|---|
| Baseline tracked files (`git archive HEAD`, 15 files, commit `3eb7e3a`) | `--no-llm` | 100.0% (15/15) | `55/100` (`HIGH`) | 9 findings: `6x HIGH AS1` (`~/.gemini/config` in `GEMINI.md`, `README.md`, `install.sh`, `uninstall.sh`) and `3x MEDIUM AST4` (`subprocess.run` in `src/trash.py` and `tests/test_matcher_and_hook.py`). |
| Baseline live workspace (`.`) | `--no-llm` | 96.9% (31 full, 1 partial: `graphify-out/graph.html`) | `100/100` (`CRITICAL`) | 55 findings: same 9 tracked findings + `24x HIGH SC8/SC9` (`__pycache__/*.pyc`) + `22x HIGH/MEDIUM` (`.agents/teamwork/*.md`). |
| Post-fix runtime + installer files (`src/*.py`, `install.sh`, `uninstall.sh`, `config.default.json`, 10 files, no `__pycache__/`) | `--no-llm` | 100.0% (10/10) | `62/100` (`HIGH`) | 4 findings (`2x HIGH AS1` in `install.sh:5` and `uninstall.sh:4`; `1x MEDIUM TM3` in `src/trash.py:18`; `1x MEDIUM AST4` in `src/trash.py:101-107`). Zero findings in `config.py`, `hook_runner.py`, `matcher.py`, `state.py`, and `transcript.py`. |
| Post-fix clean tracked-file copy (all 22 to-be-tracked files, no `__pycache__/`) | `--no-llm` | 95.5% (21 full, 1 partial: `SECURITY_AUDIT.md`) | `88/100` (`CRITICAL`) | 43 static findings: `12x HIGH AS1` (docs, `install.sh`, `uninstall.sh`), `1x HIGH E2` + `5x LOW E2` (test `env` setup), `8x MEDIUM TM3` (`src/trash.py:18`, docs, tests), `17x MEDIUM AST4` (`src/trash.py:101-107` and test `subprocess.run` calls). |

### Explanation of Expected Remaining `skillspector` Static Findings
In the post-fix clean tracked-file scan, `skillspector` flags expected static patterns that belong to this tool's normal design:
- **`AS1` (Agent Config Directory Access):** `install.sh:5`, `uninstall.sh:4`, `README.md`, `GEMINI.md`, `SECURITY_AUDIT.md`, and test files mention `~/.gemini/config` because the tool's job is to register and remove a global Antigravity `Stop` hook in `~/.gemini/config/hooks.json`. It never reads secrets or uploads data.
- **`TM3` (Unsafe Defaults pattern match near `_safe_which`):** `src/trash.py:18` reads `os.environ.get("PATH", "")` inside `_safe_which()`, which explicitly filters out relative and world-writable directories and falls back to `"/usr/bin:/bin"`.
- **`AST4` (`subprocess` module call):** `src/trash.py:101-107` (and test subprocess calls) uses `subprocess.run()` with `shell=False`, an explicit argument list, `--` before the file path, and a 5-second timeout.

---

## 3. Verified Findings and Fixes

### FINDING-01 [CRITICAL] - Solid-Color / Flat Image dHash False Match (Silent Data Loss)
- **Files:** `src/matcher.py:19-21, 71-75, 90-124`
- **Risk:** `compute_dhash()` produced `0` (all zero bits) for any solid-color or near-uniform image (black, white, gray, smooth gradients). Two completely different screenshots with the same aspect ratio (for example, a black screenshot and a white upload) matched with `distance = 0` and deleted the unrelated file.
- **Fix:** Added `MIN_DHASH_CONTRAST = 8`, `MIN_DHASH_ACTIVE_BITS = 12`, and `_min_active_bits()`. `compute_dhash()` now returns `None` for flat, low-contrast, or low-entropy images so uniform images only match by exact SHA-256.
- **Regression Tests:** `test_flat_images_do_not_false_match_via_dhash` (`tests/test_matcher_and_hook.py`), `test_custom_hash_sizes_and_image_none_fallback`, `test_flat_candidate_same_ratio_and_oserror_directory_branches` (`tests/e2e/test_e2e_tier5_adversarial.py`).

### FINDING-02 [HIGH] - Unhandled Image Parser Exceptions and Huge File DoS
- **Files:** `src/matcher.py:19, 23-32, 63-68, 90-135, 148-149, 262-263`
- **Risk:** `compute_dhash()` and `read_image_dimensions()` only caught `OSError`. In Pillow, `DecompressionBombError` inherits from `Exception`, not `OSError`. A single malformed image or decompression bomb crashed the whole cleanup run. There was also no file size cap before hashing or decoding.
- **Fix:** Added `MAX_IMAGE_FILE_BYTES = 100 * 1024 * 1024`, `_is_within_size_limit()`, and `_IMAGE_PARSE_ERRORS` covering `(OSError, ValueError, EOFError, SyntaxError, RuntimeError, zlib.error, Image.DecompressionBombError)`. Enforced the size cap before `compute_sha256()` and `Image.open()`.
- **Regression Tests:** `test_corrupt_decompression_bomb_and_oversized_images_do_not_crash`, `test_oserror_on_one_candidate_does_not_abort_matching` (`tests/test_matcher_and_hook.py`).

### FINDING-03 [HIGH] - Logger `OSError` Blocks Antigravity Stop Hook
- **Files:** `src/state.py:55-95`, `src/hook_runner.py:91-110`
- **Risk:** `main()` called `get_logger()` before entering `try:`. If `~/.cache/antigravity-ss-cleaner` was not writable, `hook_runner.py` crashed with `PermissionError`, skipped printing `{"decision": "allow"}`, and exited with code `1`. Also `logger.propagate` defaulted to `True`.
- **Fix:** Set `logger.propagate = False`, wrapped log setup in `try/except OSError` with a `NullHandler()` fallback, moved `get_logger()` inside `try:`, and placed `{"decision": "allow"}` output in `finally:`.
- **Regression Tests:** `test_unwritable_cache_dir_still_outputs_allow_and_exits_zero`, `test_hook_subprocess_malformed_stdin_returns_allow_json` (`tests/test_config_transcript_state_hook.py`), `test_hook_runner_main_logs_unexpected_exception_and_allows` (`tests/e2e/test_e2e_tier5_adversarial.py`).

### FINDING-04 [HIGH] - Blank or Relative `watch_dirs` Resolved to Current Working Directory
- **Files:** `src/config.py:83-103`
- **Risk:** `Path("").resolve()` returns `Path.cwd()`. An entry like `""` in `watch_dirs` caused the cleaner to scan the active project folder. Passing a string instead of a list iterated over single characters and watched `/`.
- **Fix:** Updated `_expand_dirs()` to require a `list` of strings, skip empty strings and null bytes, and reject any path that does not start with `~` or `/`.
- **Regression Tests:** `test_rejects_blank_relative_and_non_list_watch_dirs` (`tests/test_config_transcript_state_hook.py`), `test_blank_and_relative_watch_dirs_do_not_scan_cwd` (`tests/e2e/test_e2e_tiers.py`).

### FINDING-05 [MEDIUM] - String `"false"` Config Coerced to `True` (Fail-Open Config)
- **Files:** `src/config.py:31-80, 106-154`
- **Risk:** Using Python `bool("false")` evaluated to `True`, keeping cleanup active when a user wrote `"enabled": "false"`. Numeric options lacked bounds, and invalid JSON crashed `load_config()`.
- **Fix:** Added `_parse_bool()`, `_parse_bounded_int()`, `_parse_bounded_float()`, and `_parse_extensions()`. Corrupt or non-object user `config.json` now fails closed with `CleanerConfig(enabled=False)`.
- **Regression Tests:** `test_strict_boolean_coercion_and_numeric_bounds`, `test_malformed_or_non_dict_config_fails_closed` (`tests/test_config_transcript_state_hook.py`), `test_parse_bool_and_numeric_bounds_reject_invalid_types` (`tests/e2e/test_e2e_tier5_adversarial.py`).

### FINDING-06 [MEDIUM] - Trash Fallback Broken-Symlink Overwrite, Race Condition, and Orphan `.trashinfo`
- **Files:** `src/trash.py:34-95, 113-131`
- **Risk:** `is_file()` followed symlinks, `.exists()` missed broken symlinks in `~/.local/share/Trash/files`, `.trashinfo` was written non-atomically before `shutil.move()`, and `path.unlink()` had no `OSError` guard.
- **Fix:** Rejected `path.is_symlink()` at `remove_file()` entry, used `os.path.lexists()`, created Trash dirs with `0o700`, reserved `.trashinfo` atomically with `os.open(..., os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)`, cleaned up `.trashinfo` if `shutil.move()` raised `OSError`, and wrapped `path.unlink()` in `try/except OSError`.
- **Regression Tests:** `test_remove_file_rejects_symlinks_and_handles_trash_edge_cases` (`tests/test_matcher_and_hook.py`), `test_permanent_missing_directory_and_trash_put_fallback`, `test_freedesktop_trash_file_exists_race_and_exhaustion` (`tests/e2e/test_e2e_tier5_adversarial.py`).

### FINDING-07 [MEDIUM] - Missing Subprocess Timeout and Unfiltered `PATH` Lookup
- **Files:** `src/trash.py:14, 17-31, 98-110`
- **Risk:** A hanging `gio trash` call could exceed the 15-second hook timeout, and `shutil.which()` searched relative or world-writable `PATH` folders.
- **Fix:** Added `_safe_which()` to skip non-absolute and world-writable `PATH` directories, set `SUBPROCESS_TIMEOUT_SECONDS = 5`, and caught `(subprocess.TimeoutExpired, OSError)`.
- **Regression Tests:** `test_subprocess_timeout_and_safe_path_filtering` (`tests/test_matcher_and_hook.py`).

### FINDING-08 [MEDIUM] - Shell Quoting Breakout in `install.sh` and Non-Atomic `hooks.json` Writes
- **Files:** `install.sh:15, 19, 36-78`, `uninstall.sh:19-53`
- **Risk:** Single-quote string building broke if the repo path contained `'`, and direct `write_text()` risked corrupting `~/.gemini/config/hooks.json` if interrupted or if `hooks.json` was not a JSON object.
- **Fix:** Used `shlex.quote(runner_path)` in `install.sh`, checked `isinstance(parsed, dict)` in both scripts, wrote via `tempfile.mkstemp()` + `os.replace()` with `0o600` permissions, and set `0o700` on config folders.
- **Regression Tests:** `test_install_quotes_single_quotes_sets_permissions_and_preserves_hooks`, `test_install_and_uninstall_reject_malformed_or_non_dict_hooks_json`, `test_uninstall_removes_only_cleaner_hook_and_handles_missing_file` (`tests/test_installer.py`).

### FINDING-09 [MEDIUM] - Percent-Encoded / Remote `file://` URIs and Unbounded Transcript Line Reads
- **Files:** `src/transcript.py:11, 14-45, 62-97`
- **Risk:** `file:///.../my%20shot.png` failed to decode `%20`, `file://remote-host/share/img.png` became a relative path, non-string values turned into `"None"`, symlinks were accepted, and huge transcript lines had no line length limit.
- **Fix:** Used `urlparse()` + `unquote()`, allowed only `""` / `"file"` schemes and `""` / `"localhost"` hosts, rejected null bytes, non-absolute paths, and symlinks, checked `isinstance(..., str)`, and skipped lines over `MAX_TRANSCRIPT_LINE_CHARS` (4 MiB).
- **Regression Tests:** `test_percent_encoded_and_localhost_file_uris_resolve`, `test_rejects_remote_uris_null_bytes_symlinks_and_bad_types` (`tests/test_config_transcript_state_hook.py`), `test_oversized_lines_bad_media_empty_uri_duplicates_and_oserrors` (`tests/e2e/test_e2e_tier5_adversarial.py`).

### FINDING-10 [LOW] - Failed Removal Marked Image Processed + Unhandled `OSError` in Matcher
- **Files:** `src/hook_runner.py:39-44, 61-86`, `src/matcher.py:78-87, 142-212, 234-263`
- **Risk:** Failed trash attempts still marked the uploaded image as processed so it was never retried, and a single `OSError` on one file in `watch_dirs` stopped matching for all other files.
- **Fix:** Tracked `failed_uploads` so failed removals stay unmarked for retry, validated `isinstance(raw_transcript, str)`, and wrapped file `stat()`/`open()`/`iterdir()`/`resolve()` calls in `try/except OSError`.
- **Regression Tests:** `test_failed_removal_leaves_uploaded_image_unmarked_for_retry` (`tests/test_config_transcript_state_hook.py`), `test_oserror_on_one_candidate_does_not_abort_matching` (`tests/test_matcher_and_hook.py`).

### FINDING-11 [LOW] - Concurrent State File Race and Permissive Cache Permissions
- **Files:** `src/state.py:40-52, 74-86, 132-176`
- **Risk:** Direct `write_text()` risked truncation under concurrent runs, and cache files used default umask (`0o755`/`0o644`), exposing filenames to other local users.
- **Fix:** Enforced `0o700` on cache directories, `0o600` + `O_NOFOLLOW` on `cleaner.log` and `processed_media.json.lock`, and `fcntl.flock` + `tempfile.mkstemp` + `os.fsync` + `os.replace` for `processed_media.json`.
- **Regression Tests:** `test_permissions_and_atomic_save_and_readonly_survival` (`tests/test_config_transcript_state_hook.py`), `test_symlink_refusals_corrupt_json_and_save_error_cleanup` (`tests/e2e/test_e2e_tier5_adversarial.py`).

### FINDING-12 [LOW] - Log Injection via Unescaped Filenames
- **Files:** `src/state.py:21-37`, `src/hook_runner.py:67-81, 102-105`
- **Risk:** Untrusted filenames containing `\n`, `\r`, or control characters could forge fake entries in `cleaner.log`.
- **Fix:** Added `sanitize_log_text()` and applied it to all logged paths, methods, and error messages.
- **Regression Tests:** `test_sanitize_log_text_escapes_control_characters`, `test_log_injection_escaped_in_cleaner_log` (`tests/test_config_transcript_state_hook.py`).

### Additional Edge-Case Findings Fixed During Adversarial Testing (Iteration 2)

#### FINDING-13 [MEDIUM] - Unhandled `OverflowError` on `1e309` / `Infinity` in Config
- **Files:** `src/config.py:48-52`
- **Risk:** `json.loads()` turns `1e309` or `Infinity` into `float("inf")`. Calling `int(float("inf"))` raised `OverflowError`, crashing `load_config()` and stopping cleanup.
- **Fix:** Rejected non-finite floats with `math.isfinite()` and added `OverflowError` to the `except` block in `_parse_bounded_int()`.
- **Regression Test:** `test_infinity_float_unknown_tilde_user_non_utf8_and_invalid_enabled_fail_safely` (`tests/test_config_transcript_state_hook.py`).

#### FINDING-14 [MEDIUM] - Unhandled `RuntimeError` on Unknown `~user` Paths
- **Files:** `src/config.py:96-102`, `src/hook_runner.py:46-49`
- **Risk:** In Python 3.12, `Path("~unknownuser/...").expanduser()` raises `RuntimeError`, not `OSError`. One typo in `watch_dirs` or `transcriptPath` crashed cleanup.
- **Fix:** Caught `(OSError, RuntimeError)` around `.expanduser()` in `_expand_dirs()` and `run_cleanup()`.
- **Regression Tests:** `test_infinity_float_unknown_tilde_user_non_utf8_and_invalid_enabled_fail_safely`, `test_non_string_or_null_or_unknown_user_transcript_path_returns_empty` (`tests/test_config_transcript_state_hook.py`).

#### FINDING-15 [MEDIUM] - Unhandled `UnicodeDecodeError` on Non-UTF-8 JSON Files
- **Files:** `src/config.py:116, 127`, `src/state.py:112`, `install.sh:40`, `uninstall.sh:21`
- **Risk:** `UnicodeDecodeError` inherits from `ValueError`, not `OSError` or `json.JSONDecodeError`. Non-UTF-8 bytes in `config.json` or `processed_media.json` crashed cleanup, and non-UTF-8 bytes in `hooks.json` printed a raw traceback.
- **Fix:** Added `UnicodeDecodeError` to the exception handlers in `load_config()`, `ProcessedState._load()`, `install.sh`, and `uninstall.sh`.
- **Regression Tests:** `test_infinity_float_unknown_tilde_user_non_utf8_and_invalid_enabled_fail_safely`, `test_corrupt_non_utf8_state_file_resets_cleanly` (`tests/test_config_transcript_state_hook.py`), `test_install_and_uninstall_reject_malformed_or_non_dict_hooks_json` (`tests/test_installer.py`).

#### FINDING-16 [LOW] - Fail-Open on Unrecognized `"enabled"` String (for example `"off"`)
- **Files:** `src/config.py:138`
- **Risk:** When `"enabled"` was set to `"off"` in `config.json`, `_parse_bool(data.get("enabled", True), True)` fell back to `True` (fail-open).
- **Fix:** Changed line 138 to `_parse_bool(data["enabled"], False) if "enabled" in data else True` so invalid `"enabled"` values disable cleanup safely.
- **Regression Test:** `test_infinity_float_unknown_tilde_user_non_utf8_and_invalid_enabled_fail_safely` (`tests/test_config_transcript_state_hook.py`).

### Cross-Platform Security Findings Fixed (Iteration 3)

#### FINDING-17 [CRITICAL] - Raw Windows Drive-Letter Paths Rejected by `urlparse()`
- **Files:** `src/transcript.py:21-55`
- **Risk:** `urlparse(r"C:\Users\Alice\.gemini\media.png")` sets `parsed.scheme == "c"`, causing `if parsed.scheme not in ("", "file"): return None` to reject every raw Windows drive-letter path in `transcript.jsonl`.
- **Fix:** Added `_is_windows_drive_path()` check before `urlparse(uri)` in `_resolve_local_image_path()` so raw Windows drive paths are treated as local file paths.
- **Regression Test:** `test_transcript_parses_raw_windows_drive_path_in_jsonl` (`tests/test_cross_platform.py`).

#### FINDING-18 [HIGH] - Windows UNC / Network Share Path SMB/NTLM Leak
- **Files:** `src/config.py:125-134`, `src/transcript.py:25-60`
- **Risk:** `ntpath.isabs(r"\\attacker\share\file.png")` returns `True` on Windows, allowing UNC paths in `watch_dirs` or `transcript.jsonl` to trigger outbound SMB connections and leak NTLM hashes.
- **Fix:** Explicitly rejected UNC/network paths (`startswith("\\\\")` or `startswith("//")`, and non-`localhost` `file://` hosts) in both `_expand_dirs()` and `_resolve_local_image_path()`, and required `_is_windows_drive_path()` on Windows.
- **Regression Test:** `test_unc_paths_rejected_in_config_and_transcript` (`tests/test_cross_platform.py`).

#### FINDING-19 [MEDIUM] - `cmd /c` Quoting / `%VAR%` Expansion and Win32 ABI / macOS Trash TOCTOU
- **Files:** `install.ps1:74-88`, `src/trash.py:26-30, 129-145`
- **Risk:** Windows hooks run under `cmd /c`, where `\"` does not escape quotes and `%VAR%` expands inside quotes; 32-bit Windows `<shellapi.h>` expects `_pack_ = 2` on `SHFILEOPSTRUCTW`; and `_move_to_macos_trash()` could overwrite an existing entry in a TOCTOU race.
- **Fix:** Rejected `"` and control characters in `runner_path` and escaped `%` as `%%` in `install.ps1`; set `_pack_ = 2` on `_SHFILEOPSTRUCTW` when `ctypes.sizeof(ctypes.c_void_p) == 4`; and added `os.path.lexists()` retry checks inside the move loop in `_move_to_macos_trash()`.
- **Regression Test:** `test_install_ps1_escapes_percent_and_rejects_quotes` (`tests/test_cross_platform.py`).

---

## 4. False Positives Checked and Ruled Out

1. **`skillspector` `AS1` (Agent Config Directory Access in `install.sh`, `uninstall.sh`, docs, and tests):**
   - **Check:** Verified `install.sh` and `uninstall.sh` only add or remove the `"antigravity-ss-cleaner"` entry in `~/.gemini/config/hooks.json` and never read tokens, credentials, or unrelated files. **Ruled out.**
2. **`skillspector` `AST4` (`subprocess.run` in `src/trash.py`):**
   - **Check:** Verified `subprocess.run()` uses `shell=False` (default), an explicit argument list, `--` before the file path, `_safe_which()`, and `timeout=5`. Command and option injection are blocked. **Ruled out.**
3. **`skillspector` `TM3` (`_safe_which` reading `PATH` in `src/trash.py:18`):**
   - **Check:** Verified `_safe_which()` removes relative and world-writable directories and falls back to `"/usr/bin:/bin"`. This is a defensive filter, not an unsafe default. **Ruled out.**
4. **Python 3.12 `Path.is_file()` null-byte and `rglob` symlink traversal checks:**
   - **Check:** On Python 3.12.3, `Path("/tmp/a\x00b.png").is_file()` returns `False` without crashing, and `os.walk(..., followlinks=False)` / `rglob("*")` do not enter symlinked folders. Explicit `"\x00"` checks, `is_symlink()` checks, and `_is_within_directory()` remain in place for defense in depth. **Ruled out.**

---

## 5. Areas Checked With Zero Findings

1. **Cryptography (`insecure-defaults`):** Exact file checks use `hashlib.sha256()` over 64 KiB chunks (`src/matcher.py:78-87`). `dHash` is used only for visual similarity, never for authentication, passwords, or data integrity. **0 findings.**
2. **Hardcoded Secrets and Credentials (`insecure-defaults`):** No API keys, tokens, passwords, or private keys exist anywhere in the repository. **0 findings.**
3. **Web, Network, SSRF, XSS, and SQL Surfaces (`vibesec`):** This is a 100% offline local CLI hook with no HTTP servers, no network calls, no database queries, and no HTML/XML rendering. **0 findings.**
4. **Antigravity Chat Image Preservation (`GEMINI.md` rule):** `remove_file()` in `src/hook_runner.py:64` is only called on `match.matched_path` inside `watch_dirs`, never on `uploaded_paths` from `transcript.jsonl`. **0 findings.**

---

## 6. Final Verification Results

- **Automated Test Suite (`python3 -m unittest discover -s tests -v`):** Passed `63` tests (`Ran 63 tests in 8.753s`, `OK`, exit code `0`, `0` failures, `0` skipped).
- **Shell Syntax Check (`bash -n install.sh uninstall.sh`):** Exited `0` with zero syntax errors.
- **Hook CLI Check (`echo '{"transcriptPath": "/nonexistent/transcript.jsonl"}' | python3 src/hook_runner.py`):** Printed `{"decision": "allow"}` on `stdout` and exited `0`.
- **Unicode / Emoji / Turkish Scan across all 22 to-be-tracked files:** `files=22`, `non_ascii=0`, `turkish_chars=0` (100% pure ASCII English).
- **Post-Fix `skillspector --no-llm` Scan:**
  - Runtime + installer copy (10 files, no `__pycache__/`): `Score 62/100` (`HIGH`), `Coverage 100.0%` (`10/10`), `4` expected findings (`2x HIGH AS1`, `1x MEDIUM TM3`, `1x MEDIUM AST4`).
  - Full clean tracked-file copy (22 files, no `__pycache__/`): `Score 88/100` (`CRITICAL`), `Coverage 95.5%` (`21` full, `1` partial), `43` expected static findings across docs, installer scripts, `src/trash.py`, and `tests/`.
