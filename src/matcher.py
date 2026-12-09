"""Two-step image matching (exact SHA-256 + shape check and perceptual dHash)."""

from __future__ import annotations

import hashlib
import os
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional

try:
    from PIL import Image
except ImportError:  # pragma: no cover - optional fallback
    Image = None  # type: ignore[assignment]

from src.config import CleanerConfig

MAX_IMAGE_FILE_BYTES = 100 * 1024 * 1024
MIN_DHASH_CONTRAST = 8
MIN_DHASH_ACTIVE_BITS = 12

_IMAGE_PARSE_ERRORS: tuple[type[BaseException], ...] = (
    OSError,
    ValueError,
    EOFError,
    SyntaxError,
    RuntimeError,
    zlib.error,
)
if Image is not None and hasattr(Image, "DecompressionBombError"):
    _IMAGE_PARSE_ERRORS = _IMAGE_PARSE_ERRORS + (Image.DecompressionBombError,)


@dataclass(frozen=True)
class ImageSignature:
    """Short summary of an image for fast matching, even after resizing."""

    path: Path
    file_size: int
    sha256: str
    width: Optional[int]
    height: Optional[int]
    dhash: Optional[int]

    @property
    def aspect_ratio(self) -> Optional[float]:
        if not self.width or not self.height:
            return None
        return self.width / self.height


@dataclass(frozen=True)
class MatchResult:
    """Represents a matched screenshot file in a watched folder."""

    uploaded_path: Path
    matched_path: Path
    match_type: str  # "sha256" or "dhash"
    distance: int


def _is_within_size_limit(path: Path) -> bool:
    """Return True if the file can be checked and is at most MAX_IMAGE_FILE_BYTES."""
    try:
        return 0 <= path.stat().st_size <= MAX_IMAGE_FILE_BYTES
    except OSError:
        return False


def _min_active_bits(hash_size: int) -> int:
    """Scale minimum active bit count proportionally when hash_size differs from 16."""
    if hash_size == 16:
        return MIN_DHASH_ACTIVE_BITS
    return max(4, (hash_size * hash_size) // 20)


def compute_sha256(path: Path) -> Optional[str]:
    """Return the SHA-256 hex digest of a file, or None if reading fails."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def compute_dhash(path: Path, hash_size: int = 16) -> tuple[Optional[int], Optional[int], Optional[int]]:
    """Return (width, height, dhash_bits), or (width/None, height/None, None) on skip/error."""
    if Image is None or hash_size <= 0 or not _is_within_size_limit(path):
        return None, None, None

    try:
        with Image.open(path) as img:
            width, height = img.size
            gray = img.convert("L").resize(
                (hash_size + 1, hash_size),
                Image.Resampling.LANCZOS,
            )
            pixels = list(gray.getdata())
    except _IMAGE_PARSE_ERRORS:
        return None, None, None

    if not pixels or (max(pixels) - min(pixels)) < MIN_DHASH_CONTRAST:
        return width, height, None

    bits = 0
    row_width = hash_size + 1
    for row in range(hash_size):
        row_offset = row * row_width
        for col in range(hash_size):
            left = pixels[row_offset + col]
            right = pixels[row_offset + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)

    total_bits = hash_size * hash_size
    active_bits = bits.bit_count()
    if min(active_bits, total_bits - active_bits) < _min_active_bits(hash_size):
        return width, height, None

    return width, height, bits


def read_image_dimensions(path: Path) -> tuple[Optional[int], Optional[int]]:
    """Read image width and height from the file header without full decoding."""
    if Image is None or not _is_within_size_limit(path):
        return None, None
    try:
        with Image.open(path) as img:
            return img.size
    except _IMAGE_PARSE_ERRORS:
        return None, None


def hamming_distance(hash_a: int, hash_b: int) -> int:
    """Count how many bits are different between two integer hashes."""
    return (hash_a ^ hash_b).bit_count()


def build_signature(path: Path, hash_size: int = 16) -> Optional[ImageSignature]:
    """Build an ImageSignature for an uploaded image, or None if it cannot be read."""
    try:
        file_size = path.stat().st_size
    except OSError:
        return None
    if not (0 <= file_size <= MAX_IMAGE_FILE_BYTES):
        return None

    sha256 = compute_sha256(path)
    if sha256 is None:
        return None

    width, height, dhash = compute_dhash(path, hash_size=hash_size)
    return ImageSignature(
        path=path,
        file_size=file_size,
        sha256=sha256,
        width=width,
        height=height,
        dhash=dhash,
    )


def _is_within_directory(candidate: Path, base_dir: Path) -> bool:
    try:
        candidate.resolve().relative_to(base_dir.resolve())
        return True
    except (ValueError, OSError):
        return False


def _iter_watch_entries(watch_dir: Path, recursive: bool) -> Iterable[Path]:
    """List raw filesystem entries inside watch_dir, skipping unreadable folders."""
    if not recursive:
        try:
            yield from watch_dir.iterdir()
        except OSError:
            return
        return

    for dirpath, _, filenames in os.walk(watch_dir, followlinks=False):
        base = Path(dirpath)
        for name in filenames:
            yield base / name


def iter_candidate_images(config: CleanerConfig) -> Iterable[Path]:
    """Yield image files inside the configured watch_dirs."""
    seen: set[Path] = set()
    for watch_dir in config.watch_dirs:
        try:
            if not watch_dir.is_dir():
                continue
            resolved_watch = watch_dir.resolve()
        except OSError:
            continue

        for entry in _iter_watch_entries(watch_dir, config.recursive):
            try:
                if entry.is_symlink() or not entry.is_file():
                    continue
                if entry.suffix.lower() not in config.supported_extensions:
                    continue
                resolved = entry.resolve()
                if resolved in seen or not _is_within_directory(resolved, resolved_watch):
                    continue
            except OSError:
                continue
            seen.add(resolved)
            yield resolved


def _aspect_ratios_close(
    ratio_a: Optional[float],
    ratio_b: Optional[float],
    tolerance: float,
) -> bool:
    if ratio_a is None or ratio_b is None:
        return False
    return abs(ratio_a - ratio_b) <= tolerance


def find_matching_screenshots(
    uploaded_paths: List[Path],
    config: CleanerConfig,
) -> List[MatchResult]:
    """Find screenshots in watch_dirs that match any file in uploaded_paths."""
    if not uploaded_paths:
        return []

    signatures: list[ImageSignature] = []
    for path in uploaded_paths:
        try:
            if path.is_symlink() or not path.is_file():
                continue
        except OSError:
            continue
        sig = build_signature(path, hash_size=config.dhash_size)
        if sig is not None:
            signatures.append(sig)

    if not signatures:
        return []

    remaining_sigs: list[ImageSignature] = list(signatures)
    size_to_sigs: dict[int, list[ImageSignature]] = {}
    for sig in remaining_sigs:
        size_to_sigs.setdefault(sig.file_size, []).append(sig)

    # Sort candidate files newest-first so recent screenshots match immediately.
    candidates_with_meta: list[tuple[float, int, Path]] = []
    for candidate in iter_candidate_images(config):
        try:
            st = candidate.stat()
        except OSError:
            continue
        if not (0 <= st.st_size <= MAX_IMAGE_FILE_BYTES):
            continue
        candidates_with_meta.append((st.st_mtime, st.st_size, candidate))

    candidates_with_meta.sort(key=lambda item: item[0], reverse=True)

    matches: list[MatchResult] = []
    matched_candidates: set[Path] = set()

    def _consume_signature(sig: ImageSignature) -> None:
        if sig in remaining_sigs:
            remaining_sigs.remove(sig)
        bucket = size_to_sigs.get(sig.file_size)
        if bucket and sig in bucket:
            bucket.remove(sig)
            if not bucket:
                size_to_sigs.pop(sig.file_size, None)

    for _, cand_size, candidate in candidates_with_meta:
        if not remaining_sigs:
            break
        if candidate in matched_candidates:
            continue

        # Step 1: Fast exact SHA-256 check (only hash when file sizes match)
        if cand_size in size_to_sigs:
            cand_sha = compute_sha256(candidate)
            if cand_sha is not None:
                exact_sig = next((s for s in size_to_sigs[cand_size] if s.sha256 == cand_sha), None)
                if exact_sig is not None:
                    matches.append(
                        MatchResult(
                            uploaded_path=exact_sig.path,
                            matched_path=candidate,
                            match_type="sha256",
                            distance=0,
                        )
                    )
                    matched_candidates.add(candidate)
                    _consume_signature(exact_sig)
                    if not remaining_sigs:
                        break
                    continue

        # Step 2: Check image shape from header, then compare dHash
        if Image is None:
            continue

        cand_w, cand_h = read_image_dimensions(candidate)
        if not cand_w or not cand_h:
            continue
        cand_ratio = cand_w / cand_h

        ratio_compatible = [
            sig
            for sig in remaining_sigs
            if sig.dhash is not None
            and _aspect_ratios_close(sig.aspect_ratio, cand_ratio, config.aspect_ratio_tolerance)
        ]
        if not ratio_compatible:
            continue

        _, _, cand_dhash = compute_dhash(candidate, hash_size=config.dhash_size)
        if cand_dhash is None:
            continue

        best_sig: Optional[ImageSignature] = None
        best_dist = config.dhash_max_distance + 1
        for sig in ratio_compatible:
            assert sig.dhash is not None
            dist = hamming_distance(sig.dhash, cand_dhash)
            if dist < best_dist:
                best_dist = dist
                best_sig = sig

        if best_sig is not None and best_dist <= config.dhash_max_distance:
            matches.append(
                MatchResult(
                    uploaded_path=best_sig.path,
                    matched_path=candidate,
                    match_type="dhash",
                    distance=best_dist,
                )
            )
            matched_candidates.add(candidate)
            _consume_signature(best_sig)
            if not remaining_sigs:
                break

    return matches
