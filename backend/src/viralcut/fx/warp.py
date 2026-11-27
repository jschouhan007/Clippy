"""Time-warp translation: :class:`WarpPlan` -> FFmpeg ``trim``/``setpts``/``atempo``.

The FX layer describes the E -> F transform as pure data
(:class:`~viralcut.fx.contracts.WarpPlan`: rate segments plus freezes). This module
is the *rendering* bridge: it turns that data into deterministic FFmpeg filter
fragments so the finished clip actually plays back faster/slower or holds a frame.

Two representations are produced:

* :func:`rate_filter_expression` - the piecewise ``F(T)`` math as a single FFmpeg
  expression. It is the exact counterpart of
  :func:`viralcut.fx.clocks.e_to_f` and exists so the math can be unit-tested
  independently of any encoder.
* :func:`build_video_warp_complex` / :func:`build_audio_warp_complex` - concrete
  ``filter_complex`` chains that *split* the source stream, trim each E segment,
  apply ``setpts`` / ``atempo`` (or hold a cloned frame / silence for a freeze)
  and ``concat`` the pieces back together. Video and audio are built from the
  same :func:`warp_segments` list, so they stay perfectly in sync.

Everything here is pure and dependency-free (no FFmpeg import, no I/O). Numeric
literals only are emitted, so there are no Windows path-escaping concerns in this
module.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from viralcut.fx.clocks import e_to_f
from viralcut.fx.contracts import WarpPlan

__all__ = [
    "WARP_VERSION",
    "WarpSegment",
    "build_audio_warp_complex",
    "build_setpts_expression",
    "build_video_warp_complex",
    "rate_filter_expression",
    "total_f_duration",
    "warp_segments",
]

#: Version of the warp translation policy (bumped when output changes).
WARP_VERSION = "1.0"

#: ``atempo`` only accepts factors in this inclusive range per instance.
_ATEMPO_MIN = 0.5
_ATEMPO_MAX = 2.0

#: How long a slice of the source is cloned to seed a freeze (seconds).
_FREEZE_SAMPLE = 0.04


@dataclass(frozen=True)
class WarpSegment:
    """One contiguous E-clock region and how it maps onto the F clock.

    A *rate* region ``[e_start, e_end)`` plays at ``rate`` (``rate == 1.0`` is a
    pass-through). A *freeze* region has ``e_start == e_end`` and ``hold_f > 0``:
    it consumes no E-time but injects ``hold_f`` F-seconds.
    """

    e_start: float
    e_end: float
    rate: float = 1.0
    hold_f: float = 0.0

    @property
    def is_freeze(self) -> bool:
        """Return ``True`` when this segment holds a single frame."""
        return self.hold_f > 0.0

    @property
    def is_identity(self) -> bool:
        """Return ``True`` when this segment changes nothing at all."""
        return not self.is_freeze and self.rate == 1.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def warp_segments(warp: WarpPlan | None, duration_e: float) -> list[WarpSegment]:
    """Return an ordered, gap-free list of :class:`WarpSegment` covering the clip.

    Regions outside any rate span are emitted as identity segments so the
    concatenation in :func:`build_video_warp_complex` reconstructs the full clip.
    Freezes are emitted at their E anchor as zero-length, held segments. Rate
    spans are clamped to ``[0, duration_e]``; out-of-range freezes are dropped.
    """
    total = max(0.0, float(duration_e))
    if warp is None or total <= 0.0:
        return [WarpSegment(0.0, total)]

    # Sort rate segments cleanly and split around any enclosed FreezeSpans so
    # rate segments and freezes stay strictly ordered in E time.
    rates = sorted(
        (
            (_clamp(float(s.e_start), 0.0, total), _clamp(float(s.e_end), 0.0, total), float(s.rate))
            for s in warp.rate_segments
        ),
        key=lambda r: r[0],
    )
    freezes = sorted(
        (
            (_clamp(float(f.at_e), 0.0, total), float(f.hold_f))
            for f in warp.freezes
            if float(f.hold_f) > 0.0
        ),
        key=lambda f: f[0],
    )

    events: list[tuple[float, int, tuple[Any, ...]]] = []
    for r_start, r_end, rate in rates:
        if r_end <= r_start:
            continue
        cur_s = r_start
        for f_at, _ in freezes:
            if cur_s < f_at < r_end:
                events.append((cur_s, 1, ("rate", cur_s, f_at, rate)))
                cur_s = f_at
        if cur_s < r_end:
            events.append((cur_s, 1, ("rate", cur_s, r_end, rate)))

    for f_at, hold_f in freezes:
        if f_at < total:
            events.append((f_at, 0, ("freeze", f_at, hold_f)))

    events.sort(key=lambda item: (item[0], item[1]))

    out: list[WarpSegment] = []
    cursor = 0.0
    for _anchor, _order, item in events:
        if item[0] == "rate":
            _, start, end, rate = item
            start = max(cursor, start)
            if cursor < start:
                out.append(WarpSegment(cursor, start))
            if end > start:
                out.append(WarpSegment(start, end, rate=rate))
                cursor = end
        else:
            _, point, hold_f = item
            if point > cursor:
                out.append(WarpSegment(cursor, point))
                cursor = point
            if point < total and hold_f > 0.0:
                out.append(WarpSegment(point, point, hold_f=hold_f))

    if cursor < total:
        out.append(WarpSegment(cursor, total))
    return out or [WarpSegment(0.0, total)]


def _rate_only_expression(warp: WarpPlan, var: str) -> str:
    """Return the piecewise F(T) expression for rate spans only."""
    branches: list[tuple[float, str]] = []
    cursor_e = 0.0
    cursor_f = 0.0
    for seg in sorted(warp.rate_segments, key=lambda item: item.e_start):
        if seg.e_start > cursor_e:
            branches.append(
                (seg.e_start, f"({var}-{cursor_e:.6f}+{cursor_f:.6f})")
            )
            cursor_f += seg.e_start - cursor_e
            cursor_e = seg.e_start
        branches.append(
            (
                seg.e_end,
                f"(({var}-{seg.e_start:.6f})/{seg.rate:.6f}+{cursor_f:.6f})",
            )
        )
        cursor_f += (seg.e_end - seg.e_start) / seg.rate
        cursor_e = seg.e_end

    expr = f"({var}-{cursor_e:.6f}+{cursor_f:.6f})"
    for bound, sub in reversed(branches):
        expr = f"if(lt({var},{bound:.6f}),{sub},{expr})"
    return expr


def rate_filter_expression(warp: WarpPlan | None, var: str = "T") -> str | None:
    """Return a single FFmpeg expression implementing ``F(T)`` or ``None``.

    ``None`` is returned for an absent/identity warp so callers can skip the
    filter entirely. Freezes are folded in as ``+ hold * gte(T, at_e)`` so the
    expression matches :func:`viralcut.fx.clocks.e_to_f` exactly.
    """
    if warp is None or warp.is_identity():
        return None
    expr = _rate_only_expression(warp, var)
    for freeze in sorted(warp.freezes, key=lambda item: item.at_e, reverse=True):
        expr = f"({expr}+{freeze.hold_f:.6f}*gte({var},{freeze.at_e:.6f}))"
    return expr


def build_setpts_expression(warp: WarpPlan | None) -> str | None:
    """Return the inner ``setpts`` expression (alias of :func:`rate_filter_expression`)."""
    return rate_filter_expression(warp, var="PTS")


def total_f_duration(warp: WarpPlan | None, duration_e: float) -> float:
    """Return the F-clock duration of an E duration under ``warp``."""
    return round(float(e_to_f(max(0.0, float(duration_e)), warp)), 6)


def _atempo(rate: float) -> float:
    return _clamp(float(rate), _ATEMPO_MIN, _ATEMPO_MAX)


def build_video_warp_complex(
    warp: WarpPlan | None,
    duration_e: float,
    *,
    in_label: str = "0:v",
    out_label: str = "vwarp",
) -> list[str]:
    """Return ``filter_complex`` chains that time-warp a video stream.

    The chains split ``in_label`` into one branch per :func:`warp_segments` entry,
    trim/rescale each branch and concatenate them onto ``out_label``. An identity
    warp yields a single ``null`` pass-through chain so callers can always use the
    result safely.
    """
    total = max(0.0, float(duration_e))
    segments = warp_segments(warp, total)
    if warp is None or warp.is_identity():
        return [f"[{in_label}]null[{out_label}]"]

    count = len(segments)
    src_labels = [f"vsrc{i}" for i in range(count)]
    chains: list[str] = [
        f"[{in_label}]split={count}" + "".join(f"[{label}]" for label in src_labels)
    ]
    out_labels: list[str] = []
    for index, (segment, src) in enumerate(zip(segments, src_labels, strict=True)):
        label = f"vseg{index}"
        out_labels.append(label)
        if segment.is_freeze:
            start = round(segment.e_start, 6)
            end = round(min(total, segment.e_start + _FREEZE_SAMPLE), 6)
            hold = round(segment.hold_f, 6)
            chains.append(
                f"[{src}]trim=start={start}:end={end},setpts=PTS-STARTPTS,"
                f"tpad=stop_mode=clone:stop_duration={hold}[{label}]"
            )
        else:
            start = round(segment.e_start, 6)
            end = round(segment.e_end, 6)
            if segment.rate == 1.0:
                chains.append(
                    f"[{src}]trim=start={start}:end={end},"
                    f"setpts=PTS-STARTPTS[{label}]"
                )
            else:
                chains.append(
                    f"[{src}]trim=start={start}:end={end},"
                    f"setpts=(PTS-STARTPTS)/{segment.rate:.6f}[{label}]"
                )

    if count == 1:
        chains.append(f"[{out_labels[0]}]null[{out_label}]")
    else:
        joined = "".join(f"[{label}]" for label in out_labels)
        chains.append(f"{joined}concat=n={count}:v=1:a=0[{out_label}]")
    return chains


def build_audio_warp_complex(
    warp: WarpPlan | None,
    duration_e: float,
    *,
    in_label: str = "0:a",
    out_label: str = "awarp",
) -> list[str]:
    """Return ``filter_complex`` chains that time-warp an audio stream.

    Rate spans use ``atempo`` (clamped to the codec's supported range) so speech
    stays intelligible; freezes insert the equivalent duration of silence. The
    resulting length matches :func:`total_f_duration`, keeping A/V in sync.
    """
    total = max(0.0, float(duration_e))
    segments = warp_segments(warp, total)
    if warp is None or warp.is_identity():
        return [f"[{in_label}]anull[{out_label}]"]

    count = len(segments)
    src_labels = [f"asrc{i}" for i in range(count)]
    chains: list[str] = [
        f"[{in_label}]asplit={count}" + "".join(f"[{label}]" for label in src_labels)
    ]
    out_labels: list[str] = []
    for index, (segment, src) in enumerate(zip(segments, src_labels, strict=True)):
        label = f"aseg{index}"
        out_labels.append(label)
        if segment.is_freeze:
            hold = round(segment.hold_f, 6)
            chains.append(
                f"[{src}]atrim=start=0:end=0.001,asetpts=PTS-STARTPTS,"
                f"volume=0,apad=pad_dur={hold},atrim=start=0:end={hold}[{label}]"
            )
        else:
            start = round(segment.e_start, 6)
            end = round(segment.e_end, 6)
            if segment.rate == 1.0:
                chains.append(
                    f"[{src}]atrim=start={start}:end={end},"
                    f"asetpts=PTS-STARTPTS[{label}]"
                )
            else:
                chains.append(
                    f"[{src}]atrim=start={start}:end={end},"
                    f"asetpts=PTS-STARTPTS,atempo={_atempo(segment.rate):.6f}[{label}]"
                )

    if count == 1:
        chains.append(f"[{out_labels[0]}]anull[{out_label}]")
    else:
        joined = "".join(f"[{label}]" for label in out_labels)
        chains.append(f"{joined}concat=n={count}:v=0:a=1[{out_label}]")
    return chains
