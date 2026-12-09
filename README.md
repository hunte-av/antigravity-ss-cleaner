# antigravity-ss-cleaner

Automatic screenshot cleaner for Google Antigravity on Linux, macOS, and Windows.

When you paste or upload a screenshot into an Antigravity chat, Antigravity copies the image into its own folder. The original file stays in your Screenshots folder. After each AI turn finishes, this tool finds matching original screenshots and moves them to your system Trash or Recycle Bin. Your chat history and uploaded copies are never touched.

## How It Works

1. Runs automatically via Antigravity's global `Stop` hook.
2. Reads `USER_INPUT` image entries from the session `transcript.jsonl`.
3. Matches files in your watched folders using two checks:
   - Exact SHA-256 hash and image size.
   - Resized perceptual dHash (requires `Pillow`).
4. Moves matched originals to Trash (Linux Trash, macOS `~/.Trash`, or Windows Recycle Bin).
5. Always returns `{"decision": "allow"}` so it never blocks Antigravity.

## Requirements

- Python 3.10 or newer
- Optional: `Pillow` (`python3 -m pip install Pillow`) to match resized screenshots

## Install

### Linux and macOS

```bash
git clone https://github.com/hunte-av/antigravity-ss-cleaner.git
cd antigravity-ss-cleaner
./install.sh
```

### Windows (PowerShell)

```powershell
git clone https://github.com/hunte-av/antigravity-ss-cleaner.git
cd antigravity-ss-cleaner
.\install.ps1
```

Both installers register the `antigravity-ss-cleaner` hook in `~/.gemini/config/hooks.json` (`%USERPROFILE%\.gemini\config\hooks.json` on Windows) and create a default config file if one does not exist.

## Configuration

Config file locations:
- Linux / macOS: `~/.config/antigravity-ss-cleaner/config.json`
- Windows: `%APPDATA%\antigravity-ss-cleaner\config.json`

Default settings (`config.default.json`):

```json
{
  "watch_dirs": [
    "~/Pictures/Screenshots"
  ],
  "recursive": false,
  "delete_mode": "trash",
  "dhash_size": 16,
  "dhash_max_distance": 12,
  "aspect_ratio_tolerance": 0.03,
  "supported_extensions": [".png", ".jpg", ".jpeg", ".webp", ".bmp"],
  "enabled": true
}
```

- `watch_dirs`: Folders to scan (supports `~`, POSIX paths, and Windows `C:\...` or `%USERPROFILE%\...` paths).
- `delete_mode`: `"trash"` (default, safe) or `"permanent"`.
- `enabled`: Set to `false` to pause cleanup without uninstalling.

## Uninstall

- Linux / macOS: `./uninstall.sh`
- Windows (PowerShell): `.\uninstall.ps1`

## Tests

```bash
python3 -m unittest discover -s tests -v
```
