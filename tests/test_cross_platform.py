"""Unit tests for Linux, macOS, and Windows cross-platform support."""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src import config, state, transcript, trash


class TestCrossPlatformConfigAndTranscript(unittest.TestCase):
    """Tests for Windows config paths, env expansion, and file:///C:/ URIs."""

    def test_windows_expand_dirs_accepts_drive_and_env_vars_and_rejects_relative(self) -> None:
        with (
            patch.object(config, "_is_windows", return_value=True),
            patch.dict(os.environ, {"USERPROFILE": r"C:\Users\alice"}, clear=False),
        ):
            dirs = config._expand_dirs(
                [
                    r"C:\Users\alice\Pictures",
                    "D:/Screenshots",
                    r"%USERPROFILE%\Desktop\Shots",
                    ".",
                    "subdir",
                    r"relative\path",
                    "",
                ]
            )

        self.assertEqual(len(dirs), 3)
        self.assertEqual(dirs[0], PureWindowsPath(r"C:\Users\alice\Pictures"))
        self.assertEqual(dirs[1], PureWindowsPath(r"D:\Screenshots"))
        self.assertEqual(dirs[2], PureWindowsPath(r"C:\Users\alice\Desktop\Shots"))

    def test_windows_default_config_and_cache_paths(self) -> None:
        with (
            patch.object(config, "_is_windows", return_value=True),
            patch.dict(os.environ, {"APPDATA": r"C:\Users\alice\AppData\Roaming"}, clear=False),
        ):
            cfg_path = config.get_default_config_path()
        self.assertEqual(
            cfg_path,
            PureWindowsPath(r"C:\Users\alice\AppData\Roaming")
            / "antigravity-ss-cleaner"
            / "config.json",
        )

        with (
            patch.object(state, "_is_windows", return_value=True),
            patch.dict(os.environ, {"LOCALAPPDATA": r"C:\Users\alice\AppData\Local"}, clear=False),
        ):
            cache_dir = state.get_default_cache_dir()
        self.assertEqual(
            cache_dir,
            PureWindowsPath(r"C:\Users\alice\AppData\Local") / "antigravity-ss-cleaner",
        )

    def test_transcript_parses_windows_file_uri(self) -> None:
        with (
            patch.object(transcript, "_is_windows", return_value=True),
            patch.object(transcript.Path, "is_symlink", return_value=False),
            patch.object(transcript.Path, "is_file", return_value=True),
        ):
            resolved = transcript._resolve_local_image_path("file:///C:/Users/alice/shot%201.png")

        self.assertIsNotNone(resolved)
        self.assertEqual(str(resolved), "C:/Users/alice/shot 1.png")

    def test_transcript_parses_raw_windows_drive_path_in_jsonl(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tfile = Path(tmpdir) / "transcript.jsonl"
            tfile.write_text(
                json.dumps(
                    {
                        "type": "USER_INPUT",
                        "media": [
                            {
                                "mime_type": "image/png",
                                "uri": r"C:\Users\Alice\.gemini\media.png",
                            }
                        ],
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            with (
                patch.object(transcript, "_is_windows", return_value=True),
                patch.object(transcript.Path, "is_symlink", return_value=False),
                patch.object(transcript.Path, "is_file", return_value=True),
            ):
                paths = transcript.extract_user_image_paths(tfile)

        self.assertEqual(len(paths), 1)
        self.assertEqual(str(paths[0]), r"C:\Users\Alice\.gemini\media.png")

    def test_unc_paths_rejected_in_config_and_transcript(self) -> None:
        with (
            patch.object(config, "_is_windows", return_value=True),
            patch.dict(os.environ, {"SHARE": r"\\attacker\share"}, clear=False),
        ):
            dirs = config._expand_dirs(
                [
                    r"\\attacker\share\shots",
                    "//attacker/share/shots",
                    r"%SHARE%\shots",
                ]
            )
        self.assertEqual(dirs, [])

        with (
            patch.object(transcript, "_is_windows", return_value=True),
            patch.object(transcript.Path, "is_symlink", return_value=False),
            patch.object(transcript.Path, "is_file", return_value=True),
        ):
            self.assertIsNone(transcript._resolve_local_image_path(r"\\attacker\share\shot.png"))
            self.assertIsNone(transcript._resolve_local_image_path("//attacker/share/shot.png"))
            self.assertIsNone(
                transcript._resolve_local_image_path("file://attacker/share/shot.png")
            )


class TestCrossPlatformTrashAndLock(unittest.TestCase):
    """Tests for Windows Recycle Bin, macOS ~/.Trash, and msvcrt locking."""

    def test_windows_recycle_bin_uses_shfileoperationw(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            shot = Path(tmpdir) / "shot.png"
            shot.write_bytes(b"pngdata")

            captured: dict[str, object] = {}

            def fake_sh_file_op(op_ptr: object) -> int:
                op = op_ptr._obj  # type: ignore[attr-defined]
                captured["wFunc"] = op.wFunc
                captured["pFrom"] = op.pFrom
                captured["fFlags"] = op.fFlags
                return 0

            fake_windll = SimpleNamespace(
                shell32=SimpleNamespace(SHFileOperationW=fake_sh_file_op)
            )

            with (
                patch.object(trash, "_is_windows", return_value=True),
                patch.object(trash.ctypes, "windll", fake_windll, create=True),
            ):
                ok, method = trash.remove_file(shot, delete_mode="trash")

            self.assertTrue(ok)
            self.assertEqual(method, "windows-recycle-bin")
            self.assertEqual(captured["wFunc"], 3)
            self.assertEqual(captured["pFrom"], str(shot.resolve()))
            expected_flags = 0x0040 | 0x0010 | 0x0400 | 0x0004
            self.assertEqual(captured["fFlags"], expected_flags)

    def test_safe_which_windows_fallback_uses_system32(self) -> None:
        with (
            patch.object(trash, "_is_windows", return_value=True),
            patch.dict(os.environ, {"PATH": "", "SystemRoot": r"C:\Windows"}, clear=False),
            patch.object(trash.shutil, "which", return_value=None) as mock_which,
        ):
            trash._safe_which("cmd.exe")
            mock_which.assert_called_once_with("cmd.exe", path=r"C:\Windows\System32")

    def test_macos_trash_fallback_moves_with_collision_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir)
            trash_dir = home / ".Trash"
            trash_dir.mkdir(parents=True)
            (trash_dir / "shot.png").write_bytes(b"existing")

            src_file = home / "shot.png"
            src_file.write_bytes(b"new-shot")

            with (
                patch.object(trash, "_is_windows", return_value=False),
                patch.object(trash.sys, "platform", "darwin"),
                patch.object(trash.os.path, "isfile", return_value=False),
                patch.object(trash, "_safe_which", return_value=None),
                patch.object(trash.Path, "home", return_value=home),
            ):
                ok, method = trash.remove_file(src_file, delete_mode="trash")

            self.assertTrue(ok)
            self.assertEqual(method, "macos-trash")
            self.assertFalse(src_file.exists())
            self.assertTrue((trash_dir / "shot_1.png").is_file())
            self.assertEqual((trash_dir / "shot_1.png").read_bytes(), b"new-shot")

    def test_windows_msvcrt_lock_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = Path(tmpdir) / "processed_media.json"
            fake_msvcrt = SimpleNamespace(
                LK_LOCK=1,
                LK_UNLCK=0,
                locking=MagicMock(),
            )
            with (
                patch.object(state, "_is_windows", return_value=True),
                patch.object(state, "msvcrt", fake_msvcrt),
                patch.object(state, "fcntl", None),
            ):
                st = state.ProcessedState(state_file)
                st.mark_processed("/tmp/example.png")
                st.save()

            self.assertEqual(fake_msvcrt.locking.call_count, 2)
            lock_calls = fake_msvcrt.locking.call_args_list
            self.assertEqual(lock_calls[0].args[1], 1)
            self.assertEqual(lock_calls[1].args[1], 0)
            self.assertTrue(state_file.is_file())

    def test_install_ps1_escapes_percent_and_rejects_quotes(self) -> None:
        ps1_text = (REPO_ROOT / "install.ps1").read_text(encoding="utf-8")
        match = re.search(r"\$PyScript = @'\n(.*?)\n'@", ps1_text, re.DOTALL)
        self.assertIsNotNone(match)
        py_script = match.group(1)  # type: ignore[union-attr]

        with tempfile.TemporaryDirectory() as tmpdir:
            hooks_file = Path(tmpdir) / "hooks.json"
            res = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    py_script,
                    str(hooks_file),
                    r"C:\Users\100%real\src\hook_runner.py",
                    "python",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            saved = json.loads(hooks_file.read_text(encoding="utf-8"))
            cmd = saved["antigravity-ss-cleaner"]["Stop"][0]["command"]
            self.assertEqual(cmd, r'python "C:\Users\100%%real\src\hook_runner.py"')

            bad_res = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    py_script,
                    str(hooks_file),
                    r'C:\Users\bad"path\hook_runner.py',
                    "python",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(bad_res.returncode, 0)


if __name__ == "__main__":
    unittest.main()
