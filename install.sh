#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOOKS_DIR="${HOME}/.gemini/config"
HOOKS_FILE="${HOOKS_DIR}/hooks.json"
CONFIG_DIR="${HOME}/.config/antigravity-ss-cleaner"
CONFIG_FILE="${CONFIG_DIR}/config.json"
RUNNER_PATH="${REPO_DIR}/src/hook_runner.py"

echo "Installing antigravity-ss-cleaner globally..."

chmod +x "${RUNNER_PATH}"
mkdir -p "${HOOKS_DIR}" "${CONFIG_DIR}"

if [[ ! -f "${CONFIG_FILE}" ]]; then
  cp "${REPO_DIR}/config.default.json" "${CONFIG_FILE}"
  echo "Created default config at ${CONFIG_FILE}"
else
  echo "Keeping existing config at ${CONFIG_FILE}"
fi

python3 - "${HOOKS_FILE}" "${RUNNER_PATH}" <<'PY'
import json
import sys
from pathlib import Path

hooks_file = Path(sys.argv[1])
runner_path = sys.argv[2]

data = {}
if hooks_file.is_file():
    raw = hooks_file.read_text(encoding="utf-8").strip()
    if raw:
        data = json.loads(raw)

data["antigravity-ss-cleaner"] = {
    "enabled": True,
    "Stop": [
        {
            "type": "command",
            "command": f"python3 '{runner_path}'",
            "timeout": 15,
        }
    ],
}

hooks_file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"Registered global Stop hook in {hooks_file}")
PY

if python3 -c "import PIL" >/dev/null 2>&1; then
  echo "Pillow detected: resize-tolerant perceptual dHash matching is ACTIVE."
else
  echo "Warning: Pillow (PIL) is not installed. Only exact SHA-256 matching will run."
  echo "Install Pillow for resized screenshot matching: pip install Pillow (or apt install python3-pil)"
fi

if command -v gio >/dev/null 2>&1; then
  echo "Trash backend: gio trash (native Freedesktop Trash)."
elif command -v trash-put >/dev/null 2>&1; then
  echo "Trash backend: trash-put."
else
  echo "Trash backend: built-in Freedesktop Trash (~/.local/share/Trash)."
fi

echo "Done! antigravity-ss-cleaner is now active globally across all Antigravity sessions."
