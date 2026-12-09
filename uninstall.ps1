$ErrorActionPreference = "Stop"

$HooksFile = Join-Path $HOME ".gemini\config\hooks.json"

if (-not (Test-Path $HooksFile)) {
    Write-Host "No global hooks.json found at $HooksFile. Nothing to remove."
    exit 0
}

$PythonExe = $null
$PythonArgs = @()
if (Get-Command python -ErrorAction SilentlyContinue) {
    $PythonExe = "python"
} elseif (Get-Command python3 -ErrorAction SilentlyContinue) {
    $PythonExe = "python3"
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $PythonExe = "py"
    $PythonArgs = @("-3")
} else {
    Write-Error "Python 3 was not found in PATH."
    exit 1
}

$PyScript = @'
import json
import os
import sys
import tempfile
from pathlib import Path

hooks_file = Path(sys.argv[1])
try:
    raw = hooks_file.read_text(encoding="utf-8").strip()
except (OSError, UnicodeDecodeError) as exc:
    print(f"Error: cannot read {hooks_file}: {exc}", file=sys.stderr)
    sys.exit(1)
if not raw:
    sys.exit(0)

try:
    data = json.loads(raw)
except json.JSONDecodeError as exc:
    print(f"Error: {hooks_file} is not valid JSON: {exc}", file=sys.stderr)
    sys.exit(1)

if not isinstance(data, dict):
    print(
        f"Error: {hooks_file} must contain a JSON object, not {type(data).__name__}.",
        file=sys.stderr,
    )
    sys.exit(1)

if "antigravity-ss-cleaner" in data:
    del data["antigravity-ss-cleaner"]
    content = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".hooks.", suffix=".tmp", dir=str(hooks_file.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, hooks_file)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    print(f"Removed antigravity-ss-cleaner hook from {hooks_file}")
else:
    print("antigravity-ss-cleaner hook was not found.")
'@

& $PythonExe @PythonArgs -c $PyScript $HooksFile
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
