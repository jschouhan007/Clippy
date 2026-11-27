"""Tests for the FX cache addressing (Phase 2, resumability).

:mod:`viralcut.workers.fx_cache` is the resumability hook mandated by
``AGENTS.md``: because the resolver is a pure function of
``(resolver version, style, seed, plan hash, transcript hash)``, a matching
:class:`~viralcut.core.cache.CacheKey` lets a later stage reuse the cached
``FxPlan`` JSON and skip the resolver entirely.
"""

from __future__ import annotations

from pathlib import Path

from tests._fx_fixtures import demo_multi_clip_plan, demo_plan, demo_transcript
from viralcut.core.cache import StageCache
from viralcut.fx.contracts import EditStyle, FxPlan
from viralcut.fx.resolver import RESOLVER_VERSION, resolve_fx_plan
from viralcut.workers.fx_cache import FX_STAGE_NAME, fx_plan_cache_key, fx_scene_cache_key


def test_scene_key_is_stable_and_tagged() -> None:
    plan = demo_plan()
    transcript = demo_transcript()
    first = fx_scene_cache_key(plan, transcript, style=EditStyle.CLEAN, seed=0, clip_id="clip01")
    second = fx_scene_cache_key(plan, transcript, style=EditStyle.CLEAN, seed=0, clip_id="clip01")
    assert first == second
    assert first.stage_name == FX_STAGE_NAME
    assert first.stage_version == RESOLVER_VERSION
    assert first.source_hash == plan.source_hash


def test_scene_key_varies_with_seed_style_and_clip() -> None:
    plan = demo_plan()
    transcript = demo_transcript()
    base = fx_scene_cache_key(plan, transcript, style=EditStyle.CLEAN, seed=0, clip_id="clip01")
    assert base != fx_scene_cache_key(
        plan, transcript, style=EditStyle.CLEAN, seed=1, clip_id="clip01"
    )
    assert base != fx_scene_cache_key(
        plan, transcript, style=EditStyle.PUNCHY, seed=0, clip_id="clip01"
    )
    assert base != fx_scene_cache_key(
        plan, transcript, style=EditStyle.CLEAN, seed=0, clip_id="clip02"
    )


def test_plan_key_is_stable_and_seed_sensitive() -> None:
    plan = demo_multi_clip_plan()
    transcript = demo_transcript()
    first = fx_plan_cache_key(plan, transcript, style=EditStyle.PUNCHY, seed=0)
    second = fx_plan_cache_key(plan, transcript, style=EditStyle.PUNCHY, seed=0)
    assert first == second
    assert first != fx_plan_cache_key(plan, transcript, style=EditStyle.PUNCHY, seed=9)


def test_plan_key_default_seed_matches_resolver() -> None:
    plan = demo_plan()
    transcript = demo_transcript()
    # With no seed the cache derives the same stable seed as resolve_fx_plan.
    key = fx_plan_cache_key(plan, transcript, style=EditStyle.CINEMATIC)
    explicit = fx_plan_cache_key(
        plan,
        transcript,
        style=EditStyle.CINEMATIC,
        seed=resolve_fx_plan(plan, transcript, style=EditStyle.CINEMATIC).scenes[0].seed,
    )
    assert key == explicit


def test_cache_round_trip_skips_resolver(tmp_path: Path) -> None:
    plan = demo_plan()
    transcript = demo_transcript()
    fx_plan = resolve_fx_plan(plan, transcript, style=EditStyle.PUNCHY, seed=0)
    key = fx_plan_cache_key(plan, transcript, style=EditStyle.PUNCHY, seed=0)

    cache = StageCache(tmp_path)
    assert cache.get(key) is None
    cache.set(key, fx_plan.model_dump(mode="json"))

    loaded = cache.get(key)
    assert loaded is not None
    assert FxPlan.model_validate(loaded).model_dump(mode="json") == fx_plan.model_dump(mode="json")


def test_relative_path_is_json_unders_the_stage(tmp_path: Path) -> None:
    plan = demo_plan()
    transcript = demo_transcript()
    key = fx_scene_cache_key(plan, transcript, style=EditStyle.CLEAN, seed=0, clip_id="clip01")
    relative = key.relative_path()
    assert relative.suffix == ".json"
    assert FX_STAGE_NAME.split(".")[0] in relative.parts[0]
