# ClipCat AI — Cost Ledger

> Single source of truth for external service costs, quotas, and limits.
> Requirement: Zero mandatory paid services. Full pipeline runs 100% offline.

| Service / Provider | Purpose | Free Tier / Limits | Cost / Obligation | Last Verified | Status |
|---|---|---|---|---|---|
| **Local FFmpeg** | Transcode, scale, crop, captions | Unlimited (local CPU/GPU) | $0.00 (LGPL/GPL) | 2026-11-23 | Active (Default) |
| **faster-whisper** | Speech recognition | Unlimited (local CPU/CUDA) | $0.00 (MIT) | 2026-11-23 | Active (Default) |
| **Heuristic Scorer** | Deterministic clip ranking | Unlimited (local CPU) | $0.00 (Internal) | 2026-11-23 | Active (Default) |
| **SQLite** | Metadata persistence | Unlimited (local disk) | $0.00 (Public Domain) | 2026-11-23 | Active (Default) |
| **Ollama** | Optional local LLM | Unlimited (local hardware) | $0.00 (MIT) | 2026-11-23 | Optional |
| **OpenRouter (NVIDIA Nemotron)** | Optional hosted LLM assistant (`llm_provider=openrouter` & `/api/ai/nemotron`) | Free tier / user-supplied `OPENROUTER_API_KEY` | \$0.00 (Optional; local heuristic fallback active) | 2026-12-03 | Optional |
| **Groq / Gemini / DeepSeek** | Optional hosted LLM / Whisper | Free tier rate limits vary | \$0.00 (User-supplied key) | 2026-12-03 | Optional |

### Cost Guardrails & Local Fallback
- Remote transmission is hard-blocked when `VIRALCUT_LOCAL_ONLY=true` in both the Python LLM router (`viralcut.intelligence.llm_router`) and Next.js `/api/ai/nemotron` route (HTTP `409`).
- All AI ranking (`viralcut.intelligence.scoring_rules`) and timeline effect direction (`viralcut.fx.ai_director`) have deterministic offline local fallbacks so hosted keys (OpenRouter/Groq/etc.) are strictly optional.
- No telemetry or background phone-home calls.
