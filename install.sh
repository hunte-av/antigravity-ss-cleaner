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
chmod 700 "${HOOKS_DIR}" "${CONFIG_DIR}"

if [[ ! -f "${CONFIG_FILE}" ]]; then
  cp "${REPO_DIR}/config.default.json" "${CONFIG_FILE}"
  chmod 600 "${CONFIG_FILE}"
  echo "Created default config at ${CONFIG_FILE}"
else
  echo "Keeping existing config at ${CONFIG_FILE}"
fi

python3 - "${HOOKS_FILE}" "${RUNNER_PATH}" <<'PY'
import json
import os
import shlex
import sys
import tempfile
from pathlib import Path

hooks_file = Path(sys.argv[1])
runner_path = sys.argv[2]

data = {}
if hooks_file.is_file():
    try:
        raw = hooks_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        print(f"Error: cannot read {hooks_file}: {exc}", file=sys.stderr)
        sys.exit(1)
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            print(f"Error: {hooks_file} is not valid JSON: {exc}", file=sys.stderr)
            sys.exit(1)
        if not isinstance(parsed, dict):
            print(
                f"Error: {hooks_file} must contain a JSON object, not {type(parsed).__name__}.",
                file=sys.stderr,
            )
            sys.exit(1)
        data = parsed

data["antigravity-ss-cleaner"] = {
    "enabled": True,
    "Stop": [
        {
            "type": "command",
            "command": f"python3 {shlex.quote(runner_path)}",
            "timeout": 30,
        }
    ],
}

content = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
fd, tmp_name = tempfile.mkstemp(prefix=".hooks.", suffix=".tmp", dir=str(hooks_file.parent))
tmp_path = Path(tmp_name)
try:
    os.chmod(tmp_path, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)
    os.replace(tmp_path, hooks_file)
except Exception:
    tmp_path.unlink(missing_ok=True)
    raise

print(f"Saved global Stop hook in {hooks_file}")
PY

if python3 -c "import PIL" >/dev/null 2>&1; then
  echo "Pillow found: matching for resized screenshots is ON."
else
  echo "Warning: Pillow (PIL) is not installed. Only exact SHA-256 matching will run."
  echo "Install Pillow to match resized screenshots: pip install Pillow (or apt install python3-pil)"
fi

if [[ "$(uname -s)" == "Darwin" ]]; then
  if [[ -x "/usr/bin/trash" ]] || command -v trash >/dev/null 2>&1; then
    echo "Trash tool: macOS trash CLI."
  else
    echo "Trash tool: built-in macOS Trash (~/.Trash)."
  fi
elif command -v gio >/dev/null 2>&1; then
  echo "Trash tool: gio trash (system Trash)."
elif command -v trash-put >/dev/null 2>&1; then
  echo "Trash tool: trash-put."
else
  echo "Trash tool: built-in Freedesktop Trash (~/.local/share/Trash)."
fi

echo "Done. antigravity-ss-cleaner is now active in all Antigravity sessions."
