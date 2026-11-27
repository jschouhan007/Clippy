# ClipForge AI — Cost Ledger

> Single source of truth for external service costs, quotas, and limits.
> Requirement: Zero mandatory paid services. Full pipeline runs 100% offline.

| Service / Provider | Purpose | Free Tier / Limits | Cost / Obligation | Last Verified | Status |
|---|---|---|---|---|---|
| **Local FFmpeg** | Transcode, scale, crop, captions | Unlimited (local CPU/GPU) | $0.00 (LGPL/GPL) | 2026-11-23 | Active (Default) |
| **faster-whisper** | Speech recognition | Unlimited (local CPU/CUDA) | $0.00 (MIT) | 2026-11-23 | Active (Default) |
| **Heuristic Scorer** | Deterministic clip ranking | Unlimited (local CPU) | $0.00 (Internal) | 2026-11-23 | Active (Default) |
| **SQLite** | Metadata persistence | Unlimited (local disk) | $0.00 (Public Domain) | 2026-11-23 | Active (Default) |
| **Ollama** | Optional local LLM | Unlimited (local hardware) | $0.00 (MIT) | 2026-11-23 | Optional |
| **Groq API** | Optional cloud LLM | Free tier rate limits vary | $0.00 (User-supplied key) | 2026-11-23 | Optional |
| **DeepSeek API** | Optional OpenAI-compat | Free quota depends on route | $0.00 (User-supplied key) | 2026-11-23 | Optional |

### Cost Guardrails
- Remote transmission is hard-blocked when `VIRALCUT_LOCAL_ONLY=true`.
- No telemetry or background phone-home calls.
