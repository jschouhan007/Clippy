"""Dedicated OpenRouter NVIDIA Nemotron 3.5 Super VL (free) multimodal client.

Strictly separated from text-only ``LLMRouter``. Never sends audio, face crops, or
frames blocked by the privacy gate, and rejects responses containing unknown frame
indices, malformed JSON, or identity/sensitive attribute inferences.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from viralcut.core.config import Settings
from viralcut.core.logging import get_logger, redact_secrets
from viralcut.intelligence.llm import _extract_json
from viralcut.intelligence.visual_analysis import (
    VISUAL_ANALYSIS_VERSION,
    VISUAL_PROMPT_VERSION,
    AnalyzedFrameResult,
    SampledVisualFrame,
    VisualAnalysisArtifact,
    VisualObservationItem,
    contains_prohibited_identity_claim,
)
from viralcut.narration.providers.base import parse_retry_after
from viralcut.providers.errors import (
    ProviderCancelledError,
    ProviderConfigError,
    ProviderMalformedResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    classify_http_status,
)
from viralcut.providers.health import DEFAULT_NEMOTRON_MODEL, ProviderState, record_provider_outcome

_logger = get_logger("intelligence.providers.openrouter_vision")

_VISUAL_SYSTEM_PROMPT = (
    "You are a factual video scene analyst helping an editing pipeline understand non-personal visual context. "
    "Describe ONLY visible objects, setting, general physical actions, shot composition, and visual continuity. "
    "STRICT RULES: "
    "1. NEVER identify people, guess names, infer personal identity, age, race/ethnicity, religion, or sensitive attributes. "
    "2. NEVER invent timestamps or describe frames not shown. Reference ONLY the exact integer frame_index values supplied. "
    "3. Return strictly valid JSON matching the requested schema and nothing else."
)


class _RawObs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = Field(..., min_length=2, max_length=240)
    category: str = "action_or_scene"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class _RawFrameOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    frame_index: int = Field(ge=0)
    observations: list[_RawObs] = Field(default_factory=list, max_length=8)
    composition: str = Field(default="", max_length=80)
    salient_objects: list[str] = Field(default_factory=list, max_length=12)
    visual_continuity_notes: list[str] = Field(default_factory=list, max_length=6)


class _RawVisualResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    frames: list[_RawFrameOut] = Field(default_factory=list, max_length=32)
    summary: str = Field(default="", max_length=600)
    limitations: list[str] = Field(default_factory=list, max_length=10)


class OpenRouterNemotronVisionClient:
    """Multimodal HTTP client calling OpenRouter ``/chat/completions`` with ``nvidia/nemotron-3.5-super-vl:free``."""

    provider_id = "openrouter_nemotron"

    def analyze_frames(
        self,
        frames: list[SampledVisualFrame],
        *,
        settings: Settings,
        source_hash: str,
        transcript_excerpt: str = "",
        skipped_privacy_count: int = 0,
        cancel_check: Any = None,
        progress_callback: Any = None,
    ) -> VisualAnalysisArtifact:
        """Analyze permitted non-face frames sequentially in bounded mini-batches."""
        import time

        if settings.local_only:
            raise ProviderConfigError("local_only=True blocks OpenRouter Nemotron visual requests", provider_id=self.provider_id)
        if not frames:
            raise ProviderConfigError("No permitted non-face frames supplied to visual client", provider_id=self.provider_id)

        api_key = settings.resolved_openrouter_api_key()
        if not api_key:
            raise ProviderConfigError("VIRALCUT_OPENROUTER_API_KEY is not configured", provider_id=self.provider_id)

        model = settings.visual_model or settings.openrouter_model or DEFAULT_NEMOTRON_MODEL
        batch_size = max(1, min(8, int(getattr(settings, "visual_batch_size", 4) or 4)))
        batches = [frames[i : i + batch_size] for i in range(0, len(frames), batch_size)]
        total_batches = len(batches)

        all_out_frames: list[AnalyzedFrameResult] = []
        batch_summaries: list[str] = []
        all_limitations: list[str] = []
        batches_done = 0
        last_req_id: str | None = None
        total_sent = 0

        for b_idx, chunk in enumerate(batches):
            if cancel_check and cancel_check():
                raise ProviderCancelledError(provider_id=self.provider_id)
            if b_idx > 0:
                time.sleep(0.35)

            prior_summary = batch_summaries[-1][:220] if batch_summaries else ""
            try:
                out_f, b_sum, b_lim, req_id = self._analyze_single_batch(
                    chunk,
                    batch_num=b_idx + 1,
                    total_batches=total_batches,
                    prior_summary=prior_summary,
                    settings=settings,
                    api_key=api_key,
                    model=model,
                    transcript_excerpt=transcript_excerpt,
                    cancel_check=cancel_check,
                )
            except ProviderCancelledError:
                raise
            except Exception as exc:
                # If earlier batches already succeeded, return partial verified observations rather than discarding them
                if batches_done > 0:
                    all_limitations.append(
                        redact_secrets(f"Batch {b_idx + 1}/{total_batches} stopped early ({exc}); kept prior {batches_done} batch(es).")[:160]
                    )
                    break
                raise

            all_out_frames.extend(out_f)
            if b_sum:
                batch_summaries.append(b_sum)
            all_limitations.extend(b_lim)
            if req_id:
                last_req_id = req_id
            batches_done += 1
            total_sent += len(chunk)

            if progress_callback:
                try:
                    progress_callback(batches_done, total_batches, total_sent)
                except Exception:
                    pass

        joined_summary = " ".join(batch_summaries).strip()[:600]
        if contains_prohibited_identity_claim(joined_summary):
            joined_summary = "Visual sequence observations summarized without identity claims."

        record_provider_outcome(
            self.provider_id,
            ProviderState.AVAILABLE,
            reason=f"Analyzed {total_sent} non-face frames in {batches_done}/{total_batches} batch(es) via {model}",
        )
        return VisualAnalysisArtifact(
            status="completed",
            skip_reason=None,
            provider=self.provider_id,
            model=model,
            prompt_version=VISUAL_PROMPT_VERSION,
            analysis_version=VISUAL_ANALYSIS_VERSION,
            source_hash=source_hash,
            frames_sent=total_sent,
            frames_skipped_privacy=skipped_privacy_count,
            batches_completed=batches_done,
            batches_total=total_batches,
            summary=joined_summary,
            limitations=all_limitations[:10],
            frames=all_out_frames,
            request_id=last_req_id,
        )

    def _analyze_single_batch(
        self,
        frames: list[SampledVisualFrame],
        *,
        batch_num: int,
        total_batches: int,
        prior_summary: str,
        settings: Settings,
        api_key: str,
        model: str,
        transcript_excerpt: str,
        cancel_check: Any = None,
    ) -> tuple[list[AnalyzedFrameResult], str, list[str], str | None]:
        import httpx

        base_url = (settings.openrouter_base_url or "https://openrouter.ai/api/v1").rstrip("/")
        timeout = max(10.0, float(settings.visual_request_timeout_seconds or 90.0))

        valid_indices = {f.frame_index: f for f in frames}
        prior_ctx = f"\nPrevious batch summary: {prior_summary}" if prior_summary else ""
        content_parts: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": (
                    f"Analyze batch {batch_num}/{total_batches} ({len(frames)} frames) strictly by integer frame_index. "
                    f"Transcript context excerpt (text only): {transcript_excerpt[:800] or '(none)'}{prior_ctx}\n"
                    "Return JSON exactly matching:\n"
                    '{"frames":[{"frame_index":0,"observations":[{"description":"...","category":"action_or_scene","confidence":0.5}],'
                    '"composition":"medium shot","salient_objects":["..."],"visual_continuity_notes":[]}],'
                    '"summary":"...","limitations":[]}\n'
                    f"Valid frame_index values: {sorted(valid_indices.keys())}."
                ),
            }
        ]
        for frame in frames:
            content_parts.append({"type": "text", "text": f"Frame index {frame.frame_index}:"})
            content_parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{frame.jpeg_b64}"},
                }
            )

        payload: dict[str, Any] = {
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _VISUAL_SYSTEM_PROMPT},
                {"role": "user", "content": content_parts},
            ],
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://clippy.local",
            "X-Title": "Clippy AI Studio",
        }

        if cancel_check and cancel_check():
            raise ProviderCancelledError(provider_id=self.provider_id)

        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(f"{base_url}/chat/completions", json=payload, headers=headers)
                if resp.status_code == 400 and "response_format" in payload:
                    fallback = {k: v for k, v in payload.items() if k != "response_format"}
                    resp = client.post(f"{base_url}/chat/completions", json=fallback, headers=headers)
        except httpx.TimeoutException as exc:
            record_provider_outcome(self.provider_id, ProviderState.ERROR, reason="Nemotron visual request timed out")
            raise ProviderTimeoutError(f"OpenRouter Nemotron timeout: {exc}", provider_id=self.provider_id) from exc
        except httpx.HTTPError as exc:
            record_provider_outcome(self.provider_id, ProviderState.ERROR, reason="OpenRouter Nemotron connection error")
            raise ProviderUnavailableError(redact_secrets(f"OpenRouter Nemotron network error: {exc}"), provider_id=self.provider_id) from exc

        req_id = resp.headers.get("x-request-id") or resp.headers.get("X-Request-Id")
        if resp.status_code >= 400:
            retry_after = parse_retry_after(resp.headers)
            err = classify_http_status(self.provider_id, resp.status_code, detail=resp.text, retry_after=retry_after)
            state = ProviderState.RATE_LIMITED if resp.status_code == 429 else ProviderState.ERROR
            record_provider_outcome(
                self.provider_id,
                state,
                reason=err.sanitized_message,
                cooldown_seconds=(retry_after or 45.0) if resp.status_code == 429 else None,
            )
            raise err

        try:
            outer = resp.json()
            raw_content = str(outer["choices"][0]["message"]["content"])
            parsed_json = json.loads(_extract_json(raw_content))
            validated = _RawVisualResponse.model_validate(parsed_json)
        except Exception as exc:
            record_provider_outcome(self.provider_id, ProviderState.ERROR, reason="Malformed Nemotron JSON response")
            raise ProviderMalformedResponseError(
                f"Malformed visual response from Nemotron: {exc}",
                provider_id=self.provider_id,
            ) from exc

        allowed_cats = {"action_or_scene", "object", "setting", "composition", "continuity"}
        out_frames: list[AnalyzedFrameResult] = []
        seen_idx: set[int] = set()
        for rf in validated.frames:
            if rf.frame_index not in valid_indices:
                raise ProviderMalformedResponseError(
                    f"Nemotron returned unknown frame_index={rf.frame_index} outside sent set",
                    provider_id=self.provider_id,
                )
            if rf.frame_index in seen_idx:
                continue
            seen_idx.add(rf.frame_index)
            local_frame = valid_indices[rf.frame_index]

            obs_items: list[VisualObservationItem] = []
            for o in rf.observations:
                if contains_prohibited_identity_claim(o.description):
                    continue
                cat = o.category if o.category in allowed_cats else "action_or_scene"
                obs_items.append(
                    VisualObservationItem(
                        description=o.description.strip()[:240],
                        category=cat,  # type: ignore[arg-type]
                        model_reported_confidence=round(float(o.confidence), 3),
                    )
                )

            out_frames.append(
                AnalyzedFrameResult(
                    frame_index=rf.frame_index,
                    t_sec=local_frame.t_sec,
                    observations=obs_items,
                    composition=rf.composition.strip()[:80],
                    salient_objects=[str(x).strip()[:48] for x in rf.salient_objects if str(x).strip()][:12],
                    visual_continuity_notes=[
                        str(x).strip()[:160]
                        for x in rf.visual_continuity_notes
                        if str(x).strip() and not contains_prohibited_identity_claim(str(x))
                    ][:6],
                )
            )

        summary_clean = validated.summary.strip()[:600]
        if contains_prohibited_identity_claim(summary_clean):
            summary_clean = ""
        limitations = [str(x).strip()[:160] for x in validated.limitations if str(x).strip()][:6]
        return out_frames, summary_clean, limitations, req_id
