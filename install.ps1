$ErrorActionPreference = "Stop"

$RepoDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$HooksDir = Join-Path $HOME ".gemini\config"
$HooksFile = Join-Path $HooksDir "hooks.json"
$AppDataDir = if ($env:APPDATA) { $env:APPDATA } else { Join-Path $HOME "AppData\Roaming" }
$ConfigDir = Join-Path $AppDataDir "antigravity-ss-cleaner"
$ConfigFile = Join-Path $ConfigDir "config.json"
$RunnerPath = Join-Path $RepoDir "src\hook_runner.py"
$DefaultConfig = Join-Path $RepoDir "config.default.json"

Write-Host "Installing antigravity-ss-cleaner globally..."

New-Item -ItemType Directory -Force -Path $HooksDir | Out-Null
New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null

if (-not (Test-Path $ConfigFile)) {
    Copy-Item -Path $DefaultConfig -Destination $ConfigFile
    Write-Host "Created default config at $ConfigFile"
} else {
    Write-Host "Keeping existing config at $ConfigFile"
}

$PythonExe = $null
$PythonArgs = @()
$HookPrefix = "python"
if (Get-Command python -ErrorAction SilentlyContinue) {
    $PythonExe = "python"
    $HookPrefix = "python"
} elseif (Get-Command python3 -ErrorAction SilentlyContinue) {
    $PythonExe = "python3"
    $HookPrefix = "python3"
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $PythonExe = "py"
    $PythonArgs = @("-3")
    $HookPrefix = "py -3"
} else {
    Write-Error "Python 3 was not found in PATH. Please install Python 3.10+ first."
    exit 1
}

$PyScript = @'
import json
import os
import sys
import tempfile
from pathlib import Path

hooks_file = Path(sys.argv[1])
runner_path = sys.argv[2]
hook_prefix = sys.argv[3]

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

if ('"' in runner_path or any(ord(ch) < 32 or ord(ch) == 127 for ch in runner_path)):
    print("Error: runner_path contains unsupported characters.", file=sys.stderr)
    sys.exit(1)

escaped_runner = runner_path.replace("%", "%%")
data["antigravity-ss-cleaner"] = {
    "enabled": True,
    "Stop": [
        {
            "type": "command",
            "command": f'{hook_prefix} "{escaped_runner}"',
            "timeout": 30,
        }
    ],
}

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

print(f"Saved global Stop hook in {hooks_file}")
'@

& $PythonExe @PythonArgs -c $PyScript $HooksFile $RunnerPath $HookPrefix
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

& $PythonExe @PythonArgs -c "import PIL" 2>$null
if ($LASTEXITCODE -eq 0) {
    Write-Host "Pillow found: matching for resized screenshots is ON."
} else {
    Write-Host "Warning: Pillow (PIL) is not installed. Only exact SHA-256 matching will run."
    Write-Host "Install Pillow to match resized screenshots: python -m pip install Pillow"
}

Write-Host "Trash tool: Windows Recycle Bin (SHFileOperationW)."
Write-Host "Done. antigravity-ss-cleaner is now active in all Antigravity sessions."
