"""Tier 5 white-box adversarial tests covering defensive branches across src/."""

from __future__ import annotations

import io
import json
import logging
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from src import config, hook_runner, matcher, state, transcript, trash
from src.config import (
    CleanerConfig,
    _expand_dirs,
    _parse_bool,
    _parse_bounded_float,
    _parse_bounded_int,
    _parse_extensions,
    load_config,
)
from src.matcher import (
    ImageSignature,
    _aspect_ratios_close,
    _is_within_size_limit,
    _min_active_bits,
    build_signature,
    compute_dhash,
    compute_sha256,
    find_matching_screenshots,
    iter_candidate_images,
)
from src.state import MAX_STORED_ENTRIES, ProcessedState, get_logger
from src.transcript import MAX_TRANSCRIPT_LINE_CHARS, extract_user_image_paths
from src.trash import _move_to_freedesktop_trash, remove_file


def _make_patterned_image(path: Path, size: tuple[int, int], seed: int) -> None:
    """Create a structured test image with strong contrast."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, (25 + seed * 13, 35, 55))
    draw = ImageDraw.Draw(img)
    w, h = size
    for x in range(0, w, max(1, w // 12)):
        color = ((x * 5 + seed * 37) % 255, (x * 9 + seed * 23) % 255, (255 - seed * 19) % 255)
        draw.rectangle([x, (x + seed) % (h // 2), min(w - 1, x + w // 12), h - 2], fill=color)
    draw.ellipse([w // 5, h // 5, w // 2, h // 2], fill=(230, 90, 170))
    img.save(path, format="PNG")


class TestTier5ConfigAdversarial(unittest.TestCase):
    """White-box adversarial coverage for src/config.py edge branches."""

    def test_parse_bool_and_numeric_bounds_reject_invalid_types(self) -> None:
        self.assertTrue(_parse_bool(123, True))
        self.assertFalse(_parse_bool(["true"], False))
        self.assertFalse(_parse_bool("maybe", False))

        self.assertEqual(_parse_bounded_int(True, 16, 8, 64), 16)
        self.assertEqual(_parse_bounded_int(float("inf"), 16, 8, 64), 16)
        self.assertEqual(_parse_bounded_int(float("-inf"), 16, 8, 64), 16)

        self.assertEqual(_parse_bounded_float(True, 0.03, 0.0, 1.0), 0.03)
        self.assertEqual(_parse_bounded_float(False, 0.03, 0.0, 1.0), 0.03)
        self.assertEqual(_parse_bounded_float(float("nan"), 0.03, 0.0, 1.0), 0.03)
        self.assertEqual(_parse_bounded_float(float("inf"), 0.03, 0.0, 1.0), 0.03)
        self.assertEqual(_parse_bounded_float(float("-inf"), 0.03, 0.0, 1.0), 0.03)

    def test_parse_extensions_and_expand_dirs_edge_cases(self) -> None:
        self.assertEqual(
            _parse_extensions(["", "   ", ".png\x00", "WEBP", ".jpg"]),
            (".webp", ".jpg"),
        )
        self.assertEqual(_parse_extensions(["   ", "\x00"]), config.DEFAULT_EXTENSIONS)

        with tempfile.TemporaryDirectory() as tmp:
            valid = Path(tmp) / "shots"
            valid.mkdir()
            dirs = _expand_dirs(
                [
                    "~nonexistent_user_xyz_9999/Desktop",
                    "relative/path",
                    "/tmp/null\x00byte",
                    123,
                    str(valid),
                ]
            )
            self.assertEqual(dirs, [valid.resolve()])

            with patch.object(Path, "expanduser", return_value=Path("still_relative")):
                self.assertEqual(_expand_dirs(["~/Screenshots"]), [])

    def test_load_config_handles_unknown_delete_mode_corrupt_default_and_stat_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_default = root / "default.json"
            bad_default.write_bytes(b"\xff\xfe")
            user_cfg = root / "user.json"
            user_cfg.write_text(
                json.dumps({"delete_mode": "recycle", "watch_dirs": []}),
                encoding="utf-8",
            )

            with patch.object(config, "REPO_DEFAULT_CONFIG", bad_default):
                loaded = load_config(user_cfg)
                self.assertEqual(loaded.delete_mode, "trash")
                self.assertTrue(loaded.enabled)

            user_cfg.write_text(json.dumps({"delete_mode": 999}), encoding="utf-8")
            self.assertEqual(load_config(user_cfg).delete_mode, "trash")

            with (
                patch.object(config, "REPO_DEFAULT_CONFIG", root / "missing_default.json"),
                patch.object(Path, "is_file", side_effect=[False, OSError("stat failed")]),
            ):
                self.assertFalse(load_config(user_cfg).enabled)


class TestTier5StateAdversarial(unittest.TestCase):
    """White-box adversarial coverage for src/state.py edge branches."""

    def test_max_stored_entries_eviction_keeps_newest_items(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "processed_media.json"
            tracker = ProcessedState(state_path=state_path)
            total = MAX_STORED_ENTRIES + 50
            for idx in range(total):
                tracker.mark_processed(f"/tmp/img_{idx}.png")

            self.assertFalse(tracker.contains("/tmp/img_0.png"))
            self.assertFalse(tracker.contains("/tmp/img_49.png"))
            self.assertTrue(tracker.contains("/tmp/img_50.png"))
            self.assertTrue(tracker.contains(f"/tmp/img_{total - 1}.png"))

            tracker.save()
            reloaded = ProcessedState(state_path=state_path)
            self.assertFalse(reloaded.contains("/tmp/img_0.png"))
            self.assertTrue(reloaded.contains("/tmp/img_50.png"))
            self.assertTrue(reloaded.contains(f"/tmp/img_{total - 1}.png"))

    def test_symlink_refusals_corrupt_json_and_save_error_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # Corrupt non-list JSON and non-UTF-8 bytes in state file
            state_path = root / "processed_media.json"
            state_path.write_text(json.dumps({"not": "a list"}), encoding="utf-8")
            st_dict = ProcessedState(state_path=state_path)
            self.assertFalse(st_dict.contains("anything"))

            state_path.write_bytes(b"\xff\xfe\x00")
            st_bytes = ProcessedState(state_path=state_path)
            self.assertFalse(st_bytes.contains("anything"))

            # Symlink refusal on cleaner.log
            victim_log = root / "victim.log"
            victim_log.write_text("KEEP_LOG\n", encoding="utf-8")
            sym_log = root / "cleaner.log"
            sym_log.symlink_to(victim_log)
            logger = get_logger(sym_log)
            self.assertTrue(any(isinstance(h, logging.NullHandler) for h in logger.handlers))
            logger.info("must not write to victim")
            self.assertEqual(victim_log.read_text(encoding="utf-8"), "KEEP_LOG\n")

            # Symlink refusal on state_path and .lock during save()
            victim_state = root / "victim_state.json"
            victim_state.write_text("KEEP_STATE", encoding="utf-8")
            sym_state = root / "sym_state.json"
            sym_state.symlink_to(victim_state)
            st_sym = ProcessedState(state_path=sym_state)
            st_sym.mark_processed("/tmp/x.png")
            st_sym.save()
            self.assertEqual(victim_state.read_text(encoding="utf-8"), "KEEP_STATE")

            real_state = root / "real_state.json"
            lock_victim = root / "victim_lock.txt"
            lock_victim.write_text("KEEP_LOCK", encoding="utf-8")
            sym_lock = root / "real_state.json.lock"
            sym_lock.symlink_to(lock_victim)
            st_lock = ProcessedState(state_path=real_state)
            st_lock.mark_processed("/tmp/y.png")
            st_lock.save()
            self.assertFalse(real_state.exists())
            self.assertEqual(lock_victim.read_text(encoding="utf-8"), "KEEP_LOCK")

            # Temp file cleanup when os.replace raises OSError
            clean_state_path = root / "replace_fail_dir" / "state.json"
            st_fail = ProcessedState(state_path=clean_state_path)
            st_fail.mark_processed("/tmp/z.png")
            with patch("src.state.os.replace", side_effect=OSError("replace failed")):
                st_fail.save()
            tmp_leftovers = list((root / "replace_fail_dir").glob("*.tmp"))
            self.assertEqual(tmp_leftovers, [])

    def test_get_logger_closes_previous_handler_even_if_close_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log_a = root / "a.log"
            log_b = root / "b.log"
            logger = get_logger(log_a)
            for handler in list(logger.handlers):
                if isinstance(handler, logging.FileHandler):
                    with patch.object(handler, "close", side_effect=OSError("close failed")):
                        logger2 = get_logger(log_b)
                        self.assertIs(logger, logger2)
            # Clean up open handlers on the shared logger before temp dir removal
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                try:
                    handler.close()
                except OSError:
                    pass

            existing_dir = root / "priv_err"
            existing_dir.mkdir(mode=0o755)
            with patch("src.state.os.chmod", side_effect=OSError("chmod err")):
                state._ensure_private_dir(existing_dir)


class TestTier5TranscriptAdversarial(unittest.TestCase):
    """White-box adversarial coverage for src/transcript.py edge branches."""

    def test_oversized_lines_bad_media_empty_uri_duplicates_and_oserrors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img = root / "shot.png"
            img.write_bytes(b"png")

            # Test both exact boundary + 1 line with newline and multi-chunk oversized line
            oversized_exact = ("A" * MAX_TRANSCRIPT_LINE_CHARS) + "\n"
            oversized_multi = ("B" * (MAX_TRANSCRIPT_LINE_CHARS + 5000)) + "\n"

            valid_records = [
                {"type": "MODEL_RESPONSE", "media": [{"mime_type": "image/png", "uri": str(img)}]},
                {"type": "USER_INPUT", "media": "not-a-list"},
                {
                    "type": "USER_INPUT",
                    "media": [
                        "not-a-dict",
                        {"mime_type": "text/plain", "uri": str(img)},
                        {"mime_type": "image/png", "uri": "   "},
                        {"mime_type": "image/png", "uri": "file://"},
                        {"mime_type": "image/png", "uri": str(img)},
                        {"mime_type": "image/png", "uri": f"file://{img}"},
                    ],
                },
            ]
            t_path = root / "transcript.jsonl"
            t_path.write_text(
                oversized_exact
                + oversized_multi
                + "\n".join(json.dumps(r) for r in valid_records)
                + "\n",
                encoding="utf-8",
            )

            paths = extract_user_image_paths(t_path)
            self.assertEqual(paths, [img])

            # OSError during transcript stat / open and media stat
            with patch.object(Path, "is_symlink", side_effect=OSError("stat err")):
                self.assertEqual(extract_user_image_paths(t_path), [])
                self.assertIsNone(transcript._resolve_local_image_path(str(img)))

            with patch.object(Path, "open", side_effect=OSError("read err")):
                self.assertEqual(extract_user_image_paths(t_path), [])


class TestTier5MatcherAdversarial(unittest.TestCase):
    """White-box adversarial coverage for src/matcher.py edge branches."""

    def test_custom_hash_sizes_and_image_none_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            watch_dir = root / "watch"
            upload_dir = root / "upload"
            watch_dir.mkdir()
            upload_dir.mkdir()

            orig = watch_dir / "shot.png"
            _make_patterned_image(orig, (640, 480), seed=1)
            resized = upload_dir / "resized.png"
            with Image.open(orig) as im:
                im.resize((320, 240), Image.Resampling.LANCZOS).save(resized, format="PNG")

            self.assertEqual(_min_active_bits(8), 4)
            self.assertEqual(_min_active_bits(32), 51)

            for h_size in (8, 32):
                cfg = CleanerConfig(watch_dirs=[watch_dir], dhash_size=h_size)
                matches = find_matching_screenshots([resized], cfg)
                self.assertEqual([m.matched_path for m in matches], [orig.resolve()])

            # With Image = None, SHA-256 matching still works and dHash is skipped
            exact_up = upload_dir / "exact.png"
            exact_up.write_bytes(orig.read_bytes())
            with patch.object(matcher, "Image", None):
                self.assertEqual(compute_dhash(orig), (None, None, None))
                self.assertEqual(matcher.read_image_dimensions(orig), (None, None))
                cfg_default = CleanerConfig(watch_dirs=[watch_dir])
                matches_no_pil = find_matching_screenshots([exact_up, resized], cfg_default)
                self.assertEqual(len(matches_no_pil), 1)
                self.assertEqual(matches_no_pil[0].match_type, "sha256")

    def test_flat_candidate_same_ratio_and_oserror_directory_branches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            watch_dir = root / "watch"
            outside_dir = root / "outside"
            watch_dir.mkdir()
            outside_dir.mkdir()

            # Flat candidate matching uploaded aspect ratio exercises `cand_dhash is None`
            flat_cand = watch_dir / "flat.png"
            Image.new("RGB", (640, 480), (10, 10, 10)).save(flat_cand, format="PNG")
            structured_up = root / "structured_up.png"
            _make_patterned_image(structured_up, (320, 240), seed=2)

            cfg = CleanerConfig(watch_dirs=[watch_dir, root / "missing_dir"], recursive=False)
            self.assertEqual(find_matching_screenshots([structured_up], cfg), [])

            # ImageSignature & aspect ratio helpers with None dimensions
            sig_none = ImageSignature(
                path=structured_up,
                file_size=10,
                sha256="abc",
                width=None,
                height=0,
                dhash=None,
            )
            self.assertIsNone(sig_none.aspect_ratio)
            self.assertFalse(_aspect_ratios_close(None, 1.0, 0.05))
            self.assertFalse(_aspect_ratios_close(1.0, None, 0.05))

            # Symlinked directory inside recursive watch_dir is not traversed
            sub_outside = outside_dir / "secret.png"
            sub_outside.write_bytes(structured_up.read_bytes())
            sym_subdir = watch_dir / "sub_link"
            sym_subdir.symlink_to(outside_dir)
            cfg_rec = CleanerConfig(watch_dirs=[watch_dir], recursive=True)
            self.assertNotIn(sub_outside.resolve(), list(iter_candidate_images(cfg_rec)))

            # Empty uploaded list and unreadable watch_dir / candidate stat OSError
            self.assertEqual(find_matching_screenshots([], cfg), [])
            self.assertIsNone(build_signature(root / "missing.png"))
            self.assertIsNone(compute_sha256(root / "missing.png"))
            self.assertFalse(_is_within_size_limit(root / "missing.png"))
            self.assertFalse(matcher._is_within_directory(sub_outside, watch_dir))

            if os.geteuid() != 0:
                unreadable_dir = root / "unreadable_dir"
                unreadable_dir.mkdir(mode=0o000)
                try:
                    self.assertEqual(
                        list(iter_candidate_images(CleanerConfig(watch_dirs=[unreadable_dir]))),
                        [],
                    )
                finally:
                    unreadable_dir.chmod(0o700)

            with patch.object(Path, "is_symlink", side_effect=OSError("stat err")):
                self.assertEqual(find_matching_screenshots([structured_up], cfg), [])

            with patch.object(Path, "is_dir", side_effect=OSError("is_dir err")):
                self.assertEqual(list(iter_candidate_images(cfg)), [])

            with patch.object(Path, "stat", side_effect=OSError("cand stat err")):
                self.assertEqual(find_matching_screenshots([structured_up], cfg), [])


class TestTier5TrashAndHookAdversarial(unittest.TestCase):
    """White-box adversarial coverage for src/trash.py and src/hook_runner.py."""

    def test_permanent_missing_directory_and_trash_put_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            fake_home.mkdir()
            safe_bin = root / "safe_bin"
            safe_bin.mkdir()
            os.chmod(safe_bin, 0o755)

            # Permanent delete success
            perm_target = root / "perm.png"
            perm_target.write_bytes(b"bye")
            self.assertEqual(remove_file(perm_target, delete_mode="permanent"), (True, "permanent"))
            self.assertFalse(perm_target.exists())

            # Missing path and directory return (False, "missing")
            self.assertEqual(remove_file(root / "nope.png"), (False, "missing"))
            sub = root / "subdir"
            sub.mkdir()
            self.assertEqual(remove_file(sub), (False, "missing"))

            with patch.object(Path, "is_symlink", side_effect=OSError("stat err")):
                self.assertEqual(remove_file(sub), (False, "missing"))

            # Real fake trash-put script in safe_bin succeeds when gio is unavailable
            trash_put_log = root / "trash_put_args.txt"
            fake_trash_put = safe_bin / "trash-put"
            fake_trash_put.write_text(
                "#!/bin/sh\n"
                "PATH=/usr/bin:/bin\n"
                f'printf "%s\\n" "$@" > "{trash_put_log}"\n'
                'rm -f -- "$2"\n'
                "exit 0\n",
                encoding="utf-8",
            )
            os.chmod(fake_trash_put, 0o755)

            tp_target = root / "tp_shot.png"
            tp_target.write_bytes(b"trash-put-bytes")
            with patch.dict(os.environ, {"PATH": str(safe_bin)}):
                ok, method = remove_file(tp_target, delete_mode="trash")
            self.assertTrue(ok)
            self.assertEqual(method, "trash-put")
            self.assertFalse(tp_target.exists())
            self.assertIn(str(tp_target), trash_put_log.read_text(encoding="utf-8"))

    def test_freedesktop_trash_file_exists_race_and_exhaustion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_home = root / "home"
            fake_home.mkdir()

            src_file = root / "race.png"
            src_file.write_bytes(b"race-bytes")

            real_open = os.open
            first_attempt = {"done": False}

            def race_once_open(path_arg, flags, mode=0o777, *args, **kwargs):
                if (
                    not first_attempt["done"]
                    and str(path_arg).endswith("race.png.trashinfo")
                    and (flags & os.O_EXCL)
                ):
                    first_attempt["done"] = True
                    raise FileExistsError("simulated concurrent race")
                return real_open(path_arg, flags, mode, *args, **kwargs)

            with (
                patch("pathlib.Path.home", return_value=fake_home),
                patch("src.trash.os.open", side_effect=race_once_open),
            ):
                self.assertTrue(_move_to_freedesktop_trash(src_file))
            self.assertFalse(src_file.exists())
            self.assertTrue((fake_home / ".local" / "share" / "Trash" / "files" / "race_1.png").is_file())

            # Exhaustion when every slot raises FileExistsError
            src_exhaust = root / "exhaust.png"
            src_exhaust.write_bytes(b"exhaust")
            with (
                patch("pathlib.Path.home", return_value=fake_home),
                patch("src.trash.os.open", side_effect=FileExistsError("all taken")),
            ):
                self.assertFalse(_move_to_freedesktop_trash(src_exhaust))
            self.assertTrue(src_exhaust.exists())

            # Generic OSError during mkdir returns False
            with (
                patch("pathlib.Path.home", return_value=fake_home),
                patch.object(Path, "mkdir", side_effect=OSError("mkdir denied")),
            ):
                self.assertFalse(_move_to_freedesktop_trash(src_exhaust))

    def test_hook_runner_main_logs_unexpected_exception_and_allows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "hook_err.log"
            logger = get_logger(log_path)
            fake_stdin = io.StringIO('{"transcriptPath": "/tmp/t.jsonl"}')
            fake_stdout = io.StringIO()

            with (
                patch("src.hook_runner.get_logger", return_value=logger),
                patch("src.hook_runner.run_cleanup", side_effect=RuntimeError("boom\nFAKE_LOG")),
                patch.object(sys, "stdin", fake_stdin),
                patch.object(sys, "stdout", fake_stdout),
            ):
                rc = hook_runner.main()

            for handler in list(logger.handlers):
                handler.flush()
                logger.removeHandler(handler)
                try:
                    handler.close()
                except OSError:
                    pass

            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(fake_stdout.getvalue().strip()), {"decision": "allow"})
            log_text = log_path.read_text(encoding="utf-8")
            self.assertIn("Unexpected error in antigravity-ss-cleaner hook", log_text)
            self.assertIn("boom\\nFAKE_LOG", log_text)


if __name__ == "__main__":
    unittest.main()
