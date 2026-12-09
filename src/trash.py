"""Safe file removal helpers (Freedesktop Trash, gio trash, or permanent delete)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import quote

SUBPROCESS_TIMEOUT_SECONDS = 5


def _safe_which(binary_name: str) -> Optional[str]:
    """Find a command in PATH while skipping relative or world-writable folders."""
    safe_dirs: list[str] = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            continue
        try:
            st = os.stat(entry)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode) and (st.st_mode & 0o002) == 0:
            safe_dirs.append(entry)

    safe_path = os.pathsep.join(safe_dirs) if safe_dirs else "/usr/bin:/bin"
    return shutil.which(binary_name, path=safe_path)


def _move_to_freedesktop_trash(path: Path) -> bool:
    """Move a file to the local Freedesktop.org Trash folder."""
    trash_root = Path.home() / ".local" / "share" / "Trash"
    files_dir = trash_root / "files"
    info_dir = trash_root / "info"
    try:
        trash_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        files_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        info_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        resolved_source = path.resolve()
    except OSError:
        return False

    trashinfo_content = (
        "[Trash Info]\n"
        f"Path={quote(str(resolved_source))}\n"
        f"DeletionDate={datetime.now().strftime('%Y-%m-%dT%H:%M:%S')}\n"
    ).encode("utf-8")

    target_name = path.name
    counter = 1
    info_path: Optional[Path] = None
    dest_path: Optional[Path] = None

    for _ in range(10000):
        candidate_dest = files_dir / target_name
        candidate_info = info_dir / f"{target_name}.trashinfo"
        if os.path.lexists(candidate_dest) or os.path.lexists(candidate_info):
            target_name = f"{path.stem}_{counter}{path.suffix}"
            counter += 1
            continue

        try:
            fd = os.open(candidate_info, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                written = 0
                while written < len(trashinfo_content):
                    written += os.write(fd, trashinfo_content[written:])
            finally:
                os.close(fd)
            info_path = candidate_info
            dest_path = candidate_dest
            break
        except FileExistsError:
            target_name = f"{path.stem}_{counter}{path.suffix}"
            counter += 1
        except OSError:
            return False

    if info_path is None or dest_path is None:
        return False

    try:
        shutil.move(str(path), str(dest_path))
    except OSError:
        try:
            info_path.unlink(missing_ok=True)
        except OSError:
            pass
        return False

    return True


def _run_trash_command(command: list[str]) -> bool:
    """Run an external trash tool safely with a short timeout."""
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=SUBPROCESS_TIMEOUT_SECONDS,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def remove_file(path: Path, delete_mode: str = "trash") -> tuple[bool, str]:
    """Move a file to Trash (default) or delete it permanently.

    Returns (success, method_used).
    """
    try:
        if path.is_symlink():
            return False, "symlink"
        if not path.is_file():
            return False, "missing"
    except OSError:
        return False, "missing"

    if delete_mode == "permanent":
        try:
            path.unlink()
            return True, "permanent"
        except OSError:
            return False, "permanent-error"

    gio_bin = _safe_which("gio")
    if gio_bin and _run_trash_command([gio_bin, "trash", "--", str(path)]):
        return True, "gio-trash"

    trash_put_bin = _safe_which("trash-put")
    if trash_put_bin and _run_trash_command([trash_put_bin, "--", str(path)]):
        return True, "trash-put"

    if _move_to_freedesktop_trash(path):
        return True, "freedesktop-trash"

    return False, "freedesktop-trash-error"
