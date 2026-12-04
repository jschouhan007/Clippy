"""Resumable cache addressing for the deterministic FX resolver (Phase 2).

:func:`fx_scene_cache_key` builds a :class:`~viralcut.core.cache.CacheKey` that
fingerprints everything the resolver's output depends on:

* the resolver policy version (:data:`~viralcut.fx.resolver.RESOLVER_VERSION`),
* the :class:`~viralcut.fx.contracts.EditStyle`,
* the user ``seed``,
* a hash of the source :class:`~viralcut.core.schemas.EditPlan`,
* a hash of the :class:`~viralcut.core.schemas.Transcript`.

Because the resolver is a pure function of those inputs, a matching key means the
cached :class:`~viralcut.fx.contracts.FxScene`/``FxPlan`` JSON can be reused
verbatim and the stage skipped - this is the resumability hook required by
``AGENTS.md`` ("pipeline stages must check ``StageCache`` and skip completed
work").

Design notes
------------
* **Dependency-light.** Only :mod:`viralcut.core.hashing` and
  :mod:`viralcut.core.cache` are imported, plus the two Pydantic models. FFmpeg,
  OpenCV and NumPy are never touched, so the key can be computed on a cold,
  offline machine.
* **Windows-friendly.** No path manipulation happens here; :class:`CacheKey`
  sanitises the on-disk segments itself, so ``:\\`` and spaces in a Windows cache
  directory are safe.
* **Canonical.** Hashing uses :func:`viralcut.core.hashing.canonical_json_bytes`
  semantics (sorted keys, compact separators), so key material does not vary with
  dict insertion order or ``PYTHONHASHSEED``.

Typical stage usage::

    key = fx_scene_cache_key(plan, transcript, style=style, seed=seed)
    cached = cache.get(key)
    if cached is not None:
        fx_plan = FxPlan.model_validate(cached)   # skip the resolver
    else:
        fx_plan = resolve_fx_plan(plan, transcript, style=style, seed=seed)
        cache.set(key, fx_plan.model_dump(mode="json"))
"""

from __future__ import annotations

from viralcut.core.cache import CacheKey
from viralcut.core.hashing import hash_payload
from viralcut.fx.contracts import EditStyle
from viralcut.fx.resolver import RESOLVER_VERSION
from viralcut.fx.rng import seed_from

#: Stage identity used for resolver artifacts in :class:`~viralcut.core.cache.StageCache`.
FX_STAGE_NAME = "fx.resolve"

__all__ = [
    "FX_STAGE_NAME",
    "fx_plan_cache_key",
    "fx_scene_cache_key",
]


def _plan_hash(plan_source_hash: str, clip_ids: list[str]) -> str:
    """Return a stable digest of the resolver-relevant parts of an edit plan.

    Only ``source_hash`` and the ordered clip ids influence the resolver (clip
    geometry and captions do not change *which* effects are chosen for a clip id,
    and the clip window is covered by the instruction itself), so the fingerprint
    is deliberately narrow and therefore stable across cosmetic plan edits.
    """
    return hash_payload({"source_hash": plan_source_hash, "clip_ids": list(clip_ids)})


def _transcript_hash(transcript_dump: object) -> str:
    """Return a stable digest of a JSON-mode transcript dump."""
    return hash_payload(transcript_dump)


def fx_scene_cache_key(
    plan: object,
    transcript: object,
    *,
    style: EditStyle | str,
    seed: int,
    clip_id: str,
) -> CacheKey:
    """Return the :class:`CacheKey` addressing one resolved FX scene.

    ``plan`` and ``transcript`` are the Pydantic models; they are dumped in JSON
    mode (and hashed canonically) rather than pickled, so the key is portable and
    reproducible across processes.
    """
    plan_dump = plan.model_dump(mode="json")  # type: ignore[attr-defined]
    transcript_dump = transcript.model_dump(mode="json")  # type: ignore[attr-defined]
    clip_ids = [str(clip["clip_id"]) for clip in plan_dump.get("clips", [])]
    resolved_style = EditStyle(style)

    params = {
        "resolver_version": RESOLVER_VERSION,
        "style": resolved_style.value,
        "seed": int(seed),
        "clip_id": clip_id,
        "width": int(plan_dump.get("width", 1080)),
        "height": int(plan_dump.get("height", 1920)),
        "plan_hash": _plan_hash(str(plan_dump.get("source_hash", "")), clip_ids),
        "transcript_hash": _transcript_hash(transcript_dump),
    }
    return CacheKey.from_params(
        source_hash=str(plan_dump.get("source_hash", "")),
        stage_name=FX_STAGE_NAME,
        stage_version=RESOLVER_VERSION,
        params=params,
    )


def fx_plan_cache_key(
    plan: object,
    transcript: object,
    *,
    style: EditStyle | str,
    seed: int | None = None,
) -> CacheKey:
    """Return the :class:`CacheKey` addressing the whole resolved :class:`FxPlan`.

    When ``seed`` is ``None`` the same derivation as
    :func:`viralcut.fx.resolver.resolve_fx_plan` is used (a stable seed derived
    from the plan's ``source_hash`` and style), so keys stay consistent between
    the caching layer and the resolver.
    """
    plan_dump = plan.model_dump(mode="json")  # type: ignore[attr-defined]
    transcript_dump = transcript.model_dump(mode="json")  # type: ignore[attr-defined]
    clip_ids = [str(clip["clip_id"]) for clip in plan_dump.get("clips", [])]
    resolved_style = EditStyle(style)
    source_hash = str(plan_dump.get("source_hash", ""))
    resolved_seed = int(seed) if seed is not None else seed_from(source_hash, resolved_style.value)

    params = {
        "resolver_version": RESOLVER_VERSION,
        "style": resolved_style.value,
        "seed": resolved_seed,
        "plan_hash": _plan_hash(source_hash, clip_ids),
        "transcript_hash": _transcript_hash(transcript_dump),
    }
    return CacheKey.from_params(
        source_hash=source_hash,
        stage_name=FX_STAGE_NAME,
        stage_version=RESOLVER_VERSION,
        params=params,
    )
