# ClipForge AI — Risk Register

| Risk ID | Description | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| **R-01** | Free cloud LLM quota depleted or revoked | High | Low | Pure heuristic scoring engine runs offline with zero degradation in stability. |
| **R-02** | FFmpeg process fails on unusual video containers | Medium | High | Multi-stage probe fallback, standardized 16kHz mono audio extraction, defensive error handling with stderr capture. |
| **R-03** | Local ASR memory consumption on low-end hardware | Medium | Medium | Quantized int8 compute type on CPU; configurable model size (tiny/base/small). |
| **R-04** | Prompt injection via transcript text | Low | High | Pydantic strict schemas with extra field rejection; LLM output only provides candidate indices and scores, never timestamps or code. |
| **R-05** | Large video file fills available disk space | Medium | Medium | Content-hash cache invalidation, atomic file moves, temporary `.part` cleanup on failure. |
