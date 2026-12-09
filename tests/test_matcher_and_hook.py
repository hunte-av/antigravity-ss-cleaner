"""Unit and integration tests for antigravity-ss-cleaner."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from src.config import CleanerConfig
from src.hook_runner import run_cleanup
from src.matcher import find_matching_screenshots
from src.state import ProcessedState


def _make_distinct_image(path: Path, size: tuple[int, int], seed: int) -> None:
    """Create a structured test image with distinctive gradients and shapes."""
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

            # 1. Exact copy screenshot
            orig_exact = watch_dir / "ss_exact.png"
            _make_distinct_image(orig_exact, (800, 600), seed=1)
            up_exact = uploaded_dir / "media_exact.png"
            up_exact.write_bytes(orig_exact.read_bytes())

            # 2. Resized screenshot (1920x1200 -> 1024x640, matching Antigravity behavior)
            orig_hi = watch_dir / "ss_resized.png"
            _make_distinct_image(orig_hi, (1920, 1200), seed=3)
            up_resized = uploaded_dir / "media_resized.png"
            with Image.open(orig_hi) as im:
                im.resize((1024, 640), Image.Resampling.LANCZOS).save(up_resized, format="PNG")

            # 3. Unrelated screenshot that must NOT be matched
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
                # Antigravity's internal uploaded copy is NEVER deleted
                self.assertTrue(sent_uploaded.exists())

                # Second turn should skip already-processed media
                removed_again = run_cleanup({"transcriptPath": str(transcript)}, config=cfg, state=state)
                self.assertEqual(removed_again, [])

    def test_hook_cli_returns_allow_json(self) -> None:
        runner = Path(__file__).resolve().parent.parent / "src" / "hook_runner.py"
        proc = subprocess.run(
            [sys.executable, str(runner)],
            input=json.dumps({"transcriptPath": "/nonexistent/transcript.jsonl"}),
            capture_output=True,
            text=True,
            check=True,
        )
        output = json.loads(proc.stdout.strip())
        self.assertEqual(output, {"decision": "allow"})


if __name__ == "__main__":
    unittest.main()
