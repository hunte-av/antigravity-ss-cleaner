"""Safe file removal helpers (Linux Trash, macOS Trash, Windows Recycle Bin, or permanent delete)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import ntpath
import os
import shutil
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional
from urllib.parse import quote

SUBPROCESS_TIMEOUT_SECONDS = 5
_FO_DELETE = 3
_FOF_SILENT = 0x0004
_FOF_NOCONFIRMATION = 0x0010
_FOF_ALLOWUNDO = 0x0040
_FOF_NOERRORUI = 0x0400


class _SHFILEOPSTRUCTW(ctypes.Structure):
    """Win32 SHFILEOPSTRUCTW structure for Recycle Bin operations."""

    if ctypes.sizeof(ctypes.c_void_p) == 4:
        _pack_ = 2

    _fields_ = [
        ("hwnd", ctypes.wintypes.HWND),
        ("wFunc", ctypes.wintypes.UINT),
        ("pFrom", ctypes.wintypes.LPCWSTR),
        ("pTo", ctypes.wintypes.LPCWSTR),
        ("fFlags", ctypes.wintypes.WORD),
        ("fAnyOperationsAborted", ctypes.wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.wintypes.LPCWSTR),
    ]


def _is_windows() -> bool:
    """Return True when running on Windows."""
    return os.name == "nt" or sys.platform == "win32"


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
        if not stat.S_ISDIR(st.st_mode):
            continue
        if _is_windows() or (st.st_mode & 0o002) == 0:
            safe_dirs.append(entry)

    if safe_dirs:
        safe_path = os.pathsep.join(safe_dirs)
    elif _is_windows():
        system_root = os.environ.get("SystemRoot", r"C:\Windows")
        safe_path = ntpath.join(system_root, "System32")
    else:
        safe_path = "/usr/bin:/bin"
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


def _move_to_macos_trash(path: Path) -> bool:
    """Move a file to ~/.Trash on macOS with collision-safe naming."""
    trash_dir = Path.home() / ".Trash"
    try:
        if path.is_symlink():
            return False
        trash_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        return False

    target_name = path.name
    counter = 1
    for _ in range(10000):
        dest_path = trash_dir / target_name
        if os.path.lexists(dest_path):
            target_name = f"{path.stem}_{counter}{path.suffix}"
            counter += 1
            continue
        try:
            if os.path.lexists(dest_path):
                target_name = f"{path.stem}_{counter}{path.suffix}"
                counter += 1
                continue
            shutil.move(str(path), str(dest_path))
            return True
        except OSError:
            return False

    return False


def _move_to_windows_recycle_bin(path: Path) -> bool:
    """Move a file to the Windows Recycle Bin using SHFileOperationW."""
    try:
        if path.is_symlink():
            return False
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return False
        resolved = str(path.resolve())
    except OSError:
        return False

    op = _SHFILEOPSTRUCTW(
        hwnd=None,
        wFunc=_FO_DELETE,
        pFrom=resolved + "\0\0",
        pTo=None,
        fFlags=_FOF_ALLOWUNDO | _FOF_NOCONFIRMATION | _FOF_NOERRORUI | _FOF_SILENT,
        fAnyOperationsAborted=False,
        hNameMappings=None,
        lpszProgressTitle=None,
    )
    try:
        result = windll.shell32.SHFileOperationW(ctypes.byref(op))
        return result == 0 and not op.fAnyOperationsAborted
    except (OSError, AttributeError):
        return False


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

    if _is_windows():
        if _move_to_windows_recycle_bin(path):
            return True, "windows-recycle-bin"
        return False, "windows-recycle-bin-error"

    if sys.platform == "darwin":
        mac_trash_bin = "/usr/bin/trash" if os.path.isfile("/usr/bin/trash") else _safe_which("trash")
        if mac_trash_bin and _run_trash_command([mac_trash_bin, str(path)]):
            return True, "macos-trash-cli"
        if _move_to_macos_trash(path):
            return True, "macos-trash"
        return False, "macos-trash-error"

    gio_bin = _safe_which("gio")
    if gio_bin and _run_trash_command([gio_bin, "trash", "--", str(path)]):
        return True, "gio-trash"

    trash_put_bin = _safe_which("trash-put")
    if trash_put_bin and _run_trash_command([trash_put_bin, "--", str(path)]):
        return True, "trash-put"

    if _move_to_freedesktop_trash(path):
        return True, "freedesktop-trash"

    return False, "freedesktop-trash-error"
