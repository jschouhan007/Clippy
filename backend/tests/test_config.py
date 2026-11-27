"""Tests for configuration loading and directory resolution."""

from __future__ import annotations

from pathlib import Path

import pytest

from viralcut.core.config import Settings, get_settings, reset_settings_cache


def test_defaults_are_local_only() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.local_only is True
    assert settings.llm_provider == "none"
    assert settings.whisper_model_size == "small"


def test_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIRALCUT_LOG_LEVEL", "debug")
    monkeypatch.setenv("VIRALCUT_LOCAL_ONLY", "false")
    monkeypatch.setenv("VIRALCUT_WHISPER_MODEL_SIZE", "tiny")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.log_level == "DEBUG"  # normalised to upper-case
    assert settings.local_only is False
    assert settings.whisper_model_size == "tiny"


def test_resolved_database_url_defaults_to_app_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path))
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    url = settings.resolved_database_url()
    assert url.startswith("sqlite:///")
    assert url.endswith("viralcut.db")


def test_database_url_explicit_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", "sqlite:///:memory:")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.resolved_database_url() == "sqlite:///:memory:"


def test_get_settings_is_cached() -> None:
    reset_settings_cache()
    assert get_settings() is get_settings()


def test_openrouter_settings_default_to_unset() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.openrouter_api_key is None
    assert settings.openrouter_model == "nvidia/nemotron-3-ultra-550b-a55b:free"
    assert settings.openrouter_base_url == "https://openrouter.ai/api/v1"


def test_openrouter_settings_round_trip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIRALCUT_OPENROUTER_API_KEY", "test-key-not-a-real-secret")
    monkeypatch.setenv("VIRALCUT_OPENROUTER_MODEL", "nvidia/nemotron-3-ultra")
    monkeypatch.setenv("VIRALCUT_OPENROUTER_BASE_URL", "https://example.test/v1")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.openrouter_api_key == "test-key-not-a-real-secret"
    assert settings.openrouter_model == "nvidia/nemotron-3-ultra"
    assert settings.openrouter_base_url == "https://example.test/v1"
    # The round-tripped secret must survive re-serialisation unchanged.
    dumped = settings.model_dump()
    assert dumped["openrouter_api_key"] == "test-key-not-a-real-secret"


def test_vision_defaults_are_offline_safe() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.llm_provider == "none"
    assert settings.llm_api_key is None
    assert settings.local_only is True


def test_fx_settings_defaults() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.fx_enabled is True
    assert settings.fx_seed == 0
    assert settings.hook_enabled is True


def test_fx_settings_env_round_trip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIRALCUT_FX_ENABLED", "false")
    monkeypatch.setenv("VIRALCUT_FX_SEED", "42")
    monkeypatch.setenv("VIRALCUT_HOOK_ENABLED", "false")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.fx_enabled is False
    assert settings.fx_seed == 42
    assert settings.hook_enabled is False
    dumped = settings.model_dump()
    assert dumped["fx_seed"] == 42
