# antigravity-ss-cleaner

A global Antigravity `Stop` hook that cleans up screenshots you send in chat. When the AI finishes a turn, the tool checks which screenshots you uploaded, finds the matching original files in your screenshot folders, and moves them to Trash.

> **Your chat history stays safe:** This tool only removes original files inside your configured `watch_dirs` (for example, `~/Pictures/Screenshots` or `~/Desktop`). It never touches Antigravity's own copy of uploaded images, so you can keep asking questions about them later in the same chat.

---

## How It Works

1. When Antigravity finishes a reply, the global `Stop` hook in `~/.gemini/config/hooks.json` runs `src/hook_runner.py`.
2. The script reads `transcriptPath` from `stdin` JSON and collects local image paths from `USER_INPUT` entries.
3. For each new image, it searches `watch_dirs` using a two-step check:
   - **Step 1 (Exact SHA-256):** If a file has the exact same size and SHA-256 hash, it matches right away.
   - **Step 2 (Shape + 256-bit dHash):** Antigravity often resizes large screenshots before sending them (for example, `1920x1200` to `1024x640`). If Pillow is installed, the script checks the image aspect ratio from the file header and then compares a 256-bit `dHash`. Flat or solid-color images skip Step 2 so unrelated blank images are never deleted by mistake.
4. **Safe Removal:** By default, matched files move to the system Trash (`gio trash` -> `trash-put` -> built-in Freedesktop Trash fallback).
5. **No Repeat Scans:** Checked uploaded image paths are saved in `~/.cache/antigravity-ss-cleaner/processed_media.json` so they are not scanned again on later turns.
6. **Never Blocks Antigravity:** The hook always prints `{"decision": "allow"}` to `stdout` and exits with code `0`, even if an error happens.

---

## Requirements

- **OS:** Linux
- **Python:** 3.10 or newer
- **Optional:** `Pillow` (`PIL`) for matching resized screenshots (`pip install Pillow` or `apt install python3-pil`). Without Pillow, only exact SHA-256 matching runs.
- **Trash tool:** `gio` or `trash-put` (if neither is installed, the tool moves files directly into `~/.local/share/Trash`).

---

## Installation

```bash
git clone https://github.com/hunte-av/antigravity-ss-cleaner.git
cd antigravity-ss-cleaner
chmod +x install.sh uninstall.sh
./install.sh
```

What `./install.sh` does:
- Adds the `antigravity-ss-cleaner` `Stop` hook to `~/.gemini/config/hooks.json` without changing your other hooks.
- Creates `~/.config/antigravity-ss-cleaner/config.json` from `config.default.json` if you do not have one yet.
- Sets owner-only permissions (`0700` on config folders, `0600` on JSON files).

---

## Uninstall

```bash
./uninstall.sh
```

This removes only the `antigravity-ss-cleaner` entry from `~/.gemini/config/hooks.json` and keeps your other hooks untouched.

---

## Configuration

Edit `~/.config/antigravity-ss-cleaner/config.json`. Below are the default values from `config.default.json`:

```json
{
  "watch_dirs": [
    "~/Pictures/Screenshots",
    "~/Desktop"
  ],
  "recursive": false,
  "delete_mode": "trash",
  "dhash_size": 16,
  "dhash_max_distance": 12,
  "aspect_ratio_tolerance": 0.03,
  "supported_extensions": [
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp"
  ],
  "enabled": true
}
```

Option details:
- `watch_dirs`: List of screenshot folders to check. Must start with `~` or `/`. Blank values, relative paths, and symlinks are ignored for safety.
- `recursive`: Set to `true` to scan subfolders inside `watch_dirs`, or `false` (default) to scan only the top folder. Symlinked subfolders are always skipped.
- `delete_mode`: `"trash"` (default, moves matched files to Trash) or `"permanent"` (deletes files directly).
- `dhash_size`: Grid size for perceptual matching (`8` to `64`, default `16`, which gives a 256-bit hash).
- `dhash_max_distance`: Maximum bit difference allowed for a dHash match (`0` to `256`, default `12`).
- `aspect_ratio_tolerance`: Allowed difference in width/height ratio before running dHash (`0.0` to `1.0`, default `0.03`).
- `supported_extensions`: File extensions to check in `watch_dirs`.
- `enabled`: Set to `false` to pause cleanup without uninstalling the hook. Broken user config files also disable cleanup safely.

---

## Security Hardening

This repository was audited with `vibesec`, `insecure-defaults`, `differential-review`, `bug-hunter`, and `skillspector`. Key protections include:
- No shell command strings (`shell=False`, explicit argument lists, and `--` before file paths).
- Symlink rejection across watched folders, transcripts, Trash operations, log files, and state files.
- Protection against flat-image dHash false matches, decompression bombs, and huge files (`> 100 MiB`).
- Fail-closed config loading and atomic file writes with `0700`/`0600` permissions.

See [SECURITY_AUDIT.md](SECURITY_AUDIT.md) for the full list of findings, fixes, false positives, and verification results.

---

## Logs and Cache

- **Log file:** `~/.cache/antigravity-ss-cleaner/cleaner.log`
- **Processed image cache:** `~/.cache/antigravity-ss-cleaner/processed_media.json` (keeps up to 2000 recent entries)

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
