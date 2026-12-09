"""Opaque-box end-to-end tests for antigravity-ss-cleaner across Tiers 1 to 4."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote, unquote

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
RUNNER_PATH = REPO_ROOT / "src" / "hook_runner.py"
INSTALL_SCRIPT = REPO_ROOT / "install.sh"
UNINSTALL_SCRIPT = REPO_ROOT / "uninstall.sh"


def make_structured_image(
    path: Path,
    size: tuple[int, int],
    seed: int,
    image_format: str = "PNG",
) -> None:
    """Create a realistic structured image with clear contrast and distinct patterns."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, (18 + (seed * 17) % 60, 28 + (seed * 11) % 60, 46))
    draw = ImageDraw.Draw(img)
    width, height = size

    step = max(1, width // 14)
    for idx, x in enumerate(range(0, width, step)):
        color = (
            (x * 5 + seed * 53 + idx * 19) % 255,
            (x * 9 + seed * 29 + idx * 31) % 255,
            (255 - seed * 37 - idx * 13) % 255,
        )
        y0 = (idx * 23 + seed * 17) % max(1, height // 2)
        y1 = min(height - 1, y0 + height // 3 + (idx * 7) % max(1, height // 4))
        draw.rectangle([x, y0, min(width - 1, x + step - 2), y1], fill=color)

    draw.ellipse(
        [width // 6, height // 6, width // 2, height // 2],
        fill=(230 - (seed * 23) % 120, 70 + (seed * 31) % 150, 180),
    )
    draw.line(
        [0, height - 1, width - 1, (seed * 41) % height],
        fill=(245, 245, 245),
        width=max(2, width // 200),
    )
    img.save(path, format=image_format)


def make_solid_image(
    path: Path,
    size: tuple[int, int],
    color: tuple[int, int, int],
    image_format: str = "PNG",
) -> None:
    """Create a uniform single-color image."""
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, format=image_format)


def write_transcript(path: Path, records: list[dict[str, object]]) -> None:
    """Write JSONL transcript records to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(item) for item in records]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def user_image_record(uri: str, mime_type: str = "image/png") -> dict[str, object]:
    """Build a USER_INPUT transcript record with one media attachment."""
    return {
        "type": "USER_INPUT",
        "source": "USER_EXPLICIT",
        "media": [{"mime_type": mime_type, "uri": uri}],
    }


class IsolatedWorkspace:
    """Manage a temporary HOME and XDG layout so real user files are never touched."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.screenshots_dir = self.home / "Pictures" / "Screenshots"
        self.desktop_dir = self.home / "Desktop"
        self.config_dir = self.home / ".config" / "antigravity-ss-cleaner"
        self.config_path = self.config_dir / "config.json"
        self.cache_dir = self.home / ".cache" / "antigravity-ss-cleaner"
        self.state_path = self.cache_dir / "processed_media.json"
        self.log_path = self.cache_dir / "cleaner.log"
        self.trash_files_dir = self.home / ".local" / "share" / "Trash" / "files"
        self.trash_info_dir = self.home / ".local" / "share" / "Trash" / "info"
        self.hooks_file = self.home / ".gemini" / "config" / "hooks.json"
        self.uploaded_dir = self.home / ".gemini" / "antigravity" / "brain" / "session-1"

        for directory in (
            self.home,
            self.screenshots_dir,
            self.desktop_dir,
            self.config_dir,
            self.uploaded_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

        self.env = os.environ.copy()
        self.env["HOME"] = str(self.home)
        self.env["XDG_CONFIG_HOME"] = str(self.home / ".config")
        self.env["XDG_CACHE_HOME"] = str(self.home / ".cache")
        self.env["XDG_DATA_HOME"] = str(self.home / ".local" / "share")

    def write_config(self, config_data: object) -> None:
        """Write config.json as valid JSON or raw text if a string is provided."""
        self.config_dir.mkdir(parents=True, exist_ok=True)
        if isinstance(config_data, str):
            self.config_path.write_text(config_data, encoding="utf-8")
        else:
            self.config_path.write_text(
                json.dumps(config_data, indent=2),
                encoding="utf-8",
            )

    def run_hook(
        self,
        stdin_text: str,
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run src/hook_runner.py as a CLI subprocess in the isolated environment."""
        return subprocess.run(
            [sys.executable, str(RUNNER_PATH)],
            input=stdin_text,
            env=self.env,
            cwd=str(cwd or self.root),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    def run_hook_json(
        self,
        payload: dict[str, object],
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Serialize payload to JSON and run src/hook_runner.py."""
        return self.run_hook(json.dumps(payload), cwd=cwd)

    def run_install(self) -> subprocess.CompletedProcess[str]:
        """Run install.sh against the isolated HOME."""
        return subprocess.run(
            ["bash", str(INSTALL_SCRIPT)],
            env=self.env,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    def run_uninstall(self) -> subprocess.CompletedProcess[str]:
        """Run uninstall.sh against the isolated HOME."""
        return subprocess.run(
            ["bash", str(UNINSTALL_SCRIPT)],
            env=self.env,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    def cleanup(self) -> None:
        """Restore writable permissions inside the temp workspace before removal."""
        for current_root, dirs, files in os.walk(self.root):
            root_path = Path(current_root)
            try:
                os.chmod(root_path, 0o700)
            except OSError:
                pass
            for name in dirs:
                try:
                    os.chmod(root_path / name, 0o700)
                except OSError:
                    pass
            for name in files:
                file_path = root_path / name
                if not file_path.is_symlink():
                    try:
                        os.chmod(file_path, 0o600)
                    except OSError:
                        pass
        self._tmp.cleanup()


class E2ETestCase(unittest.TestCase):
    """Base test case providing isolated workspace and standard CLI assertions."""

    def make_workspace(self) -> IsolatedWorkspace:
        ws = IsolatedWorkspace()
        self.addCleanup(ws.cleanup)
        return ws

    def assert_allow_decision(self, proc: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(proc.returncode, 0, msg=f"stderr={proc.stderr!r}")
        self.assertEqual(proc.stderr, "", msg=f"unexpected stderr: {proc.stderr!r}")
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, msg=f"stdout={proc.stdout!r}")
        self.assertEqual(json.loads(lines[0]), {"decision": "allow"})


# ---------------------------------------------------------------------------
# Tier 1: Feature Coverage (Happy-Path Opaque-Box CLI Tests)
# ---------------------------------------------------------------------------


class TestTier1Features(E2ETestCase):
    """Tier 1 tests for core product features F1 through F7."""

    def test_exact_sha256_match_trashes_original_and_keeps_upload(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "delete_mode": "trash"})

        orig = ws.screenshots_dir / "exact_shot.png"
        make_structured_image(orig, (800, 600), seed=1)
        uploaded = ws.uploaded_dir / "media_exact.png"
        uploaded.write_bytes(orig.read_bytes())

        transcript = ws.home / "transcript.jsonl"
        write_transcript(transcript, [user_image_record(str(uploaded))])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertFalse(orig.exists())
        self.assertTrue(uploaded.exists())
        self.assertTrue((ws.trash_files_dir / "exact_shot.png").exists())

    def test_resized_dhash_match_trashes_original_and_keeps_upload(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "delete_mode": "trash"})

        orig = ws.screenshots_dir / "resized_shot.png"
        make_structured_image(orig, (1920, 1200), seed=3)
        uploaded = ws.uploaded_dir / "media_resized.png"
        with Image.open(orig) as im:
            im.resize((1024, 640), Image.Resampling.LANCZOS).save(uploaded, format="PNG")

        transcript = ws.home / "transcript.jsonl"
        write_transcript(transcript, [user_image_record(str(uploaded))])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertFalse(orig.exists())
        self.assertTrue(uploaded.exists())
        self.assertTrue((ws.trash_files_dir / "resized_shot.png").exists())

    def test_disabled_config_leaves_matching_screenshot_untouched(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "enabled": False})

        orig = ws.screenshots_dir / "keep_when_disabled.png"
        make_structured_image(orig, (800, 600), seed=2)
        uploaded = ws.uploaded_dir / "up_disabled.png"
        uploaded.write_bytes(orig.read_bytes())

        transcript = ws.home / "transcript.jsonl"
        write_transcript(transcript, [user_image_record(str(uploaded))])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertTrue(orig.exists())
        self.assertFalse((ws.trash_files_dir / "keep_when_disabled.png").exists())

    def test_delete_mode_permanent_unlinks_without_trash_entry(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "delete_mode": "permanent"})

        orig = ws.screenshots_dir / "perm_shot.png"
        make_structured_image(orig, (800, 600), seed=4)
        uploaded = ws.uploaded_dir / "up_perm.png"
        uploaded.write_bytes(orig.read_bytes())

        transcript = ws.home / "transcript.jsonl"
        write_transcript(transcript, [user_image_record(str(uploaded))])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertFalse(orig.exists())
        self.assertTrue(uploaded.exists())
        self.assertFalse((ws.trash_files_dir / "perm_shot.png").exists())

    def test_recursive_true_scans_nested_subdirectories(self) -> None:
        ws = self.make_workspace()
        ws.write_config(
            {
                "watch_dirs": [str(ws.screenshots_dir)],
                "recursive": True,
                "delete_mode": "trash",
            }
        )

        nested_orig = ws.screenshots_dir / "2026" / "12" / "nested_shot.png"
        make_structured_image(nested_orig, (1024, 768), seed=5)
        uploaded = ws.uploaded_dir / "up_nested.png"
        uploaded.write_bytes(nested_orig.read_bytes())

        transcript = ws.home / "transcript.jsonl"
        write_transcript(transcript, [user_image_record(str(uploaded))])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertFalse(nested_orig.exists())
        self.assertTrue((ws.trash_files_dir / "nested_shot.png").exists())

    def test_install_and_uninstall_register_and_remove_global_hook(self) -> None:
        ws = self.make_workspace()
        # Remove pre-created config so install.sh creates default config.json
        ws.config_dir.rmdir()

        inst = ws.run_install()
        self.assertEqual(inst.returncode, 0, msg=f"stderr={inst.stderr!r}")
        self.assertTrue(ws.hooks_file.is_file())
        self.assertTrue(ws.config_path.is_file())

        hooks_data = json.loads(ws.hooks_file.read_text(encoding="utf-8"))
        self.assertIn("antigravity-ss-cleaner", hooks_data)
        entry = hooks_data["antigravity-ss-cleaner"]
        self.assertTrue(entry["enabled"])
        self.assertEqual(len(entry["Stop"]), 1)
        self.assertIn("hook_runner.py", entry["Stop"][0]["command"])

        uninst = ws.run_uninstall()
        self.assertEqual(uninst.returncode, 0, msg=f"stderr={uninst.stderr!r}")
        hooks_after = json.loads(ws.hooks_file.read_text(encoding="utf-8"))
        self.assertNotIn("antigravity-ss-cleaner", hooks_after)

    def test_empty_stdin_empty_transcript_and_missing_transcript_allow(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)]})

        empty_transcript = ws.home / "empty.jsonl"
        empty_transcript.write_text("", encoding="utf-8")
        missing_transcript = ws.home / "does_not_exist.jsonl"

        for stdin_value in (
            "",
            json.dumps({"transcriptPath": ""}),
            json.dumps({"transcriptPath": str(empty_transcript)}),
            json.dumps({"transcriptPath": str(missing_transcript)}),
        ):
            proc = ws.run_hook(stdin_value)
            self.assert_allow_decision(proc)


# ---------------------------------------------------------------------------
# Tier 2: Boundary & Corner Cases
# ---------------------------------------------------------------------------


class TestTier2BoundaryAndSecurity(E2ETestCase):
    """Tier 2 boundary, malformed input, symlink, encoding, and permission cases."""

    def test_blank_and_relative_watch_dirs_do_not_scan_cwd(self) -> None:
        ws = self.make_workspace()
        cwd_dir = ws.root / "working_dir"
        cwd_dir.mkdir()
        ws.write_config({"watch_dirs": ["", "   ", "relative_subdir"], "delete_mode": "permanent"})

        cwd_shot = cwd_dir / "cwd_shot.png"
        make_structured_image(cwd_shot, (800, 600), seed=6)
        uploaded = ws.uploaded_dir / "up_cwd.png"
        uploaded.write_bytes(cwd_shot.read_bytes())

        transcript = ws.home / "transcript.jsonl"
        write_transcript(transcript, [user_image_record(str(uploaded))])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)}, cwd=cwd_dir)
        self.assert_allow_decision(proc)
        self.assertTrue(cwd_shot.exists())

    def test_string_false_enabled_disables_cleanup(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "enabled": "false"})

        orig = ws.screenshots_dir / "string_false.png"
        make_structured_image(orig, (800, 600), seed=7)
        uploaded = ws.uploaded_dir / "up_str_false.png"
        uploaded.write_bytes(orig.read_bytes())

        transcript = ws.home / "transcript.jsonl"
        write_transcript(transcript, [user_image_record(str(uploaded))])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertTrue(orig.exists())

    def test_malformed_and_non_dict_config_fail_closed(self) -> None:
        for bad_config in ("{broken json", '["list", "not", "dict"]'):
            ws = self.make_workspace()
            ws.write_config(bad_config)

            orig = ws.screenshots_dir / "default_dir_shot.png"
            make_structured_image(orig, (800, 600), seed=8)
            uploaded = ws.uploaded_dir / "up_bad_cfg.png"
            uploaded.write_bytes(orig.read_bytes())

            transcript = ws.home / "transcript.jsonl"
            write_transcript(transcript, [user_image_record(str(uploaded))])

            proc = ws.run_hook_json({"transcriptPath": str(transcript)})
            self.assert_allow_decision(proc)
            self.assertTrue(orig.exists())

    def test_solid_black_and_solid_white_do_not_false_match(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "delete_mode": "permanent"})

        black_same_size = ws.screenshots_dir / "solid_black.png"
        make_solid_image(black_same_size, (800, 600), (0, 0, 0))
        black_diff_size = ws.screenshots_dir / "solid_black_large.png"
        make_solid_image(black_diff_size, (1920, 1200), (0, 0, 0))

        white_uploaded = ws.uploaded_dir / "solid_white.png"
        make_solid_image(white_uploaded, (800, 600), (255, 255, 255))
        black_resized_uploaded = ws.uploaded_dir / "solid_black_small.png"
        make_solid_image(black_resized_uploaded, (1024, 640), (0, 0, 0))

        transcript = ws.home / "transcript.jsonl"
        write_transcript(
            transcript,
            [
                user_image_record(str(white_uploaded)),
                user_image_record(str(black_resized_uploaded)),
            ],
        )

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertTrue(black_same_size.exists())
        self.assertTrue(black_diff_size.exists())

    def test_symlinks_in_watch_dir_uploaded_media_and_transcript_are_rejected(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "delete_mode": "permanent"})

        outside_dir = ws.root / "outside_secret"
        outside_dir.mkdir()
        outside_target = outside_dir / "important.png"
        make_structured_image(outside_target, (800, 600), seed=9)

        # Case A: symlink inside watch_dir pointing outside
        watch_link = ws.screenshots_dir / "link_to_outside.png"
        watch_link.symlink_to(outside_target)
        up_a = ws.uploaded_dir / "up_a.png"
        up_a.write_bytes(outside_target.read_bytes())

        # Case B: symlink as uploaded image in transcript
        real_orig_b = ws.screenshots_dir / "real_b.png"
        make_structured_image(real_orig_b, (800, 600), seed=10)
        real_up_b = ws.uploaded_dir / "real_up_b.png"
        real_up_b.write_bytes(real_orig_b.read_bytes())
        link_up_b = ws.uploaded_dir / "link_up_b.png"
        link_up_b.symlink_to(real_up_b)

        transcript = ws.home / "transcript.jsonl"
        write_transcript(
            transcript,
            [
                user_image_record(str(up_a)),
                user_image_record(str(link_up_b)),
            ],
        )

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertTrue(outside_target.exists())
        self.assertTrue(watch_link.is_symlink())
        self.assertTrue(real_orig_b.exists())

        # Case C: transcriptPath itself is a symlink
        real_orig_c = ws.screenshots_dir / "real_c.png"
        make_structured_image(real_orig_c, (800, 600), seed=11)
        up_c = ws.uploaded_dir / "up_c.png"
        up_c.write_bytes(real_orig_c.read_bytes())
        real_transcript = ws.home / "real_transcript.jsonl"
        write_transcript(real_transcript, [user_image_record(str(up_c))])
        link_transcript = ws.home / "link_transcript.jsonl"
        link_transcript.symlink_to(real_transcript)

        proc_c = ws.run_hook_json({"transcriptPath": str(link_transcript)})
        self.assert_allow_decision(proc_c)
        self.assertTrue(real_orig_c.exists())

    def test_percent_encoded_local_file_uri_and_localhost_uri_are_cleaned(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "delete_mode": "permanent"})

        orig_1 = ws.screenshots_dir / "space_shot.png"
        make_structured_image(orig_1, (800, 600), seed=12)
        up_1 = ws.uploaded_dir / "My Uploads" / "shot 01 (copy).png"
        up_1.parent.mkdir(parents=True, exist_ok=True)
        up_1.write_bytes(orig_1.read_bytes())

        orig_2 = ws.screenshots_dir / "localhost_shot.png"
        make_structured_image(orig_2, (800, 600), seed=13)
        up_2 = ws.uploaded_dir / "My Uploads" / "shot 02.png"
        up_2.write_bytes(orig_2.read_bytes())

        uri_1 = "file://" + quote(str(up_1))
        uri_2 = "file://localhost" + quote(str(up_2))
        transcript = ws.home / "transcript.jsonl"
        write_transcript(
            transcript,
            [
                user_image_record(uri_1),
                user_image_record(uri_2),
            ],
        )

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertFalse(orig_1.exists())
        self.assertFalse(orig_2.exists())

    def test_remote_file_uri_host_is_rejected(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "delete_mode": "permanent"})

        orig = ws.screenshots_dir / "remote_guard.png"
        make_structured_image(orig, (800, 600), seed=14)
        uploaded = ws.uploaded_dir / "remote_up.png"
        uploaded.write_bytes(orig.read_bytes())

        remote_uri = "file://remote-server.example" + quote(str(uploaded))
        transcript = ws.home / "transcript.jsonl"
        write_transcript(transcript, [user_image_record(remote_uri)])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertTrue(orig.exists())

    def test_corrupt_and_unreadable_images_do_not_block_valid_cleanup(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "delete_mode": "permanent"})

        corrupt_watch = ws.screenshots_dir / "corrupt.png"
        corrupt_watch.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRbroken_bytes")

        unreadable_watch = ws.screenshots_dir / "unreadable.png"
        make_structured_image(unreadable_watch, (800, 600), seed=15)
        os.chmod(unreadable_watch, 0o000)

        valid_watch = ws.screenshots_dir / "valid_after_errors.png"
        make_structured_image(valid_watch, (800, 600), seed=16)
        valid_up = ws.uploaded_dir / "valid_up.png"
        valid_up.write_bytes(valid_watch.read_bytes())

        corrupt_up = ws.uploaded_dir / "corrupt_up.png"
        corrupt_up.write_bytes(b"\x89PNG\r\n\x1a\nnot_a_real_image")

        transcript = ws.home / "transcript.jsonl"
        write_transcript(
            transcript,
            [
                user_image_record(str(corrupt_up)),
                user_image_record(str(valid_up)),
            ],
        )

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertTrue(corrupt_watch.exists())
        self.assertTrue(unreadable_watch.exists())
        self.assertFalse(valid_watch.exists())

    def test_read_only_cache_dir_still_emits_allow_json(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "delete_mode": "permanent"})
        ws.cache_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(ws.cache_dir, 0o500)

        orig = ws.screenshots_dir / "ro_cache_shot.png"
        make_structured_image(orig, (800, 600), seed=17)
        uploaded = ws.uploaded_dir / "ro_cache_up.png"
        uploaded.write_bytes(orig.read_bytes())

        transcript = ws.home / "transcript.jsonl"
        write_transcript(transcript, [user_image_record(str(uploaded))])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertFalse(orig.exists())

    def test_log_injection_newlines_are_escaped_in_cleaner_log(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "delete_mode": "permanent"})

        injected_name = "shot\n2099-01-01 00:00:00,000 [ERROR] FAKE_LOG_ENTRY.png"
        orig = ws.screenshots_dir / injected_name
        make_structured_image(orig, (800, 600), seed=18)
        uploaded = ws.uploaded_dir / "up\nFAKE_UPLOAD.png"
        uploaded.write_bytes(orig.read_bytes())

        transcript = ws.home / "transcript.jsonl"
        write_transcript(transcript, [user_image_record(str(uploaded))])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertFalse(orig.exists())
        self.assertTrue(ws.log_path.is_file())

        log_lines = [
            line for line in ws.log_path.read_text(encoding="utf-8").splitlines() if line.strip()
        ]
        self.assertGreaterEqual(len(log_lines), 1)
        log_line_pattern = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} \[[A-Z]+\] ")
        for line in log_lines:
            self.assertRegex(line, log_line_pattern)
            self.assertFalse(line.startswith("2099-01-01"))


# ---------------------------------------------------------------------------
# Tier 3: Cross-Feature Combinations
# ---------------------------------------------------------------------------


class TestTier3CrossFeatureCombinations(E2ETestCase):
    """Tier 3 pairwise and multi-feature integration tests."""

    def test_recursive_percent_encoded_uri_and_resized_dhash_together(self) -> None:
        ws = self.make_workspace()
        ws.write_config(
            {
                "watch_dirs": [str(ws.screenshots_dir)],
                "recursive": True,
                "delete_mode": "trash",
            }
        )

        orig = ws.screenshots_dir / "2026" / "December" / "nested shot (1).png"
        make_structured_image(orig, (1920, 1200), seed=21)
        uploaded = ws.uploaded_dir / "folder with spaces" / "upload shot #1.png"
        uploaded.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(orig) as im:
            im.resize((1024, 640), Image.Resampling.LANCZOS).save(uploaded, format="PNG")

        transcript = ws.home / "transcript.jsonl"
        write_transcript(transcript, [user_image_record("file://" + quote(str(uploaded)))])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertFalse(orig.exists())
        self.assertTrue((ws.trash_files_dir / "nested shot (1).png").exists())

    def test_deduplication_across_runs_retries_only_failed_removals(self) -> None:
        ws = self.make_workspace()
        ro_watch = ws.home / "WatchReadOnly"
        rw_watch = ws.home / "WatchWritable"
        ro_watch.mkdir()
        rw_watch.mkdir()

        ws.write_config(
            {
                "watch_dirs": [str(ro_watch), str(rw_watch)],
                "delete_mode": "trash",
            }
        )

        orig_fail = ro_watch / "fail_first.png"
        make_structured_image(orig_fail, (800, 600), seed=22)
        up_fail = ws.uploaded_dir / "up_fail.png"
        up_fail.write_bytes(orig_fail.read_bytes())

        orig_ok = rw_watch / "ok_first.png"
        make_structured_image(orig_ok, (800, 600), seed=23)
        up_ok = ws.uploaded_dir / "up_ok.png"
        up_ok.write_bytes(orig_ok.read_bytes())

        transcript = ws.home / "transcript.jsonl"
        write_transcript(
            transcript,
            [
                user_image_record(str(up_fail)),
                user_image_record(str(up_ok)),
            ],
        )

        # Make ro_watch non-writable so removal of orig_fail fails on run 1
        os.chmod(ro_watch, 0o500)
        proc1 = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc1)
        self.assertTrue(orig_fail.exists())
        self.assertFalse(orig_ok.exists())

        # Restore write permission and place a copy of orig_ok to verify dedup skip
        os.chmod(ro_watch, 0o700)
        duplicate_ok = rw_watch / "ok_second_copy.png"
        duplicate_ok.write_bytes(up_ok.read_bytes())

        proc2 = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc2)
        self.assertFalse(orig_fail.exists())
        self.assertTrue(duplicate_ok.exists())

    def test_install_preserves_custom_config_and_installed_command_executes(self) -> None:
        ws = self.make_workspace()
        ws.write_config(
            {
                "watch_dirs": [str(ws.desktop_dir)],
                "delete_mode": "permanent",
                "enabled": True,
            }
        )

        inst1 = ws.run_install()
        self.assertEqual(inst1.returncode, 0, msg=f"stderr={inst1.stderr!r}")
        inst2 = ws.run_install()
        self.assertEqual(inst2.returncode, 0, msg=f"stderr={inst2.stderr!r}")

        # Existing custom config must remain unchanged after install.sh
        saved_cfg = json.loads(ws.config_path.read_text(encoding="utf-8"))
        self.assertEqual(saved_cfg["watch_dirs"], [str(ws.desktop_dir)])
        self.assertEqual(saved_cfg["delete_mode"], "permanent")

        orig = ws.desktop_dir / "desktop_shot.png"
        make_structured_image(orig, (800, 600), seed=24)
        uploaded = ws.uploaded_dir / "up_desktop.png"
        uploaded.write_bytes(orig.read_bytes())

        transcript = ws.home / "transcript.jsonl"
        write_transcript(transcript, [user_image_record(str(uploaded))])

        hooks_data = json.loads(ws.hooks_file.read_text(encoding="utf-8"))
        command_str = hooks_data["antigravity-ss-cleaner"]["Stop"][0]["command"]
        cmd_parts = shlex.split(command_str)

        proc = subprocess.run(
            cmd_parts,
            input=json.dumps({"transcriptPath": str(transcript)}),
            env=ws.env,
            cwd=str(ws.root),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assert_allow_decision(proc)
        self.assertFalse(orig.exists())

    def test_supported_extensions_and_transcript_entry_types_with_permanent_delete(self) -> None:
        ws = self.make_workspace()
        ws.write_config(
            {
                "watch_dirs": [str(ws.screenshots_dir)],
                "delete_mode": "permanent",
                "supported_extensions": [".png"],
            }
        )

        orig_png = ws.screenshots_dir / "match_png.png"
        make_structured_image(orig_png, (800, 600), seed=25, image_format="PNG")
        up_png = ws.uploaded_dir / "up_png.png"
        up_png.write_bytes(orig_png.read_bytes())

        orig_jpg = ws.screenshots_dir / "skip_jpg.jpg"
        make_structured_image(orig_jpg, (800, 600), seed=26, image_format="JPEG")
        up_jpg = ws.uploaded_dir / "up_jpg.jpg"
        up_jpg.write_bytes(orig_jpg.read_bytes())

        orig_model = ws.screenshots_dir / "skip_model_response.png"
        make_structured_image(orig_model, (800, 600), seed=27, image_format="PNG")
        up_model = ws.uploaded_dir / "up_model.png"
        up_model.write_bytes(orig_model.read_bytes())

        transcript = ws.home / "transcript.jsonl"
        write_transcript(
            transcript,
            [
                {
                    "type": "MODEL_RESPONSE",
                    "media": [{"mime_type": "image/png", "uri": str(up_model)}],
                },
                {
                    "type": "USER_INPUT",
                    "media": [
                        {"mime_type": "text/plain", "uri": str(orig_model)},
                        {"mime_type": "image/jpeg", "uri": str(up_jpg)},
                        {"mime_type": "image/png", "uri": str(up_png)},
                    ],
                },
            ],
        )

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertFalse(orig_png.exists())
        self.assertTrue(orig_jpg.exists())
        self.assertTrue(orig_model.exists())


# ---------------------------------------------------------------------------
# Tier 4: Real-World Application Scenarios
# ---------------------------------------------------------------------------


class TestTier4RealWorldScenarios(E2ETestCase):
    """Tier 4 end-to-end user workflow scenarios."""

    def test_scenario_1_multi_turn_session_with_multiple_screenshots(self) -> None:
        ws = self.make_workspace()
        ws.write_config(
            {
                "watch_dirs": [str(ws.screenshots_dir), str(ws.desktop_dir)],
                "delete_mode": "trash",
            }
        )

        # Turn 1: user sends one resized screenshot
        ss1 = ws.screenshots_dir / "Screenshot_turn1.png"
        make_structured_image(ss1, (1920, 1080), seed=31)
        up1 = ws.uploaded_dir / "turn1_media.png"
        with Image.open(ss1) as im:
            im.resize((1024, 576), Image.Resampling.LANCZOS).save(up1, format="PNG")

        transcript = ws.home / "session.jsonl"
        write_transcript(transcript, [user_image_record(str(up1))])

        proc1 = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc1)
        self.assertFalse(ss1.exists())
        self.assertTrue(up1.exists())

        # Turn 2: user appends two more screenshots (exact PNG + resized WEBP)
        ss2 = ws.desktop_dir / "Screenshot_turn2_exact.png"
        make_structured_image(ss2, (1280, 720), seed=32)
        up2 = ws.uploaded_dir / "turn2_exact.png"
        up2.write_bytes(ss2.read_bytes())

        ss3 = ws.screenshots_dir / "Screenshot_turn2_webp.webp"
        make_structured_image(ss3, (1600, 900), seed=33, image_format="WEBP")
        up3 = ws.uploaded_dir / "turn2_webp.webp"
        with Image.open(ss3) as im:
            im.resize((1024, 576), Image.Resampling.LANCZOS).save(up3, format="WEBP")

        write_transcript(
            transcript,
            [
                user_image_record(str(up1)),
                user_image_record(str(up2)),
                user_image_record(str(up3), mime_type="image/webp"),
            ],
        )

        proc2 = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc2)
        self.assertFalse(ss2.exists())
        self.assertFalse(ss3.exists())
        self.assertTrue(up2.exists())
        self.assertTrue(up3.exists())

        state_entries = json.loads(ws.state_path.read_text(encoding="utf-8"))
        self.assertEqual(len(state_entries), 3)

    def test_scenario_2_unrelated_wallpapers_photos_and_notes_preserved(self) -> None:
        ws = self.make_workspace()
        ws.write_config(
            {
                "watch_dirs": [str(ws.screenshots_dir), str(ws.desktop_dir)],
                "delete_mode": "trash",
            }
        )

        sent_shot = ws.screenshots_dir / "bug_report.png"
        make_structured_image(sent_shot, (1920, 1200), seed=41)
        sent_up = ws.uploaded_dir / "bug_report_up.png"
        with Image.open(sent_shot) as im:
            im.resize((1024, 640), Image.Resampling.LANCZOS).save(sent_up, format="PNG")

        other_ui_1 = ws.screenshots_dir / "other_ui_1.png"
        make_structured_image(other_ui_1, (1920, 1200), seed=42)
        other_ui_2 = ws.screenshots_dir / "other_ui_2.png"
        make_structured_image(other_ui_2, (1920, 1200), seed=43)
        family_photo = ws.desktop_dir / "vacation.jpg"
        make_structured_image(family_photo, (1200, 1600), seed=44, image_format="JPEG")
        wallpaper = ws.desktop_dir / "dark_wallpaper.png"
        make_solid_image(wallpaper, (1920, 1200), (15, 18, 24))
        notes = ws.desktop_dir / "todo.txt"
        notes.write_text("Buy milk\n", encoding="utf-8")

        transcript = ws.home / "session.jsonl"
        write_transcript(transcript, [user_image_record(str(sent_up))])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertFalse(sent_shot.exists())
        self.assertTrue(other_ui_1.exists())
        self.assertTrue(other_ui_2.exists())
        self.assertTrue(family_photo.exists())
        self.assertTrue(wallpaper.exists())
        self.assertTrue(notes.exists())

    def test_scenario_3_internal_uploaded_copy_always_preserved(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "delete_mode": "permanent"})

        orig = ws.screenshots_dir / "captured.png"
        make_structured_image(orig, (1440, 900), seed=51)
        orig_bytes = orig.read_bytes()

        internal_copy = ws.uploaded_dir / "antigravity_internal_copy.png"
        internal_copy.write_bytes(orig_bytes)

        transcript = ws.home / "session.jsonl"
        write_transcript(transcript, [user_image_record(str(internal_copy))])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertFalse(orig.exists())
        self.assertTrue(internal_copy.is_file())
        self.assertEqual(internal_copy.read_bytes(), orig_bytes)

    def test_scenario_4_trash_recovery_creates_valid_trashinfo(self) -> None:
        ws = self.make_workspace()
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "delete_mode": "trash"})

        filename = "Screenshot 2026-12-09 (1).png"
        orig = ws.screenshots_dir / filename
        make_structured_image(orig, (1000, 750), seed=61)
        orig_bytes = orig.read_bytes()

        uploaded = ws.uploaded_dir / "uploaded_recovery.png"
        uploaded.write_bytes(orig_bytes)

        transcript = ws.home / "session.jsonl"
        write_transcript(transcript, [user_image_record(str(uploaded))])

        proc = ws.run_hook_json({"transcriptPath": str(transcript)})
        self.assert_allow_decision(proc)
        self.assertFalse(orig.exists())

        trashed_file = ws.trash_files_dir / filename
        trash_info = ws.trash_info_dir / f"{filename}.trashinfo"
        self.assertTrue(trashed_file.is_file())
        self.assertEqual(trashed_file.read_bytes(), orig_bytes)
        self.assertTrue(trash_info.is_file())

        info_text = trash_info.read_text(encoding="utf-8")
        self.assertIn("[Trash Info]", info_text)
        path_match = re.search(r"^Path=(.+)$", info_text, flags=re.MULTILINE)
        date_match = re.search(
            r"^DeletionDate=(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})$",
            info_text,
            flags=re.MULTILINE,
        )
        self.assertIsNotNone(path_match)
        self.assertIsNotNone(date_match)
        assert path_match is not None
        self.assertEqual(unquote(path_match.group(1)), str(orig.resolve()))

    def test_scenario_5_install_session_and_uninstall_preserve_user_hooks(self) -> None:
        ws = self.make_workspace()
        ws.hooks_file.parent.mkdir(parents=True, exist_ok=True)
        existing_hooks = {
            "my-custom-hook": {
                "enabled": True,
                "Stop": [{"type": "command", "command": "echo ok", "timeout": 5}],
            }
        }
        ws.hooks_file.write_text(json.dumps(existing_hooks, indent=2), encoding="utf-8")
        ws.write_config({"watch_dirs": [str(ws.screenshots_dir)], "delete_mode": "trash"})

        inst = ws.run_install()
        self.assertEqual(inst.returncode, 0, msg=f"stderr={inst.stderr!r}")

        hooks_after_install = json.loads(ws.hooks_file.read_text(encoding="utf-8"))
        self.assertIn("my-custom-hook", hooks_after_install)
        self.assertIn("antigravity-ss-cleaner", hooks_after_install)

        # Execute the registered hook command in a real session
        orig = ws.screenshots_dir / "session_shot.png"
        make_structured_image(orig, (800, 600), seed=71)
        uploaded = ws.uploaded_dir / "session_up.png"
        uploaded.write_bytes(orig.read_bytes())
        transcript = ws.home / "session.jsonl"
        write_transcript(transcript, [user_image_record(str(uploaded))])

        cmd_parts = shlex.split(hooks_after_install["antigravity-ss-cleaner"]["Stop"][0]["command"])
        proc = subprocess.run(
            cmd_parts,
            input=json.dumps({"transcriptPath": str(transcript)}),
            env=ws.env,
            cwd=str(ws.root),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assert_allow_decision(proc)
        self.assertFalse(orig.exists())

        # Uninstall removes only antigravity-ss-cleaner and keeps user hook + config
        uninst1 = ws.run_uninstall()
        self.assertEqual(uninst1.returncode, 0, msg=f"stderr={uninst1.stderr!r}")
        uninst2 = ws.run_uninstall()
        self.assertEqual(uninst2.returncode, 0, msg=f"stderr={uninst2.stderr!r}")

        hooks_after_uninstall = json.loads(ws.hooks_file.read_text(encoding="utf-8"))
        self.assertNotIn("antigravity-ss-cleaner", hooks_after_uninstall)
        self.assertEqual(hooks_after_uninstall["my-custom-hook"], existing_hooks["my-custom-hook"])
        self.assertTrue(ws.config_path.is_file())


if __name__ == "__main__":
    unittest.main()
