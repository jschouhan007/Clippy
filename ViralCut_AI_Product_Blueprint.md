# ViralCut AI — Product Blueprint

**Working title:** ViralCut AI  
**Product type:** Local-first, AI-assisted autonomous video editing desktop application  
**Primary outcome:** Turn a 30–60+ minute source video into multiple polished, vertical, sub-60-second videos with minimal manual intervention.  
**Cost target:** No required subscription, paid editing application, paid model, or cloud-rendering service. Optional free-tier LLM API keys may improve selection quality, but the application must have a local fallback.

---

## 1. Product vision

ViralCut AI should not be just another tool that finds timestamps and crops a podcast. It should behave like an autonomous short-form video editor:

1. Understand the source video's spoken content and visual structure.
2. Find self-contained, interesting moments worth turning into clips.
3. Rank candidates and avoid repetitive or contextless selections.
4. Decide how each clip should be edited based on its genre and emotional tone.
5. Create a structured edit plan.
6. Execute the plan with local video, audio, caption, and compositing tools.
7. Render platform-ready videos and run quality checks.
8. Let the user optionally review, correct, and re-render the result.

The user should be able to import a long video, choose a general goal or accept automatic settings, press **Generate Clips**, and receive several ready-to-publish exports.

### Important product promise

The software can estimate which moments and editing treatments are promising. It cannot guarantee that a clip will go viral. “Viral potential” must be presented as a ranking heuristic, not a promise of views or engagement.

## 2. Target use cases

The first release should handle:

- Podcasts and interviews
- Talking-head videos and commentary
- Educational videos, lectures, and tutorials
- Motivational speeches
- Gaming recordings and reactions
- Vlogs and conversations
- Webinars and panel discussions

Start with podcasts, interviews, and talking-head videos. They are easier to process reliably because speech is the primary source of meaning. Add more specialised layouts for gaming, screen recordings, and action footage later.

## 3. Main user workflow

1. **Import:** Select a local MP4, MOV, MKV, WebM, or other supported media file.
2. **Choose output:** For example, 5 clips, 15–60 seconds each, vertical 9:16, 1080 × 1920.
3. **Choose editing mode:** Auto Detect, Podcast, Educational, Cinematic Storytelling, Motivational, Comedy, or Gaming.
4. **Analyse:** Extract media metadata, audio, transcript, word timestamps, scene boundaries, faces, speakers, and audio cues.
5. **Discover:** Generate, score, and de-duplicate candidate moments.
6. **Direct:** Create a per-clip editing plan with framing, captions, pacing, effects, and audio decisions.
7. **Render:** Build the clips locally.
8. **Quality check:** Verify duration, audio, subtitles, framing, and output integrity.
9. **Review/export:** Show a preview gallery. The user can accept everything, edit a clip, or re-render it with another style.

Provide two modes:

- **One-click mode:** Minimal decisions; automatic analysis, selection, editing, and export.
- **Review mode:** Show candidate clips and let the user adjust selection, start/end points, captions, style, and framing before final rendering.

## 4. Feature specification

### 4.1 Media ingestion and project management

- Local file import and drag-and-drop.
- Read metadata using `ffprobe`: duration, codec, resolution, frame rate, rotation, audio streams, and sample rate.
- Support variable frame rate and rotated phone footage.
- Extract audio to a standard analysis format.
- Generate low-resolution proxies and sampled frames for analysis.
- Hash source files and cache completed stages so retries do not repeat expensive work.
- Store projects locally in a predictable folder structure.
- Keep a resumable job queue with progress for every stage.
- Never overwrite the original source file.

### 4.2 Transcription and speech analysis

- Use local speech recognition by default.
- Produce sentence-level and word-level timestamps.
- Detect language and support multilingual/mixed-language audio where the model supports it.
- Start with English, Hindi, and common Hindi-English code-switching as explicit test cases.
- Use voice activity detection to identify speech and long pauses.
- Optional speaker diarization for multi-person recordings.
- Keep uncertainty/confidence values where available.
- Allow transcript correction in the review UI.

Suggested components:

- `faster-whisper` for local transcription and word timestamps.
- `WhisperX` or a separate diarization pipeline as an optional higher-complexity stage.
- `Silero VAD` or the VAD functionality available in the chosen transcription stack.

Do not make diarization mandatory in the MVP. For a single-speaker video, it adds complexity without enough benefit.

### 4.3 Visual analysis

- Scene/shot change detection.
- Sample frames at scene boundaries and at a configurable interval.
- Face detection and face tracking.
- Detect likely single-person, two-person, group, screen-share, gameplay, and presentation layouts.
- Estimate where the important visual subject is located.
- Track the subject over time and smooth crop motion to avoid jitter.
- Detect when a face is absent and use a safe centre crop or content-aware fallback.
- Optional active-speaker estimation by combining speaker turns with face positions; treat this as probabilistic, not guaranteed.

Suggested components:

- PySceneDetect for shot/scene boundaries.
- OpenCV plus a suitable face detector/tracker for framing.
- MediaPipe may be evaluated as one possible face/landmark option; pin compatible versions and test its platform support before choosing it as a dependency.

### 4.4 Candidate moment discovery

The application should first create candidate segments from topic changes, sentence boundaries, scene changes, speaker turns, and audio cues. It should then ask an LLM to assess transcript excerpts and select promising word/sentence ranges.

The LLM should not invent raw timestamps. Give it transcript segment IDs or word indexes and derive exact times from the transcript database. This prevents hallucinated timestamps from creating incorrect cuts.

For every candidate, store:

- Candidate ID and source word/sentence range
- Start and end timestamps derived from the transcript
- Hook/opening line
- Main point or story arc
- Payoff/conclusion
- Required context, if any
- Suggested title
- Suggested genre/editing style
- Selection rationale
- Component scores and overall score
- Warnings, such as abrupt ending or dependence on an earlier explanation

#### Initial ranking model

Use the following as starting weights; calibrate them with real examples rather than treating them as scientifically proven:

| Criterion | Initial weight |
|---|---:|
| Strong opening hook | 20% |
| Complete thought/story and payoff | 20% |
| Emotional or entertainment value | 15% |
| Useful information or insight | 15% |
| Clarity and context independence | 10% |
| Speaker delivery/audio energy | 10% |
| Visual engagement | 5% |
| Fit to requested duration | 5% |

Apply penalties for incomplete sentences, missing setup, unsupported claims, long dead air, excessive overlap with another selected clip, poor audio, and weak visual framing.

Use a hybrid scorer:

- Deterministic signals: transcript completeness, speech rate, silence, duration, overlap, audio energy, scene changes.
- LLM judgement: hook quality, story coherence, value, clarity, emotion, and style recommendation.
- Optional local model judgement: when no API key is configured.

After scoring, perform diversity selection so the final set does not contain five clips about the same sentence or topic. Add overlap suppression and near-duplicate detection.

### 4.5 AI Editing Director

This is the key differentiator. The director converts each selected moment into a structured, machine-readable edit plan. It must never return arbitrary shell commands or executable code.

The plan should include:

- Source in/out points and trim handles
- Output aspect ratio, resolution, and frame rate
- Crop strategy and crop keyframes
- Caption text, word timing, line breaks, and emphasis words
- Shot/layout changes
- Zoom keyframes
- Jump-cut and transition choices
- Text overlays and callouts
- Sound-effect cues
- Background music settings, if enabled
- Audio loudness and ducking settings
- Colour treatment
- Ending treatment and thumbnail frame
- Export settings

All fields must be validated against a strict schema. If the LLM returns invalid JSON, repair once, then use a deterministic fallback. Never allow an invalid plan to stop the whole batch.

### 4.6 Style and trend system

Do not make the first version depend on scraping social media or guessing what is trending today. Create a versioned **Style Pack Library**. Each pack contains visual and editing parameters, not copied video content.

Initial style packs:

1. **Podcast Punchy:** face tracking, clean cuts, high-contrast captions, occasional keyword emphasis, subtle punch-ins.
2. **Clean Educational:** calmer pacing, readable captions, keyword callouts, minimal transitions.
3. **Cinematic Storytelling:** deliberate cuts, restrained typography, cinematic colour treatment, subtle sound design.
4. **Motivational:** strong opening line, emphasis captions, controlled punch-ins, optional music bed.
5. **Comedy/Meme:** tighter pauses, reaction emphasis, short text callouts, carefully timed sound effects.
6. **Gaming Highlights:** gameplay-aware framing, facecam preservation, fast captions, event-focused cuts.
7. **Documentary/Explainer:** clean subtitles, selected supporting visuals, chapter-style callouts.
8. **Minimal Premium:** restrained movement, subtle captions, no unnecessary effects.

The director chooses a pack based on the content and may adjust its parameters per clip. Never apply every effect to every clip. A clean cut is often better than a transition.

Future **Trend Reference Mode**:

- Let a user import a reference short they have rights to use or choose a curated reference.
- Analyse its abstract style: cut frequency, caption placement, typography scale, zoom frequency, use of transitions, colour mood, and audio intensity.
- Save those properties as a new style pack.
- Do not copy the reference video's footage, music, watermark, creator identity, or exact creative assets.

A future trend-discovery feature can be considered only after the main product works. Trend data access and platform APIs can be restricted or change over time.

### 4.7 Automated editing and effects library

Implement effects as reusable, parameterised operations, not a pile of one-off LLM instructions.

**Editing operations:**

- Hard cuts, jump cuts, and silence trims
- Subtle punch-in/punch-out zooms
- Smooth crop movement
- Freeze frame and hold
- Speed changes where appropriate
- Picture-in-picture
- Two-person split screen
- Text callouts and lower thirds
- Simple transitions: fade, short dissolve, directional swipe, blur/whip treatment, and flash frame
- Optional beat-aligned cuts
- Intro/outro treatment only when useful

**Audio operations:**

- Loudness normalisation
- Voice/music ducking
- Gentle compression and limiting
- Optional noise reduction
- Optional background music
- Optional licensed/user-provided whoosh, pop, impact, and riser effects

Use original, user-provided, public-domain, or correctly licensed music and sound-effect assets. Do not bundle copyrighted commercial tracks without permission.

### 4.8 Subtitle and typography engine

Provide editable caption templates:

- Bold Podcast
- Impact/Karaoke
- Minimal Cinematic
- Word-by-word Karaoke
- Documentary
- Meme/Comedy
- Gaming
- Educational Keyword Highlight

Capabilities:

- Accurate word timestamps
- Sentence-aware grouping and line breaks
- Animated word emphasis
- Speaker-specific colours where useful
- Font, size, weight, outline, background, shadow, and position controls
- Safe-area constraints for vertical platforms
- Face-aware caption placement
- SRT and ASS subtitle exports
- Optional translated/bilingual subtitles

Avoid excessive words per screen. Readability should be prioritised over effects.

### 4.9 Smart vertical reframing

Support 9:16 first, with 1:1 and 4:5 as secondary formats.

- Single speaker: track and centre the face with smooth motion.
- Two speakers: choose active-speaker framing or split-screen when both are important.
- Group: choose a layout that avoids cutting out relevant participants.
- Screen share/tutorial: prioritise the demonstration; use picture-in-picture for the speaker when appropriate.
- Gaming: preserve the relevant gameplay area and facecam.
- No detected subject: use a safe crop and flag low-confidence framing in the review screen.

Do not force every horizontal source into a centre crop.

### 4.10 Metadata, thumbnails, and exports

For every clip, create:

- MP4 video
- SRT and/or ASS subtitles
- Thumbnail image
- Suggested title
- Short description/caption
- Suggested hashtags
- Original source timestamps
- Edit-plan JSON for later editing
- Optional OpenTimelineIO timeline file for supported downstream editing workflows

Default target: 1080 × 1920, H.264 video, AAC audio, 9:16, under 60 seconds. Make codec and frame-rate options configurable.

### 4.11 Review and feedback

The application should show a gallery of generated candidates with:

- Preview player
- Clip score and rationale
- Source timestamps
- Transcript and caption editor
- Style pack selector
- Reframe/layout selector
- Start/end adjustment
- Re-render button
- Accept/reject controls

Store feedback locally. Over time, use it to tune the user's preferred clip length, caption style, editing intensity, and content preferences. Start with preference profiles and scoring adjustments rather than training a new model.

---

## 5. Recommended technical architecture

### Product architecture

Use a local-first desktop application with a UI, a Python processing service, a job manager, a local project database, and a render engine.

```text
Desktop UI (Tauri + React + TypeScript)
                 |
                 v
          Local API (FastAPI)
                 |
       Project / Job Orchestrator
                 |
    +------------+-------------+
    |            |             |
    v            v             v
Transcription  Video Vision  LLM Router
    |            |             |
    +------------+-------------+
                 |
                 v
        Candidate + Edit Director
                 |
                 v
          Validated Edit Plan
                 |
                 v
       FFmpeg Rendering Engine
                 |
                 v
        Automated QA Validator
                 |
                 v
  MP4 + SRT/ASS + Thumbnail + JSON
                 |
                 v
       Review UI / Export Gallery
```

### Suggested stack

| Layer | Recommended technology | Responsibility |
|---|---|---|
| Desktop shell | Tauri | Windows desktop packaging and local app window |
| Frontend | React + TypeScript | Import UI, progress, preview, review and settings |
| Styling | Tailwind CSS | Interface styling |
| Local backend | Python 3.11/3.12 + FastAPI | Analysis, orchestration, project and render APIs |
| Schema validation | Pydantic | Validate every AI-generated edit plan |
| Database | SQLite | Projects, transcripts, candidates, jobs, preferences |
| Media inspection | FFmpeg / ffprobe | Metadata, decode, encode, filters, audio and rendering |
| Speech recognition | faster-whisper | Local transcription and word timestamps |
| Alignment/diarization | WhisperX or optional pyannote pipeline | Better timestamps and speaker labels where needed |
| Scene detection | PySceneDetect | Shot and scene boundary detection |
| Face/framing | OpenCV + selected detector/tracker | Face detection, tracking, crop positioning |
| LLM provider layer | Provider adapters | Gemini/free-tier APIs, compatible endpoints, local Ollama |
| Render plan interchange | OpenTimelineIO (optional) | Editorial timeline interchange for compatible tools |

### Why FFmpeg should be the main rendering engine

Do not automate a commercial editor by repeatedly clicking its interface. GUI automation is fragile, depends on exact application versions, and makes unattended batch processing difficult.

Instead:

- Use FFmpeg to perform trims, concatenation, scaling, crop movement, subtitles, overlays, transitions, audio processing, and encoding.
- Keep the edit plan independent of the render engine.
- Add OpenTimelineIO export as an optional handoff to compatible non-linear editors.
- Add direct DaVinci Resolve/Premiere integrations only after the standalone renderer is stable and the interchange format has been tested in the exact target versions.

This makes the core application independent of paid editing software.

### Suggested backend modules

```text
backend/
  app/
    api/
      projects.py
      jobs.py
      clips.py
      settings.py
    core/
      config.py
      logging.py
      schemas.py
      exceptions.py
    ingest/
      probe.py
      audio_extract.py
      proxy.py
      frame_sampling.py
    transcription/
      transcribe.py
      align.py
      diarize.py
      vad.py
    vision/
      scene_detection.py
      face_detection.py
      tracking.py
      layout_detection.py
    intelligence/
      topic_segments.py
      candidate_generation.py
      candidate_scoring.py
      diversity_filter.py
      llm_router.py
      edit_director.py
      prompt_templates/
    editing/
      edit_plan.py
      crop_engine.py
      captions.py
      effects.py
      audio_mix.py
      ffmpeg_graph.py
      render.py
    quality/
      validate_duration.py
      validate_audio.py
      validate_captions.py
      validate_video.py
    projects/
      database.py
      cache.py
      storage.py
    workers/
      queue.py
      job_runner.py
  tests/
```

Frontend:

```text
frontend/
  src/
    components/
    pages/
    features/
      import/
      analysis/
      candidates/
      editor/
      exports/
      settings/
    services/
    stores/
    types/
```

### Suggested project data model

Core entities:

- `Project`: source path, metadata, settings, status, timestamps.
- `TranscriptSegment`: text, start/end time, words, speaker ID, confidence.
- `Scene`: start/end time, representative frames, scene type.
- `Speaker`: local ID, voice segments, representative face crops if available.
- `CandidateClip`: word range, timestamps, score, rationale, topic, warnings.
- `EditPlan`: versioned JSON describing every edit decision.
- `RenderJob`: status, progress, logs, output path, retry count.
- `StylePack`: versioned caption, pacing, effects, colour, audio and framing preferences.
- `UserPreference`: accepted/rejected feedback and preferred style settings.

---

## 6. LLM strategy and free operation

### Use the LLM for judgement, not the mechanical editing

The LLM should:

- Evaluate transcript excerpts.
- Select candidate word/sentence ranges.
- Explain why a moment is useful.
- Choose a style pack.
- Recommend opening/ending treatment.
- Produce a structured edit plan using a strict schema.
- Generate titles, captions, descriptions, and hashtags.

The LLM should not:

- Directly render video.
- Invent source timestamps.
- Return raw shell commands to execute.
- Decide on every frame individually.
- Be the only mechanism for quality control.

### Provider architecture

Create a provider-neutral interface. Support:

1. Free-tier hosted API keys where the provider currently offers them.
2. OpenAI-compatible API endpoints.
3. Local Ollama models as a no-API fallback.
4. A deterministic rule-based scorer as a final fallback.

Store API keys securely in the OS credential store where practical. Never hardcode keys or commit them to Git.

### Reduce API usage

- Transcribe locally.
- Send transcript text, not the full video, to the LLM by default.
- Analyse transcript chunks and merge results instead of repeatedly sending the entire transcript.
- Cache every successful model response.
- Use small/fast models for candidate ranking and metadata.
- Use a stronger model only for the best candidates or difficult cases.
- Retry with backoff on temporary errors; stop cleanly on quota exhaustion.
- Make remote transmission explicit and configurable.

Free tiers are not a permanent guarantee: model access, rate limits, quotas, and data policies may change. Some providers' free API tiers may use submitted content to improve their products. Users should be told what text is sent and should not send confidential material without checking the provider's current terms.

### Local-only mode

The complete pipeline must still work without an API key:

- Local transcription
- Rule-based candidate generation and scoring
- Local heuristics for edit selection
- Style-pack selection from deterministic rules
- Local rendering and QA

Quality of semantic selection may be lower than with a capable hosted model, but the job should complete rather than fail.

---

## 7. Hardware and performance strategy

Support CPU-only operation, with optional GPU acceleration.

- CPU mode: choose a smaller quantised transcription model, analyse fewer frames, and render with software encoding.
- GPU mode: use supported NVIDIA acceleration when available; detect the environment rather than assuming CUDA is installed.
- Quality mode: slower, more detailed visual sampling and stronger transcription model.
- Fast mode: fewer visual samples and lighter models.

Do not promise real-time or fixed processing speed. Performance depends on CPU, GPU, RAM, video resolution, codec, model size, and the number of clips/effects.

Keep every pipeline stage resumable. A 60-minute video should not need to be transcribed again merely because the render stage failed.

---

## 8. MVP: what to build first

Do not attempt every feature at once. Build the smallest complete end-to-end system and improve it in layers.

### Phase 0 — Feasibility and existing-project benchmark

- Test AutoClip, Chopify, ClipForge, and OpenShorts against representative videos.
- Compare output quality, setup difficulty, language support, Windows support, hardware requirements, project structure, and licences.
- Decide whether to reuse a compatible component, fork an existing project, or build the pipeline independently.
- Create a small golden test set of videos and manually mark good clips.

**Deliverable:** Technical decision record and benchmark table.

### Phase 1 — Working CLI prototype

Build a command-line pipeline that:

1. Accepts one local video.
2. Extracts audio and metadata.
3. Transcribes with word timestamps.
4. Finds topic/sentence segments.
5. Selects 3–5 candidate moments using LLM or fallback scoring.
6. Snaps cuts to valid word/sentence boundaries.
7. Renders simple vertical clips with captions.
8. Produces a JSON report and logs.

**MVP acceptance test:** A 30-minute source video produces at least three distinct clips under 60 seconds, with correct source timestamps, readable subtitles, intact audio, and no incomplete ending. Exact quality should be checked on a manually curated test set.

### Phase 2 — Desktop application

- Tauri + React UI.
- Drag-and-drop import.
- Settings for clip count, duration, output ratio, language, and style.
- Progress display and resumable job queue.
- Preview gallery and export folder.
- API key settings with local-only mode.

### Phase 3 — Editing Director and visual quality

- Versioned edit-plan schema.
- Multiple style packs.
- Face-aware reframing and smooth crop motion.
- Word-level animated captions.
- Zoom and transition effects.
- Audio normalisation and ducking.
- Render validation and automatic retry.

### Phase 4 — Professional features

- Two-person and multi-person layouts.
- Screen-share and gaming layouts.
- Reference Style Mode.
- Thumbnail selection and social metadata.
- User preference profiles and feedback.
- OpenTimelineIO export and tested NLE handoff.

### Phase 5 — Packaging and distribution

- Windows installer.
- Dependency/model manager and first-run setup.
- Diagnostics page.
- Clear licence notices and third-party acknowledgements.
- Crash logs with private media paths redacted by default.
- Auto-update only after a stable release process exists.

---

## 9. Quality gates and test cases

### Input/media tests

- No audio stream.
- Multiple audio streams.
- Corrupt or partially downloaded input.
- 4K and 1080p sources.
- Variable frame rate.
- Rotated phone footage.
- Unusual aspect ratios.
- Unicode and spaces in file paths.
- Very long videos and very large files.
- Unsupported codecs and missing fonts.

### Speech/AI tests

- English, Hindi, and mixed-language audio.
- Low-volume or noisy speech.
- Multiple speakers and overlapping speech.
- Long pauses and silence.
- Laughter, shouting, applause, music under dialogue.
- Mis-transcribed names and numbers.
- LLM timeout, rate limit, quota exhaustion, invalid key, malformed JSON, and empty response.
- LLM returns nonexistent word IDs or a range longer than the requested maximum.
- No suitable clip exists in the source.

### Candidate-selection tests

- Avoid selecting the same story several times.
- Avoid starting mid-sentence.
- Avoid cutting off the payoff.
- Avoid clips that require a long, missing setup.
- Avoid an abrupt cut during an important statement.
- Respect minimum and maximum duration.
- Ensure all timestamps are within source duration.

### Visual/render tests

- Face leaves the frame.
- Two speakers swap turns.
- No face detected.
- Screen recording with small text.
- Black frames or scene changes near cut points.
- Subtitle overlaps a face or platform UI safe area.
- Captions are too long for the screen.
- Audio/video sync drift.
- Export has wrong dimensions, frame rate, codec, or duration.
- Render fails because disk space is low.
- Application closes during rendering and resumes correctly.

### Automated final quality checks

For each export, verify:

- File exists and can be decoded.
- Duration is within the configured limit.
- Dimensions and aspect ratio are correct.
- Audio stream exists when expected.
- No missing or invalid timestamps.
- Captions stay inside safe areas.
- No unintended black/blank output.
- Audio is not clipped or unexpectedly silent.
- Final sentence is not cut off according to transcript boundaries.
- Output is unique enough compared with other selected clips.

If any hard check fails, mark the clip as failed and retry or flag it. Do not silently label a broken export as complete.

---

## 10. Important risks and decisions

### “Trending” does not mean adding effects everywhere

A video can look cheap when every sentence has a zoom, transition, sound effect, or oversized caption. The editing director must learn when to leave footage alone. Include restrained and cinematic styles, not only hyperactive styles.

### Viral performance cannot be guaranteed

The application can optimise for hooks, clarity, pacing, emotion, and usefulness. Actual performance also depends on audience, topic, creator, timing, platform distribution, and many other factors.

### Free APIs can change

Treat hosted APIs as optional accelerators. The app must keep working with local models and deterministic fallbacks. Never design the core pipeline around one provider.

### Free does not mean zero resource cost

Local processing uses storage, RAM, CPU/GPU, electricity, and time. Model downloads can be large. Be transparent about expected downloads and hardware limits.

### Licensing matters

Review the exact licences of all libraries, model weights, fonts, music, sound effects, and bundled binaries. FFmpeg's licensing depends on build configuration and optional components. If distributing the application, provide required notices and source/compliance materials for the exact FFmpeg build and other dependencies.

### Do not depend on social platform automation for the MVP

Auto-posting, scraping trend data, and account integrations introduce API, policy, authentication, and maintenance complexity. First make the local editing and export pipeline excellent.

---

## 11. Proposed initial settings

| Setting | Default |
|---|---|
| Input | Local file |
| Number of clips | 5 |
| Clip duration | 15–60 seconds |
| Aspect ratio | 9:16 |
| Resolution | 1080 × 1920 |
| Language | Auto detect |
| Editing style | Auto detect |
| Captions | Animated, word-aware |
| Reframing | Smart subject tracking |
| Music | Off unless user enables it or selects a licensed track |
| LLM | User-selected provider or local fallback |
| Upload | None; local processing by default |
| Review | Optional |

---

## 12. What success looks like

The first useful release is not the version with the most effects. It is the version that reliably turns a long video into a small set of genuinely good, complete, distinct, correctly framed clips.

Track these metrics on a manually reviewed test set:

- Percentage of selected clips judged usable without changing their in/out points.
- Percentage with correct, readable captions.
- Percentage with acceptable framing throughout.
- Percentage with no missing setup or cut-off payoff.
- Average number of manual corrections per clip.
- Render failure rate.
- Time to process each source minute on reference hardware.
- Duplicate/overlapping clip rate.

The long-term objective should be fewer corrections per clip—not simply faster rendering or more effects.

## 13. Final recommendation

Build ViralCut AI as a **local-first autonomous short-form editing studio**, not as a bot that controls another editor's mouse.

The order of priorities should be:

1. Correct transcription and timestamps.
2. Strong, context-preserving clip selection.
3. Reliable edit-plan generation.
4. Good reframing and readable subtitles.
5. Consistent rendering and quality checks.
6. Genre-aware style packs and trend-reference analysis.
7. Optional professional-editor handoff.

If those foundations work well, the result can be a genuinely useful free alternative to paid AI clipping services. Start with podcasts and talking-head videos, make the complete pipeline dependable, and then expand into gaming, vlogs, lectures, and cinematic storytelling.
