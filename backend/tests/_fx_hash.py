"""Perceptual image hashing helpers for the FX render golden test (Phase 2).

The FFmpeg-backed integration test (:mod:`tests.test_fx_render_golden`) renders a
couple of frames and needs a *tolerance-based* comparison rather than a
byte-for-byte one: encoders and colour conversions are stable in structure but not
bit-exact across builds. This module provides three tiny, dependency-light
primitives:

* :func:`to_grayscale` - collapse raw ``RGB24`` pixels (as FFmpeg emits them with
  ``-pix_fmt rgb24``) into a 2-D luma plane,
* :func:`downscale` - box-average that plane to a small ``size x size`` grid,
* :func:`average_hash` / :func:`dhash` - the classic aHash / dHash bit strings, as
  integers, plus :func:`hamming_distance` to compare two hashes.

Only :mod:`numpy` is used, so this works on a cold machine with no Pillow,
OpenCV or ``scikit-image`` present. Nothing here depends on the FX contracts - it
is pure array maths authored for this repository (no SupoClip fixture or image is
referenced).
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

#: ITU-R BT.601 luma weights (the usual "perceptual" grey conversion).
_LUMA_WEIGHTS = np.array([0.299, 0.587, 0.114], dtype=np.float64)

__all__ = [
    "average_hash",
    "dhash",
    "downscale",
    "hamming_distance",
    "hex64",
    "perceptual_hash",
    "to_grayscale",
]


def to_grayscale(
    pixels: NDArray[np.uint8] | NDArray[np.floating] | list[int],
    width: int,
    height: int,
) -> NDArray[np.float64]:
    """Return a ``(height, width)`` float luma plane from raw pixel bytes.

    Accepts a flat ``H*W*3`` RGB buffer (the shape FFmpeg writes for
    ``-pix_fmt rgb24``), a flat ``H*W`` mono buffer, or an already shaped
    ``H*W*C`` / ``H*W`` array. Channels beyond the first three are ignored, and a
    single-channel input is passed through.
    """
    arr = np.asarray(pixels, dtype=np.float64)
    if arr.ndim == 1:
        if arr.size == height * width * 3:
            arr = arr.reshape(height, width, 3)
        elif arr.size == height * width:
            arr = arr.reshape(height, width)
        else:
            raise ValueError(
                f"buffer of {arr.size} values cannot map to {width}x{height} frame."
            )
    if arr.ndim == 3:
        arr = arr[..., :3] @ _LUMA_WEIGHTS if arr.shape[-1] >= 3 else arr[..., 0]
    return arr.reshape(height, width)


def downscale(gray: NDArray[np.float64], size: int) -> NDArray[np.float64]:
    """Box-average ``gray`` to a ``size x size`` grid (edge-clamped)."""
    if size <= 0:
        raise ValueError("size must be positive.")
    height, width = gray.shape
    if height == 0 or width == 0:
        return np.zeros((size, size), dtype=np.float64)

    y_edges = np.linspace(0, height, size + 1).astype(int)
    x_edges = np.linspace(0, width, size + 1).astype(int)
    result = np.zeros((size, size), dtype=np.float64)
    for row in range(size):
        y0 = int(y_edges[row])
        y1 = min(max(int(y_edges[row + 1]), y0 + 1), height)
        for col in range(size):
            x0 = int(x_edges[col])
            x1 = min(max(int(x_edges[col + 1]), x0 + 1), width)
            block = gray[y0:y1, x0:x1]
            result[row, col] = float(block.mean()) if block.size else 0.0
    return result


def _pack_bits(bits: NDArray[np.bool_]) -> int:
    """Pack a boolean array into an integer, most-significant bit first."""
    value = 0
    for bit in bits.flatten():
        value = (value << 1) | int(bool(bit))
    return value


def average_hash(gray: NDArray[np.float64], size: int = 8) -> int:
    """Return the ``size x size`` average hash (aHash) of ``gray`` as an int."""
    small = downscale(gray, size)
    return _pack_bits(small > small.mean())


def dhash(gray: NDArray[np.float64], size: int = 8) -> int:
    """Return the difference hash (dHash) of ``gray`` as an int.

    Compares each pixel with its right-hand neighbour on a ``size x (size + 1)``
    grid, giving ``size * size`` bits - robust to brightness shifts.
    """
    small = downscale(gray, size + 1)
    return _pack_bits(small[:, 1:] > small[:, :-1])


def hamming_distance(a: int, b: int) -> int:
    """Return the number of differing bits between two integer hashes."""
    return int((a ^ b).bit_count())


def perceptual_hash(
    pixels: NDArray[np.uint8] | NDArray[np.floating] | list[int],
    width: int,
    height: int,
    *,
    size: int = 8,
) -> tuple[int, int]:
    """Return ``(average_hash, dhash)`` for a raw frame in one call."""
    gray = to_grayscale(pixels, width, height)
    return average_hash(gray, size), dhash(gray, size)


def hex64(value: int) -> str:
    """Return ``value`` as a zero-padded 16-hex-digit string (stable labelling)."""
    return f"{value:016x}"
