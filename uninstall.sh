#!/usr/bin/env bash
set -euo pipefail

HOOKS_FILE="${HOME}/.gemini/config/hooks.json"

if [[ ! -f "${HOOKS_FILE}" ]]; then
  echo "No global hooks.json found at ${HOOKS_FILE}. Nothing to uninstall."
  exit 0
fi

python3 - "${HOOKS_FILE}" <<'PY'
import json
import sys
from pathlib import Path

hooks_file = Path(sys.argv[1])
raw = hooks_file.read_text(encoding="utf-8").strip()
if not raw:
    sys.exit(0)

data = json.loads(raw)
if "antigravity-ss-cleaner" in data:
    del data["antigravity-ss-cleaner"]
    hooks_file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Removed antigravity-ss-cleaner hook from {hooks_file}")
else:
    print("antigravity-ss-cleaner hook was not registered.")
PY
