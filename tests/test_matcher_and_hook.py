"""Unit and regression tests for matcher, trash, and hook cleanup."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from src import matcher
from src.config import CleanerConfig
from src.hook_runner import run_cleanup
from src.matcher import compute_dhash, find_matching_screenshots, read_image_dimensions
from src.state import ProcessedState
from src.trash import _move_to_freedesktop_trash, _safe_which, remove_file


def _make_distinct_image(path: Path, size: tuple[int, int], seed: int) -> None:
    """Create a test image with clear colors and shapes."""
    img = Image.new("RGB", size, (20 + seed * 15, 30, 50))
    draw = ImageDraw.Draw(img)
    w, h = size
    for i in range(0, w, max(1, w // 12)):
        color = ((i * 3 + seed * 47) % 255, (i * 7 + seed * 19) % 255, (255 - seed * 31) % 255)
        y0, y1 = sorted([(i * seed) % h, min(h - 1, h // 2 + (i % max(1, h // 2)))])
        draw.rectangle([i, y0, min(w - 1, i + w // 10), y1], fill=color)
    draw.ellipse([w // 6, h // 6, w // 2, h // 2], fill=(240 - seed * 20, 80 + seed * 25, 190))
    img.save(path, format="PNG")


class TestScreenshotCleaner(unittest.TestCase):
    def test_exact_and_resized_matching_ignores_unrelated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            watch_dir = root / "Screenshots"
            uploaded_dir = root / "uploaded"
            watch_dir.mkdir()
            uploaded_dir.mkdir()

            orig_exact = watch_dir / "ss_exact.png"
            _make_distinct_image(orig_exact, (800, 600), seed=1)
            up_exact = uploaded_dir / "media_exact.png"
            up_exact.write_bytes(orig_exact.read_bytes())

            orig_hi = watch_dir / "ss_resized.png"
            _make_distinct_image(orig_hi, (1920, 1200), seed=3)
            up_resized = uploaded_dir / "media_resized.png"
            with Image.open(orig_hi) as im:
                im.resize((1024, 640), Image.Resampling.LANCZOS).save(up_resized, format="PNG")

            unrelated = watch_dir / "ss_keep.png"
            _make_distinct_image(unrelated, (1920, 1200), seed=7)

            cfg = CleanerConfig(watch_dirs=[watch_dir], delete_mode="trash")
            matches = find_matching_screenshots([up_exact, up_resized], cfg)

            matched_names = {m.matched_path.name: m.match_type for m in matches}
            self.assertEqual(matched_names.get("ss_exact.png"), "sha256")
            self.assertEqual(matched_names.get("ss_resized.png"), "dhash")
            self.assertNotIn("ss_keep.png", matched_names)

    def test_run_cleanup_trashes_only_sent_screenshots_and_deduplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            watch_dir = root / "Screenshots"
            uploaded_dir = root / "uploaded"
            watch_dir.mkdir()
            uploaded_dir.mkdir()

            sent_orig = watch_dir / "sent.png"
            _make_distinct_image(sent_orig, (1600, 1000), seed=2)
            sent_uploaded = uploaded_dir / "media_1.png"
            with Image.open(sent_orig) as im:
                im.resize((1024, 640), Image.Resampling.LANCZOS).save(sent_uploaded, format="PNG")

            keep_orig = watch_dir / "keep.png"
            _make_distinct_image(keep_orig, (1600, 1000), seed=9)

            transcript = root / "transcript.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "USER_INPUT",
                        "source": "USER_EXPLICIT",
                        "media": [{"mime_type": "image/png", "uri": str(sent_uploaded)}],
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            cfg = CleanerConfig(watch_dirs=[watch_dir], delete_mode="trash")
            state = ProcessedState(state_path=root / "state.json")

            trashed_files: list[Path] = []

            def fake_remove(path: Path, delete_mode: str = "trash") -> tuple[bool, str]:
                self.assertEqual(delete_mode, "trash")
                trashed_files.append(path)
                path.unlink()
                return True, "mock-trash"

            with patch("src.hook_runner.remove_file", side_effect=fake_remove):
                removed = run_cleanup({"transcriptPath": str(transcript)}, config=cfg, state=state)
                self.assertEqual(len(removed), 1)
                self.assertEqual(trashed_files, [sent_orig.resolve()])
                self.assertTrue(keep_orig.exists())
                # Antigravity's uploaded copy is never deleted.
                self.assertTrue(sent_uploaded.exists())

                # A second run skips images that were already checked.
                removed_again = run_cleanup({"transcriptPath": str(transcript)}, config=cfg, state=state)
                self.assertEqual(removed_again, [])

    def test_hook_cli_returns_allow_json(self) -> None:
        runner = Path(__file__).resolve().parent.parent / "src" / "hook_runner.py"
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["HOME"] = tmp
            proc = subprocess.run(
                [sys.executable, str(runner)],
                input=json.dumps({"transcriptPath": "/nonexistent/transcript.jsonl"}),
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            output = json.loads(proc.stdout.strip())
            self.assertEqual(output, {"decision": "allow"})

    def test_flat_images_do_not_false_match_via_dhash(self) -> None:
        """FINDING-01: solid black vs solid white must not match via dHash; exact copy matches via SHA-256."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            watch_dir = root / "Screenshots"
            uploaded_dir = root / "uploaded"
            watch_dir.mkdir()
            uploaded_dir.mkdir()

            black_watch = watch_dir / "black.png"
            white_uploaded = uploaded_dir / "white.png"
            Image.new("RGB", (1920, 1080), (0, 0, 0)).save(black_watch, format="PNG")
            Image.new("RGB", (1920, 1080), (255, 255, 255)).save(white_uploaded, format="PNG")

            _, _, black_dhash = compute_dhash(black_watch)
            _, _, white_dhash = compute_dhash(white_uploaded)
            self.assertIsNone(black_dhash)
            self.assertIsNone(white_dhash)

            cfg = CleanerConfig(watch_dirs=[watch_dir], delete_mode="trash")
            self.assertEqual(find_matching_screenshots([white_uploaded], cfg), [])

            # Pure monotonic horizontal gradient also has zero entropy in dHash.
            grad = Image.new("L", (256, 128))
            grad.putdata([x for _ in range(128) for x in range(256)])
            grad_path = watch_dir / "gradient.png"
            grad.save(grad_path, format="PNG")
            _, _, grad_dhash = compute_dhash(grad_path)
            self.assertIsNone(grad_dhash)

            # Exact identical solid image still matches via Stage 1 SHA-256.
            black_uploaded = uploaded_dir / "black_exact.png"
            black_uploaded.write_bytes(black_watch.read_bytes())
            exact_matches = find_matching_screenshots([black_uploaded], cfg)
            self.assertEqual(len(exact_matches), 1)
            self.assertEqual(exact_matches[0].match_type, "sha256")
            self.assertEqual(exact_matches[0].matched_path.name, "black.png")

    def test_corrupt_decompression_bomb_and_oversized_images_do_not_crash(self) -> None:
        """FINDING-02: corrupt bytes, DecompressionBombError, and oversized files are skipped safely."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            watch_dir = root / "Screenshots"
            uploaded_dir = root / "uploaded"
            watch_dir.mkdir()
            uploaded_dir.mkdir()

            corrupt_watch = watch_dir / "corrupt.png"
            corrupt_watch.write_bytes(b"not a real png image")
            corrupt_uploaded = uploaded_dir / "corrupt_up.png"
            corrupt_uploaded.write_bytes(b"different corrupt bytes")

            valid_watch = watch_dir / "valid.png"
            _make_distinct_image(valid_watch, (160, 120), seed=4)
            valid_uploaded = uploaded_dir / "valid_resized.png"
            with Image.open(valid_watch) as im:
                im.resize((80, 60), Image.Resampling.LANCZOS).save(valid_uploaded, format="PNG")

            self.assertEqual(compute_dhash(corrupt_watch), (None, None, None))
            self.assertEqual(read_image_dimensions(corrupt_watch), (None, None))

            cfg = CleanerConfig(watch_dirs=[watch_dir], delete_mode="trash")
            matches = find_matching_screenshots([corrupt_uploaded, valid_uploaded], cfg)
            self.assertEqual([m.matched_path.name for m in matches], ["valid.png"])

            # Simulate DecompressionBombError on a 400x400 image with MAX_IMAGE_PIXELS=50000.
            bomb_watch = watch_dir / "bomb.png"
            _make_distinct_image(bomb_watch, (400, 400), seed=5)
            bomb_uploaded = uploaded_dir / "bomb_up.png"
            _make_distinct_image(bomb_uploaded, (360, 360), seed=8)

            with patch.object(Image, "MAX_IMAGE_PIXELS", 50000):
                self.assertEqual(compute_dhash(bomb_watch), (None, None, None))
                self.assertEqual(read_image_dimensions(bomb_watch), (None, None))
                matches_with_bomb = find_matching_screenshots([bomb_uploaded, valid_uploaded], cfg)
                self.assertEqual([m.matched_path.name for m in matches_with_bomb], ["valid.png"])

            # Oversized files (> MAX_IMAGE_FILE_BYTES) skip Image.open completely.
            with (
                patch.object(matcher, "MAX_IMAGE_FILE_BYTES", 10),
                patch.object(matcher.Image, "open", side_effect=AssertionError("should not open")),
            ):
                self.assertEqual(compute_dhash(valid_watch), (None, None, None))
                self.assertEqual(read_image_dimensions(valid_watch), (None, None))

    def test_remove_file_rejects_symlinks_and_handles_trash_edge_cases(self) -> None:
        """FINDING-06: symlinks rejected, broken Trash symlinks preserved, orphan .trashinfo cleaned."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            fake_home.mkdir()
            target = root / "real.png"
            target.write_bytes(b"real-bytes")
            link = root / "link.png"
            link.symlink_to(target)

            ok, method = remove_file(link, delete_mode="trash")
            self.assertFalse(ok)
            self.assertEqual(method, "symlink")
            self.assertTrue(link.is_symlink())
            self.assertTrue(target.exists())

            # Broken symlink in Trash/files must not be overwritten.
            trash_files = fake_home / ".local" / "share" / "Trash" / "files"
            trash_info = fake_home / ".local" / "share" / "Trash" / "info"
            trash_files.mkdir(parents=True)
            trash_info.mkdir(parents=True)
            broken_link = trash_files / "real.png"
            broken_link.symlink_to(root / "does_not_exist.png")

            with patch("pathlib.Path.home", return_value=fake_home):
                moved = _move_to_freedesktop_trash(target)
                self.assertTrue(moved)
                self.assertTrue(os.path.lexists(broken_link))
                self.assertTrue(broken_link.is_symlink())
                self.assertTrue((trash_files / "real_1.png").is_file())
                self.assertTrue((trash_info / "real_1.png.trashinfo").is_file())

            # Failure during shutil.move cleans up .trashinfo and reports freedesktop-trash-error.
            fail_file = root / "fail_move.png"
            fail_file.write_bytes(b"abc")
            with (
                patch("pathlib.Path.home", return_value=fake_home),
                patch("src.trash._safe_which", return_value=None),
                patch("src.trash.shutil.move", side_effect=OSError("disk full")),
            ):
                ok_move, method_move = remove_file(fail_file, delete_mode="trash")
                self.assertFalse(ok_move)
                self.assertEqual(method_move, "freedesktop-trash-error")
                self.assertFalse((trash_info / "fail_move.png.trashinfo").exists())

            # Permanent delete OSError returns (False, "permanent-error").
            with patch.object(Path, "unlink", side_effect=PermissionError("denied")):
                ok_perm, method_perm = remove_file(fail_file, delete_mode="permanent")
                self.assertFalse(ok_perm)
                self.assertEqual(method_perm, "permanent-error")

    def test_subprocess_timeout_and_safe_path_filtering(self) -> None:
        """FINDING-07: gio timeout falls back to Freedesktop Trash; world-writable PATH is ignored."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            fake_home.mkdir()
            sample = root / "shot.png"
            sample.write_bytes(b"png-data")

            with (
                patch("pathlib.Path.home", return_value=fake_home),
                patch("src.trash._safe_which", side_effect=["/usr/bin/gio", None]),
                patch(
                    "src.trash.subprocess.run",
                    side_effect=subprocess.TimeoutExpired(cmd="gio", timeout=5),
                ),
            ):
                ok, method = remove_file(sample, delete_mode="trash")
                self.assertTrue(ok)
                self.assertEqual(method, "freedesktop-trash")
                self.assertFalse(sample.exists())
                self.assertTrue((fake_home / ".local" / "share" / "Trash" / "files" / "shot.png").is_file())

            # World-writable dir with fake binary must be skipped by _safe_which.
            unsafe_bin_dir = root / "unsafe_bin"
            unsafe_bin_dir.mkdir()
            os.chmod(unsafe_bin_dir, 0o777)
            fake_tool = unsafe_bin_dir / "custom-trash-tool"
            fake_tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            os.chmod(fake_tool, 0o755)

            safe_bin_dir = root / "safe_bin"
            safe_bin_dir.mkdir()
            os.chmod(safe_bin_dir, 0o755)
            safe_tool = safe_bin_dir / "custom-trash-tool"
            safe_tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            os.chmod(safe_tool, 0o755)

            with patch.dict(os.environ, {"PATH": f".:{unsafe_bin_dir}:{safe_bin_dir}"}):
                found = _safe_which("custom-trash-tool")
                self.assertEqual(found, str(safe_tool))

            # If only unsafe dirs exist, _safe_which ignores them completely.
            only_unsafe = unsafe_bin_dir / "only-unsafe-tool"
            only_unsafe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            os.chmod(only_unsafe, 0o755)
            with patch.dict(os.environ, {"PATH": f".:{unsafe_bin_dir}"}):
                self.assertIsNone(_safe_which("only-unsafe-tool"))
            self.assertIsNone(_safe_which("nonexistent-binary-xyz"))

    def test_oserror_on_one_candidate_does_not_abort_matching(self) -> None:
        """FINDING-10: OSError while reading one candidate image does not stop matching others."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            watch_dir = root / "Screenshots"
            uploaded_dir = root / "uploaded"
            watch_dir.mkdir()
            uploaded_dir.mkdir()

            good_watch = watch_dir / "b_good.png"
            _make_distinct_image(good_watch, (800, 600), seed=6)
            uploaded = uploaded_dir / "uploaded.png"
            uploaded.write_bytes(good_watch.read_bytes())

            # Create another file of identical size whose SHA-256 read raises OSError.
            bad_watch = watch_dir / "a_bad.png"
            bad_watch.write_bytes(b"X" * good_watch.stat().st_size)

            original_sha256 = matcher.compute_sha256

            def flaky_sha256(path: Path) -> str | None:
                if path.name == "a_bad.png":
                    return None
                return original_sha256(path)

            cfg = CleanerConfig(watch_dirs=[watch_dir], delete_mode="trash")
            with patch("src.matcher.compute_sha256", side_effect=flaky_sha256):
                matches = find_matching_screenshots([uploaded], cfg)

            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0].matched_path.name, "b_good.png")
            self.assertEqual(matches[0].match_type, "sha256")

            # Also verify compute_sha256 itself catches OSError on chmod 000 (when not root).
            if os.geteuid() != 0:
                os.chmod(bad_watch, 0o000)
                try:
                    self.assertIsNone(matcher.compute_sha256(bad_watch))
                    matches2 = find_matching_screenshots([uploaded], cfg)
                    self.assertEqual([m.matched_path.name for m in matches2], ["b_good.png"])
                finally:
                    os.chmod(bad_watch, stat.S_IRUSR | stat.S_IWUSR)

            # Files larger than MAX_IMAGE_FILE_BYTES skip SHA-256 and signature building.
            with (
                patch.object(matcher, "MAX_IMAGE_FILE_BYTES", 10),
                patch("src.matcher.compute_sha256", side_effect=AssertionError("should not hash")),
            ):
                self.assertIsNone(matcher.build_signature(uploaded))
                self.assertEqual(find_matching_screenshots([uploaded], cfg), [])

    def test_newest_first_and_early_stop_skips_older_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            watch_dir = root / "Screenshots"
            uploaded_dir = root / "uploaded"
            watch_dir.mkdir()
            uploaded_dir.mkdir()

            old_file = watch_dir / "old_unrelated.png"
            _make_distinct_image(old_file, (800, 600), seed=5)
            os.utime(old_file, (1000.0, 1000.0))

            new_file = watch_dir / "new_match.png"
            _make_distinct_image(new_file, (800, 600), seed=6)
            os.utime(new_file, (2000.0, 2000.0))

            uploaded = uploaded_dir / "media_new.png"
            with Image.open(new_file) as im:
                im.resize((400, 300), Image.Resampling.LANCZOS).save(uploaded, format="PNG")

            cfg = CleanerConfig(watch_dirs=[watch_dir], delete_mode="trash")
            checked_candidates: list[str] = []
            orig_read_dims = matcher.read_image_dimensions

            def spy_read_dims(path: Path) -> tuple[int | None, int | None]:
                checked_candidates.append(path.name)
                return orig_read_dims(path)

            with patch("src.matcher.read_image_dimensions", side_effect=spy_read_dims):
                matches = find_matching_screenshots([uploaded], cfg)

            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0].matched_path.name, "new_match.png")
            # Only the newest matching file was inspected; older file was never opened.
            self.assertEqual(checked_candidates, ["new_match.png"])


if __name__ == "__main__":
    unittest.main()
