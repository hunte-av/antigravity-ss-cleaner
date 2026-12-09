"""Regression and unit tests for config, transcript, state, and hook runner."""

from __future__ import annotations

import io
import json
import logging
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.config import CleanerConfig, load_config
from src.hook_runner import main as hook_main
from src.hook_runner import run_cleanup
from src.matcher import MatchResult
from src.state import ProcessedState, get_logger, sanitize_log_text
from src.transcript import extract_user_image_paths


class TestConfigHardening(unittest.TestCase):
    def test_rejects_blank_relative_and_non_list_watch_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            valid_dir = root / "shots"
            valid_dir.mkdir()
            cfg_path = root / "config.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "watch_dirs": ["", "   ", ".", "..", "relative/dir", 123, str(valid_dir)],
                    }
                ),
                encoding="utf-8",
            )

            cfg = load_config(cfg_path)
            self.assertEqual(cfg.watch_dirs, [valid_dir.resolve()])
            self.assertNotIn(Path.cwd().resolve(), cfg.watch_dirs)

            cfg_path.write_text(
                json.dumps({"watch_dirs": str(valid_dir)}),
                encoding="utf-8",
            )
            cfg_non_list = load_config(cfg_path)
            self.assertEqual(cfg_non_list.watch_dirs, [])

    def test_strict_boolean_coercion_and_numeric_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "enabled": "false",
                        "recursive": "false",
                        "dhash_size": 2,
                        "dhash_max_distance": 999,
                        "aspect_ratio_tolerance": -0.5,
                        "supported_extensions": ["png", 42],
                    }
                ),
                encoding="utf-8",
            )

            cfg = load_config(cfg_path)
            self.assertFalse(cfg.enabled)
            self.assertFalse(cfg.recursive)
            self.assertEqual(cfg.dhash_size, 8)
            self.assertEqual(cfg.dhash_max_distance, 256)
            self.assertEqual(cfg.aspect_ratio_tolerance, 0.0)
            self.assertEqual(cfg.supported_extensions, (".png", ".jpg", ".jpeg", ".webp", ".bmp"))

            cfg_path.write_text(
                json.dumps(
                    {
                        "enabled": "0",
                        "recursive": "YES",
                        "dhash_size": "not-an-int",
                        "dhash_max_distance": True,
                        "aspect_ratio_tolerance": "bad-float",
                    }
                ),
                encoding="utf-8",
            )
            cfg_bad_types = load_config(cfg_path)
            self.assertFalse(cfg_bad_types.enabled)
            self.assertTrue(cfg_bad_types.recursive)
            self.assertEqual(cfg_bad_types.dhash_size, 16)
            self.assertEqual(cfg_bad_types.dhash_max_distance, 12)
            self.assertEqual(cfg_bad_types.aspect_ratio_tolerance, 0.03)

    def test_malformed_or_non_dict_config_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"

            cfg_path.write_text("{broken json", encoding="utf-8")
            self.assertFalse(load_config(cfg_path).enabled)

            cfg_path.write_text('["not", "a", "dict"]', encoding="utf-8")
            self.assertFalse(load_config(cfg_path).enabled)

    def test_infinity_float_unknown_tilde_user_non_utf8_and_invalid_enabled_fail_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            valid_dir = root / "valid_shots"
            valid_dir.mkdir()
            cfg_path = root / "config.json"

            # Infinity / 1e309 must not raise OverflowError in _parse_bounded_int
            cfg_path.write_text(
                '{"dhash_size": 1e309, "dhash_max_distance": -Infinity}',
                encoding="utf-8",
            )
            cfg_inf = load_config(cfg_path)
            self.assertEqual(cfg_inf.dhash_size, 16)
            self.assertEqual(cfg_inf.dhash_max_distance, 12)

            # Unknown ~user skips only that invalid directory without crashing
            cfg_path.write_text(
                json.dumps({"watch_dirs": ["~nonexistent_user_xyz_9999/Desktop", str(valid_dir)]}),
                encoding="utf-8",
            )
            cfg_user = load_config(cfg_path)
            self.assertEqual(cfg_user.watch_dirs, [valid_dir.resolve()])

            # Non-UTF-8 bytes in config.json fail closed
            cfg_path.write_bytes(b"\xff\xfe\x00\x80")
            self.assertFalse(load_config(cfg_path).enabled)

            # Explicit unrecognized enabled value fails closed
            cfg_path.write_text(json.dumps({"enabled": "off"}), encoding="utf-8")
            self.assertFalse(load_config(cfg_path).enabled)


class TestTranscriptHardening(unittest.TestCase):
    def test_percent_encoded_and_localhost_file_uris_resolve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img_space = root / "my shot.png"
            img_local = root / "local shot.png"
            img_space.write_bytes(b"png-bytes")
            img_local.write_bytes(b"png-bytes")

            transcript = root / "transcript.jsonl"
            entries = [
                {
                    "type": "USER_INPUT",
                    "media": [
                        {"mime_type": "image/png", "uri": f"file://{img_space.as_posix().replace(' ', '%20')}"},
                        {"mime_type": "image/png", "uri": f"file://localhost{img_local.as_posix().replace(' ', '%20')}"},
                    ],
                }
            ]
            transcript.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")

            found = extract_user_image_paths(transcript)
            self.assertEqual(found, [img_space, img_local])

    def test_rejects_remote_uris_null_bytes_symlinks_and_bad_types(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_img = root / "real.png"
            real_img.write_bytes(b"png-bytes")
            sym_img = root / "sym.png"
            sym_img.symlink_to(real_img)

            transcript = root / "transcript.jsonl"
            lines = [
                "not-json",
                json.dumps(["json-list-not-dict"]),
                json.dumps(
                    {
                        "type": "USER_INPUT",
                        "media": [
                            {"mime_type": "image/png", "uri": "file://remote-host/share/img.png"},
                            {"mime_type": "image/png", "uri": "//remote-host/share/img.png"},
                            {"mime_type": "image/png", "uri": "https://example.com/img.png"},
                            {"mime_type": "image/png", "uri": f"{real_img}\x00.png"},
                            {"mime_type": "image/png", "uri": f"file://{real_img}%00.png"},
                            {"mime_type": "image/png", "uri": str(sym_img)},
                            {"mime_type": "image/png", "uri": "relative/img.png"},
                            {"mime_type": "image/png", "uri": None},
                            {"mime_type": None, "uri": str(real_img)},
                        ],
                    }
                ),
            ]
            transcript.write_text("\n".join(lines) + "\n", encoding="utf-8")

            self.assertEqual(extract_user_image_paths(transcript), [])

            sym_transcript = root / "sym_transcript.jsonl"
            sym_transcript.symlink_to(transcript)
            self.assertEqual(extract_user_image_paths(sym_transcript), [])


class TestStateAndLoggingHardening(unittest.TestCase):
    def test_permissions_and_atomic_save_and_readonly_survival(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_dir = root / "cache"
            state_path = cache_dir / "processed_media.json"
            log_path = cache_dir / "cleaner.log"

            logger = get_logger(log_path)
            self.assertFalse(logger.propagate)
            logger.info("test entry")
            for handler in list(logger.handlers):
                handler.flush()

            state = ProcessedState(state_path=state_path)
            state.mark_processed("/tmp/shot1.png")
            state.save()

            self.assertEqual(stat.S_IMODE(cache_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(state_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(log_path.stat().st_mode), 0o600)

            reloaded = ProcessedState(state_path=state_path)
            self.assertTrue(reloaded.contains("/tmp/shot1.png"))

            # Read-only directory must not crash get_logger or ProcessedState.save
            ro_dir = root / "readonly"
            ro_dir.mkdir(mode=0o555)
            try:
                ro_logger = get_logger(ro_dir / "cleaner.log")
                self.assertFalse(ro_logger.propagate)
                self.assertTrue(any(isinstance(h, logging.NullHandler) for h in ro_logger.handlers))
                ro_logger.info("should not raise")

                ro_state = ProcessedState(state_path=ro_dir / "state.json")
                ro_state.mark_processed("/tmp/shot2.png")
                ro_state.save()
            finally:
                ro_dir.chmod(0o700)

    def test_sanitize_log_text_escapes_control_characters(self) -> None:
        raw = "/tmp/bad\n[INFO] forged\r\t\x1b[31mred\x00\x7f.png"
        cleaned = sanitize_log_text(raw)
        self.assertNotIn("\n", cleaned)
        self.assertNotIn("\r", cleaned)
        self.assertNotIn("\t", cleaned)
        self.assertNotIn("\x1b", cleaned)
        self.assertNotIn("\x00", cleaned)
        self.assertNotIn("\x7f", cleaned)
        self.assertIn("\\n", cleaned)
        self.assertIn("\\r", cleaned)
        self.assertIn("\\x1b", cleaned)


class TestHookRunnerHardening(unittest.TestCase):
    def test_unwritable_cache_dir_still_outputs_allow_and_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ro_dir = Path(tmp) / "ro_cache"
            ro_dir.mkdir(mode=0o555)
            try:
                fake_stdout = io.StringIO()
                fake_stdin = io.StringIO(json.dumps({"transcriptPath": "/nonexistent/transcript.jsonl"}))
                with (
                    patch("src.state.DEFAULT_LOG_PATH", ro_dir / "cleaner.log"),
                    patch("src.state.DEFAULT_STATE_PATH", ro_dir / "processed_media.json"),
                    patch.object(sys, "stdin", fake_stdin),
                    patch.object(sys, "stdout", fake_stdout),
                ):
                    exit_code = hook_main()

                self.assertEqual(exit_code, 0)
                self.assertEqual(json.loads(fake_stdout.getvalue().strip()), {"decision": "allow"})
            finally:
                ro_dir.chmod(0o700)

    def test_hook_subprocess_malformed_stdin_returns_allow_json(self) -> None:
        runner = Path(__file__).resolve().parent.parent / "src" / "hook_runner.py"
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ)
            env["HOME"] = tmp
            proc = subprocess.run(
                [sys.executable, str(runner)],
                input="{invalid-json",
                capture_output=True,
                text=True,
                env=env,
                check=True,
            )
            self.assertEqual(json.loads(proc.stdout.strip()), {"decision": "allow"})

    def test_failed_removal_leaves_uploaded_image_unmarked_for_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            watch_dir = root / "watch"
            watch_dir.mkdir()
            uploaded = root / "uploaded.png"
            uploaded.write_bytes(b"img")
            matched = watch_dir / "shot.png"
            matched.write_bytes(b"img")

            transcript = root / "transcript.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "USER_INPUT",
                        "media": [{"mime_type": "image/png", "uri": str(uploaded)}],
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            cfg = CleanerConfig(watch_dirs=[watch_dir], delete_mode="trash")
            state = ProcessedState(state_path=root / "state.json")
            log_path = root / "cleaner.log"
            get_logger(log_path)

            match = MatchResult(
                uploaded_path=uploaded,
                matched_path=matched,
                match_type="sha256",
                distance=0,
            )

            with (
                patch("src.hook_runner.find_matching_screenshots", return_value=[match]),
                patch("src.hook_runner.remove_file", return_value=(False, "failed")),
            ):
                removed = run_cleanup({"transcriptPath": str(transcript)}, config=cfg, state=state)

            self.assertEqual(removed, [])
            self.assertFalse(state.contains(str(uploaded)))

            with (
                patch("src.hook_runner.find_matching_screenshots", return_value=[match]),
                patch("src.hook_runner.remove_file", return_value=(True, "mock-trash")),
            ):
                removed_retry = run_cleanup({"transcriptPath": str(transcript)}, config=cfg, state=state)

            self.assertEqual(removed_retry, [str(matched)])
            self.assertTrue(state.contains(str(uploaded)))

    def test_log_injection_escaped_in_cleaner_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            watch_dir = root / "watch"
            watch_dir.mkdir()
            uploaded = root / "uploaded.png"
            uploaded.write_bytes(b"img")
            tricky_name = "shot\nFAKE_LOG_ENTRY\r\x1b[31m.png"
            matched = watch_dir / tricky_name
            matched.write_bytes(b"img")

            transcript = root / "transcript.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "USER_INPUT",
                        "media": [{"mime_type": "image/png", "uri": str(uploaded)}],
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            cfg = CleanerConfig(watch_dirs=[watch_dir], delete_mode="trash")
            state = ProcessedState(state_path=root / "state.json")
            log_path = root / "cleaner.log"
            logger = get_logger(log_path)

            match = MatchResult(
                uploaded_path=uploaded,
                matched_path=matched,
                match_type="sha256",
                distance=0,
            )

            with (
                patch("src.hook_runner.get_logger", return_value=logger),
                patch("src.hook_runner.find_matching_screenshots", return_value=[match]),
                patch("src.hook_runner.remove_file", return_value=(True, "mock-trash")),
            ):
                run_cleanup({"transcriptPath": str(transcript)}, config=cfg, state=state)

            for handler in logger.handlers:
                handler.flush()

            lines = log_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            self.assertIn("\\nFAKE_LOG_ENTRY\\r\\x1b", lines[0])

    def test_non_string_or_null_or_unknown_user_transcript_path_returns_empty(self) -> None:
        cfg = CleanerConfig(watch_dirs=[], enabled=True)
        self.assertEqual(run_cleanup({"transcriptPath": None}, config=cfg), [])
        self.assertEqual(run_cleanup({"transcriptPath": 123}, config=cfg), [])
        self.assertEqual(run_cleanup({"transcriptPath": "/tmp/a\x00b.jsonl"}, config=cfg), [])
        self.assertEqual(
            run_cleanup({"transcriptPath": "~nonexistent_user_xyz_9999/t.jsonl"}, config=cfg),
            [],
        )

    def test_corrupt_non_utf8_state_file_resets_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "processed_media.json"
            state_path.write_bytes(b"\xff\xfe\x00\x80")
            state = ProcessedState(state_path=state_path)
            self.assertFalse(state.contains("/tmp/any.png"))
            state.mark_processed("/tmp/new.png")
            state.save()
            reloaded = ProcessedState(state_path=state_path)
            self.assertTrue(reloaded.contains("/tmp/new.png"))


if __name__ == "__main__":
    unittest.main()
