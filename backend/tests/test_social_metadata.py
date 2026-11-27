"""Tests for AI Social Media Metadata Generator."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from viralcut.core.config import Settings
from viralcut.intelligence.metadata import SocialMetadata, generate_social_metadata


def test_generate_social_metadata_offline_fallback():
    settings = Settings(local_only=True, llm_provider="none")
    result = generate_social_metadata(
        "Never give up on your dreams because persistence beats talent every single time.",
        settings,
    )

    assert isinstance(result, SocialMetadata)
    assert result.model == "heuristic-fallback"
    assert len(result.titles) == 3
    assert result.hook_overlay != ""
    assert len(result.hashtags) >= 5


@patch("httpx.Client")
def test_generate_social_metadata_llm_success(mock_client_cls):
    settings = Settings(
        local_only=False,
        llm_provider="openai-compatible",
        llm_base_url="https://api.groq.com/openai/v1",
        llm_model="openai/gpt-oss-120b",
        llm_api_key="gsk_test123",
    )

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "choices": [
            {
                "message": {
                    "content": (
                        '{"titles":["Persistence Beats Talent","The Secret to Winning","Why You Must Keep Going"],'
                        '"hook_overlay":"NEVER GIVE UP!","description":"Here is why persistence always wins. #success",'
                        '"hashtags":["#shorts","#success","#mindset","#motivation"]}'
                    )
                }
            }
        ]
    }

    mock_client = MagicMock()
    mock_client.post.return_value = mock_response
    mock_client_cls.return_value.__enter__.return_value = mock_client

    result = generate_social_metadata(
        "Persistence beats talent every single time.",
        settings,
    )

    assert result.model == "openai/gpt-oss-120b"
    assert len(result.titles) == 3
    assert result.titles[0] == "Persistence Beats Talent"
    assert result.hook_overlay == "NEVER GIVE UP!"
    assert "#shorts" in result.hashtags
