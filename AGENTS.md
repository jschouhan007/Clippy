# ClipForge AI — Persistent Agent Instructions

## Non-Negotiable Rules
1. **Zero-Cost First**: Never introduce required paid APIs, subscription services, or cloud-hosted GPUs.
2. **Never Overwrite Source**: Source videos must never be overwritten, re-encoded in place, or altered.
3. **Engine-Independent Edit Plan**: AI decisions must serialize to a Pydantic `EditPlan` model, never raw shell strings.
4. **Resumable Operations**: Pipeline stages must check `StageCache` and skip completed work.
5. **Windows 11 Compatibility**: All FFmpeg paths must be properly escaped (`escape_ffmpeg_filter_path`).
6. **No Mocking in Production**: Tests may mock external services, but production paths must execute real logic.
