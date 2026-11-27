"""Lightweight zero-cost local speaker diarization for podcast & interview clips.

Combines transcript pause/turn structure with acoustic spectral & energy
signatures computed directly via ``numpy`` + Python's standard ``wave`` module
on the normalized 16kHz mono audio WAV. When ``pyannote.audio`` is optionally
installed in the environment, callers may extend it cleanly; the default path
runs 100% locally offline with zero external weights required.
"""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from viralcut.core.logging import get_logger
from viralcut.core.schemas import Transcript

__all__ = [
    "DiarizedSegment",
    "SpeakerTurnResult",
    "diarize_transcript",
]

_logger = get_logger("transcription.diarize")


@dataclass(frozen=True)
class DiarizedSegment:
    """A transcript segment annotated with speaker identity."""

    segment_index: int
    start: float
    end: float
    text: str
    speaker_id: str
    speaker_label: str
    confidence: float = 0.7

    def as_dict(self) -> dict[str, Any]:
        return {
            "segment_index": self.segment_index,
            "start": self.start,
            "end": self.end,
            "text": self.text,
            "speaker_id": self.speaker_id,
            "speaker_label": self.speaker_label,
            "confidence": self.confidence,
        }


@dataclass(frozen=True)
class SpeakerTurnResult:
    """Diarization result across the whole transcript."""

    speaker_count: int
    speakers: list[dict[str, Any]]
    segments: list[DiarizedSegment]
    method: str = "acoustic-turn-clustering"

    def as_dict(self) -> dict[str, Any]:
        return {
            "speaker_count": self.speaker_count,
            "speakers": self.speakers,
            "segments": [s.as_dict() for s in self.segments],
            "method": self.method,
        }


def _read_wav_mono(audio_path: Path) -> tuple[np.ndarray, int] | None:
    """Load mono 16-bit PCM WAV samples normalized to [-1, 1]."""
    if not audio_path.is_file():
        return None
    try:
        with wave.open(str(audio_path), "rb") as wf:
            sr = wf.getframerate()
            n_channels = wf.getnchannels()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if n_channels > 1:
            samples = samples.reshape(-1, n_channels).mean(axis=1)
        return samples, sr
    except Exception as exc:
        _logger.debug("Could not read WAV %s for diarization: %s", audio_path, exc)
        return None


def _segment_acoustic_feature(
    samples: np.ndarray,
    sr: int,
    start: float,
    end: float,
) -> np.ndarray | None:
    """Compute a 4-D acoustic timbral/pitch proxy vector for speaker clustering.

    Uses zero-crossing rate, RMS energy, low-band ratio (fundamental weight),
    and spectral centroid estimate using FFT — zero external dependencies beyond numpy.
    """
    i0 = max(0, int(start * sr))
    i1 = min(len(samples), int(end * sr))
    chunk = samples[i0:i1]
    if chunk.size < max(160, sr // 10):
        return None

    # Ignore near-silent tails
    rms = float(np.sqrt(np.mean(chunk * chunk)))
    if rms < 0.004:
        return None

    # 1. Zero-crossing rate (rough pitch / brightness correlate)
    zcr = float(np.mean(np.abs(np.diff(np.signbit(chunk).astype(np.int8)))))

    # 2. Spectral centroid & low-vs-mid energy ratio via windowed FFT
    window_len = min(4096, chunk.size)
    sub = chunk[:window_len] * np.hanning(window_len)
    mag = np.abs(np.fft.rfft(sub)) + 1e-9
    freqs = np.fft.rfftfreq(window_len, d=1.0 / sr)

    total_energy = float(np.sum(mag))
    centroid = float(np.sum(freqs * mag) / total_energy) / 4000.0  # normalize ~[0, 1]
    low_mask = (freqs >= 85.0) & (freqs <= 280.0)
    mid_mask = (freqs > 280.0) & (freqs <= 1200.0)
    low_ratio = float(np.sum(mag[low_mask]) / (np.sum(mag[mid_mask]) + 1e-6))

    return np.array([zcr * 10.0, centroid * 3.0, min(low_ratio, 3.0), min(rms * 10.0, 2.0)], dtype=np.float32)


def _kmeans_2(features: list[np.ndarray]) -> tuple[list[int], float]:
    """Simple deterministic 2-means clustering returning (labels, separation_score)."""
    arr = np.vstack(features)
    mean = arr.mean(axis=0)
    std = np.maximum(arr.std(axis=0), 1e-4)
    normed = (arr - mean) / std

    # Initialize centroids as the two farthest points along first feature spread
    dists_from_mean = np.linalg.norm(normed, axis=1)
    c0_idx = int(np.argmax(dists_from_mean))
    dists_from_c0 = np.linalg.norm(normed - normed[c0_idx], axis=1)
    c1_idx = int(np.argmax(dists_from_c0))

    c0 = normed[c0_idx].copy()
    c1 = normed[c1_idx].copy()
    labels = [0] * len(features)

    for _ in range(12):
        new_labels: list[int] = []
        for row in normed:
            d0 = float(np.linalg.norm(row - c0))
            d1 = float(np.linalg.norm(row - c1))
            new_labels.append(0 if d0 <= d1 else 1)
        if new_labels == labels:
            break
        labels = new_labels
        g0 = normed[[i for i, lbl in enumerate(labels) if lbl == 0]]
        g1 = normed[[i for i, lbl in enumerate(labels) if lbl == 1]]
        if len(g0) > 0:
            c0 = g0.mean(axis=0)
        if len(g1) > 0:
            c1 = g1.mean(axis=0)

    separation = float(np.linalg.norm(c0 - c1))
    return labels, separation


def diarize_transcript(
    transcript: Transcript,
    *,
    audio_path: Path | str | None = None,
    max_speakers: int = 2,
    turn_pause_threshold: float = 0.75,
) -> SpeakerTurnResult:
    """Assign speaker IDs/labels (``Speaker 1``, ``Speaker 2``...) to transcript segments.

    Uses acoustic clustering over the extracted 16kHz WAV when available, and
    falls back cleanly to conversational pause-turn heuristics when audio is absent.
    """
    segments = transcript.segments
    if not segments:
        return SpeakerTurnResult(speaker_count=0, speakers=[], segments=[])

    wav_data = _read_wav_mono(Path(audio_path)) if audio_path else None
    feats: list[np.ndarray | None] = []

    if wav_data is not None:
        samples, sr = wav_data
        for seg in segments:
            feats.append(_segment_acoustic_feature(samples, sr, seg.start, seg.end))
    else:
        feats = [None] * len(segments)

    valid_indices = [i for i, f in enumerate(feats) if f is not None]

    # Decide between multi-speaker acoustic clustering and single/turn heuristic
    assigned_speaker_idx: list[int] = [0] * len(segments)
    method = "turn-pause-heuristic"

    if len(valid_indices) >= 4 and max_speakers >= 2:
        valid_feats = [feats[i] for i in valid_indices if feats[i] is not None]
        labels, separation = _kmeans_2(valid_feats)
        # Check whether separation is meaningful and both clusters have >= 15% share
        count_0 = labels.count(0)
        count_1 = labels.count(1)
        min_share = min(count_0, count_1) / max(1, len(labels))
        if separation >= 1.15 and min_share >= 0.15:
            method = "acoustic-spectral-clustering"
            idx_to_lbl = {idx: lbl for idx, lbl in zip(valid_indices, labels)}
            last_lbl = 0
            for i in range(len(segments)):
                if i in idx_to_lbl:
                    last_lbl = idx_to_lbl[i]
                assigned_speaker_idx[i] = last_lbl
        else:
            # Acoustic profile uniform -> likely single speaker unless explicit turns exist
            assigned_speaker_idx = [0] * len(segments)
    elif len(segments) >= 2:
        # Pause/question-turn heuristic when audio is missing
        curr = 0
        for i in range(1, len(segments)):
            gap = segments[i].start - segments[i - 1].end
            prev_text = (segments[i - 1].text or "").strip()
            if gap >= turn_pause_threshold or (prev_text.endswith("?") and gap >= 0.3):
                curr = (curr + 1) % max(1, max_speakers)
            assigned_speaker_idx[i] = curr

    # Ensure Speaker 1 is assigned to earliest speaker chronologically
    remap: dict[int, int] = {}
    out_segments: list[DiarizedSegment] = []
    speaker_durations: dict[int, float] = {}
    speaker_segs: dict[int, int] = {}

    for seg, raw_spk in zip(segments, assigned_speaker_idx):
        if raw_spk not in remap:
            remap[raw_spk] = len(remap)
        spk_num = remap[raw_spk]
        spk_id = f"speaker_{spk_num + 1}"
        spk_label = f"Speaker {spk_num + 1}"
        dur = max(0.0, seg.end - seg.start)
        speaker_durations[spk_num] = speaker_durations.get(spk_num, 0.0) + dur
        speaker_segs[spk_num] = speaker_segs.get(spk_num, 0) + 1
        out_segments.append(
            DiarizedSegment(
                segment_index=seg.id,
                start=seg.start,
                end=seg.end,
                text=seg.text,
                speaker_id=spk_id,
                speaker_label=spk_label,
                confidence=0.82 if method == "acoustic-spectral-clustering" else 0.55,
            )
        )

    speakers = [
        {
            "speaker_id": f"speaker_{num + 1}",
            "label": f"Speaker {num + 1}",
            "total_seconds": round(speaker_durations[num], 2),
            "segment_count": speaker_segs[num],
        }
        for num in sorted(speaker_durations)
    ]

    _logger.info(
        "Diarization (%s): detected %d speaker(s) across %d segments",
        method, len(speakers), len(out_segments),
    )
    return SpeakerTurnResult(
        speaker_count=len(speakers),
        speakers=speakers,
        segments=out_segments,
        method=method,
    )
