"""Hybrid image matching (Exact SHA-256 + Aspect Ratio + Perceptual dHash)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional

try:
    from PIL import Image
except ImportError:  # pragma: no cover - optional fallback
    Image = None  # type: ignore[assignment]

from src.config import CleanerConfig


@dataclass(frozen=True)
class ImageSignature:
    """Compact fingerprint of an image for fast, resize-tolerant matching."""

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
    """Represents a matched screenshot file in a watched directory."""

    uploaded_path: Path
    matched_path: Path
    match_type: str  # "sha256" or "dhash"
    distance: int


def compute_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compute_dhash(path: Path, hash_size: int = 16) -> tuple[Optional[int], Optional[int], Optional[int]]:
    """Return (width, height, dhash_bits) using Pillow, or (None, None, None) if unavailable."""
    if Image is None:
        return None, None, None
    try:
        with Image.open(path) as img:
            width, height = img.size
            gray = img.convert("L").resize(
                (hash_size + 1, hash_size),
                Image.Resampling.LANCZOS,
            )
            pixels = list(gray.getdata())
    except OSError:
        return None, None, None

    bits = 0
    row_width = hash_size + 1
    for row in range(hash_size):
        row_offset = row * row_width
        for col in range(hash_size):
            left = pixels[row_offset + col]
            right = pixels[row_offset + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return width, height, bits


def read_image_dimensions(path: Path) -> tuple[Optional[int], Optional[int]]:
    """Read image width and height from header without decoding full pixels."""
    if Image is None:
        return None, None
    try:
        with Image.open(path) as img:
            return img.size
    except OSError:
        return None, None


def hamming_distance(hash_a: int, hash_b: int) -> int:
    """Count differing bits between two integer hashes."""
    return (hash_a ^ hash_b).bit_count()


def build_signature(path: Path, hash_size: int = 16) -> ImageSignature:
    """Build full ImageSignature for an uploaded reference image."""
    file_size = path.stat().st_size
    sha256 = compute_sha256(path)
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
    except ValueError:
        return False


def iter_candidate_images(config: CleanerConfig) -> Iterable[Path]:
    """Yield valid image files strictly contained inside configured watch_dirs."""
    seen: set[Path] = set()
    for watch_dir in config.watch_dirs:
        if not watch_dir.is_dir():
            continue
        iterator = watch_dir.rglob("*") if config.recursive else watch_dir.iterdir()
        for entry in iterator:
            if entry.is_symlink() or not entry.is_file():
                continue
            if entry.suffix.lower() not in config.supported_extensions:
                continue
            resolved = entry.resolve()
            if resolved in seen or not _is_within_directory(resolved, watch_dir):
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
    """Find screenshots in watch_dirs matching any of the uploaded_paths."""
    if not uploaded_paths:
        return []

    signatures = [
        build_signature(path, hash_size=config.dhash_size)
        for path in uploaded_paths
        if path.is_file()
    ]
    if not signatures:
        return []

    size_to_sigs: dict[int, list[ImageSignature]] = {}
    for sig in signatures:
        size_to_sigs.setdefault(sig.file_size, []).append(sig)

    matches: list[MatchResult] = []
    matched_candidates: set[Path] = set()

    for candidate in iter_candidate_images(config):
        if candidate in matched_candidates:
            continue

        try:
            cand_size = candidate.stat().st_size
        except OSError:
            continue

        # Stage 1: Fast exact SHA-256 match (only hash when file sizes match)
        if cand_size in size_to_sigs:
            cand_sha = compute_sha256(candidate)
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
                continue

        # Stage 2: Fast header-only aspect ratio pre-filter + Perceptual dHash
        if Image is None:
            continue

        cand_w, cand_h = read_image_dimensions(candidate)
        if not cand_w or not cand_h:
            continue
        cand_ratio = cand_w / cand_h

        ratio_compatible = [
            sig
            for sig in signatures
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

    return matches
