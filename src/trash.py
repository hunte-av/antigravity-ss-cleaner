"""Safe file deletion utilities (Freedesktop Trash / gio trash / permanent)."""

from __future__ import annotations

import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from urllib.parse import quote


def _move_to_freedesktop_trash(path: Path) -> bool:
    """Fallback Freedesktop.org Trash implementation when CLI tools are missing."""
    trash_root = Path.home() / ".local" / "share" / "Trash"
    files_dir = trash_root / "files"
    info_dir = trash_root / "info"
    files_dir.mkdir(parents=True, exist_ok=True)
    info_dir.mkdir(parents=True, exist_ok=True)

    target_name = path.name
    counter = 1
    while (files_dir / target_name).exists() or (info_dir / f"{target_name}.trashinfo").exists():
        target_name = f"{path.stem}_{counter}{path.suffix}"
        counter += 1

    trashinfo_content = (
        "[Trash Info]\n"
        f"Path={quote(str(path.resolve()))}\n"
        f"DeletionDate={datetime.now().strftime('%Y-%m-%dT%H:%M:%S')}\n"
    )
    (info_dir / f"{target_name}.trashinfo").write_text(trashinfo_content, encoding="utf-8")
    shutil.move(str(path), str(files_dir / target_name))
    return True


def remove_file(path: Path, delete_mode: str = "trash") -> tuple[bool, str]:
    """Move a file to trash (default) or delete permanently.

    Returns (success, method_used).
    """
    if not path.is_file():
        return False, "missing"

    if delete_mode == "permanent":
        path.unlink()
        return True, "permanent"

    gio_bin = shutil.which("gio")
    if gio_bin:
        result = subprocess.run(
            [gio_bin, "trash", "--", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            return True, "gio-trash"

    trash_put_bin = shutil.which("trash-put")
    if trash_put_bin:
        result = subprocess.run(
            [trash_put_bin, "--", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0:
            return True, "trash-put"

    if _move_to_freedesktop_trash(path):
        return True, "freedesktop-trash"

    return False, "failed"
