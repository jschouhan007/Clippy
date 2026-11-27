"""Quality-assurance package: clip validation + the resumable QA stage.

Public surface:

* :mod:`viralcut.quality.validator` — :func:`validate_clip` producing a
  :class:`~viralcut.core.schemas.QAReport`, plus :class:`QASpec` and
  :func:`measure_mean_volume`.
* :mod:`viralcut.quality.reframe_check` — :func:`check_reframe` and
  :class:`ReframeCheckConfig`, the pure reframe-quality checks folded into the
  report by :func:`validate_clip`.
* :mod:`viralcut.quality.stage` — the ``QAStage`` pipeline stage writing a QA
  report artifact and persisting a pass/fail summary.
"""

from __future__ import annotations

from viralcut.quality.reframe_check import ReframeCheckConfig, check_reframe
from viralcut.quality.stage import QAClipSummary, QAResult, QAStage
from viralcut.quality.validator import QASpec, measure_mean_volume, validate_clip

__all__ = [
    "QAClipSummary",
    "QAResult",
    "QASpec",
    "QAStage",
    "ReframeCheckConfig",
    "check_reframe",
    "measure_mean_volume",
    "validate_clip",
]
