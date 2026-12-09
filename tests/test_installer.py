"""Tests for install.sh and uninstall.sh using isolated temporary HOME folders."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent


def _copy_repo_for_install(dest_dir: Path) -> Path:
    """Copy installer files and hook runner into dest_dir."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    for name in ("install.sh", "uninstall.sh", "config.default.json"):
        shutil.copy2(REPO_ROOT / name, dest_dir / name)
    src_dir = dest_dir / "src"
    src_dir.mkdir(exist_ok=True)
    shutil.copy2(REPO_ROOT / "src" / "hook_runner.py", src_dir / "hook_runner.py")
    os.chmod(dest_dir / "install.sh", 0o755)
    os.chmod(dest_dir / "uninstall.sh", 0o755)
    return dest_dir


class TestInstaller(unittest.TestCase):
    def test_install_quotes_single_quotes_sets_permissions_and_preserves_hooks(self) -> None:
        """FINDING-08: shlex.quote handles single quotes in repo path and writes hooks.json safely."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            fake_home.mkdir()
            repo_copy = _copy_repo_for_install(root / "bob's repo")

            hooks_dir = fake_home / ".gemini" / "config"
            hooks_dir.mkdir(parents=True)
            hooks_file = hooks_dir / "hooks.json"
            existing_hooks = {"other-hook": {"enabled": True, "Stop": []}}
            hooks_file.write_text(json.dumps(existing_hooks), encoding="utf-8")

            env = os.environ.copy()
            env["HOME"] = str(fake_home)

            proc = subprocess.run(
                ["bash", str(repo_copy / "install.sh")],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("Saved global Stop hook", proc.stdout)

            data = json.loads(hooks_file.read_text(encoding="utf-8"))
            self.assertIn("other-hook", data)
            self.assertIn("antigravity-ss-cleaner", data)

            cmd = data["antigravity-ss-cleaner"]["Stop"][0]["command"]
            parts = shlex.split(cmd)
            self.assertEqual(parts[0], "python3")
            self.assertEqual(parts[1], str(repo_copy / "src" / "hook_runner.py"))

            config_dir = fake_home / ".config" / "antigravity-ss-cleaner"
            config_file = config_dir / "config.json"
            self.assertTrue(config_file.is_file())
            self.assertEqual(stat.S_IMODE(hooks_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(config_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(config_file.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(hooks_file.stat().st_mode), 0o600)

            # Re-running install.sh keeps user customizations in config.json.
            custom_cfg = {"enabled": False, "watch_dirs": ["~/Desktop"]}
            config_file.write_text(json.dumps(custom_cfg), encoding="utf-8")
            subprocess.run(
                ["bash", str(repo_copy / "install.sh")],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(json.loads(config_file.read_text(encoding="utf-8")), custom_cfg)

    def test_install_and_uninstall_reject_malformed_or_non_dict_hooks_json(self) -> None:
        """FINDING-08: invalid or non-dict hooks.json fails cleanly without overwriting the file."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            fake_home.mkdir()
            repo_copy = _copy_repo_for_install(root / "repo")

            hooks_dir = fake_home / ".gemini" / "config"
            hooks_dir.mkdir(parents=True)
            hooks_file = hooks_dir / "hooks.json"

            env = os.environ.copy()
            env["HOME"] = str(fake_home)

            for bad_content in ("{not valid json", "[]"):
                hooks_file.write_text(bad_content, encoding="utf-8")

                inst = subprocess.run(
                    ["bash", str(repo_copy / "install.sh")],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(inst.returncode, 0)
                self.assertEqual(hooks_file.read_text(encoding="utf-8"), bad_content)

                uninst = subprocess.run(
                    ["bash", str(repo_copy / "uninstall.sh")],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(uninst.returncode, 0)
                self.assertEqual(hooks_file.read_text(encoding="utf-8"), bad_content)

            bad_bytes = b"\xff\xfe\x00\x80"
            hooks_file.write_bytes(bad_bytes)

            inst_bytes = subprocess.run(
                ["bash", str(repo_copy / "install.sh")],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(inst_bytes.returncode, 0)
            self.assertIn("Error:", inst_bytes.stderr)
            self.assertNotIn("Traceback", inst_bytes.stderr)
            self.assertEqual(hooks_file.read_bytes(), bad_bytes)

            uninst_bytes = subprocess.run(
                ["bash", str(repo_copy / "uninstall.sh")],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(uninst_bytes.returncode, 0)
            self.assertIn("Error:", uninst_bytes.stderr)
            self.assertNotIn("Traceback", uninst_bytes.stderr)
            self.assertEqual(hooks_file.read_bytes(), bad_bytes)

    def test_uninstall_removes_only_cleaner_hook_and_handles_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            fake_home.mkdir()
            repo_copy = _copy_repo_for_install(root / "repo")

            env = os.environ.copy()
            env["HOME"] = str(fake_home)

            # Missing hooks.json exits 0 cleanly.
            missing = subprocess.run(
                ["bash", str(repo_copy / "uninstall.sh")],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("Nothing to remove", missing.stdout)

            # Install with an unrelated hook, then uninstall.
            hooks_dir = fake_home / ".gemini" / "config"
            hooks_dir.mkdir(parents=True)
            hooks_file = hooks_dir / "hooks.json"
            hooks_file.write_text(json.dumps({"keep-me": {"enabled": True}}), encoding="utf-8")

            subprocess.run(
                ["bash", str(repo_copy / "install.sh")],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            subprocess.run(
                ["bash", str(repo_copy / "uninstall.sh")],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )

            after = json.loads(hooks_file.read_text(encoding="utf-8"))
            self.assertEqual(after, {"keep-me": {"enabled": True}})


if __name__ == "__main__":
    unittest.main()
