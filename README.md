# Clip Studio

**A local-first desktop app that turns long videos and live streams into ready-to-post short clips for TikTok, Instagram Reels, YouTube Shorts and X.**

Paste a link, drop a file, or paste a Twitch or Kick channel. Clip Studio downloads or records the video, transcribes it on the GPU, has an LLM pick the strongest moments against the campaign's rules, reframes them to 9:16 with animated captions, lets you finish them in a full timeline editor, and queues them for posting. It is built for creators who clip for content-reward campaigns, where speed and following each campaign's brief decide whether a clip earns anything.

[![Tests](https://github.com/SouheilGandi/clip-studio/actions/workflows/tests.yml/badge.svg)](https://github.com/SouheilGandi/clip-studio/actions/workflows/tests.yml)
![Electron](https://img.shields.io/badge/Electron-45-47848F?logo=electron&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5.9-3178C6?logo=typescript&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![FFmpeg](https://img.shields.io/badge/FFmpeg-render-007808?logo=ffmpeg&logoColor=white)

![Clip editor: timeline with split and deleted pieces, pause cuts, and cutting by transcript words](docs/screenshots/editor-cutting.png)

<sub>Screenshots use generated demo videos and made-up campaigns.</sub>

---

## Contents

- [Why it exists](#why-it-exists)
- [Highlights](#highlights)
- [Features](#features)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [How smart clip picking works](#how-smart-clip-picking-works)
- [Live stream clipping](#live-stream-clipping)
- [The editor: one edit model, two renderers](#the-editor-one-edit-model-two-renderers)
- [Rendering pipeline](#rendering-pipeline)
- [Posting](#posting)
- [Tech stack](#tech-stack)
- [Getting started](#getting-started)
- [Development, testing and CI](#development-testing-and-ci)
- [Engineering decisions](#engineering-decisions)
- [Project structure](#project-structure)
- [Limitations and next steps](#limitations-and-next-steps)

## Why it exists

Clipping by hand in a video editor means scrubbing an hour of footage for a few good moments, cropping each one to vertical, timing captions word by word, cutting pauses, adding transitions and b-roll, then checking the campaign's rules (length, required tags, banned words, watermark, which platforms) before posting to several accounts. That takes hours per video, and for live streams the best moments are worth most in the first hours after they happen.

Clip Studio automates the whole path from source video to posted clip while keeping a human in the loop where judgment matters: every clip lands in a review grid with the AI's reasoning, can be finished in a built-in editor, and nothing goes out without being approved. It runs entirely on a Windows laptop with a 6 GB GPU and costs nothing to operate: no paid APIs, no subscriptions, no cloud rendering.

## Highlights

- **End-to-end pipeline:** ingest (yt-dlp or local files) → GPU transcription (faster-whisper) → multi-stage LLM picking → face-aware 9:16 reframing → FFmpeg render → scheduled posting, with every stage cached on disk and resumable.
- **Live streams:** records a Twitch or Kick live into one growing, always-playable file and clips the newest part every few minutes, using chat activity as a signal.
- **A real timeline editor** (split, delete, transcript-word cuts, pause cutter, 8 transitions, speed, freeze frames, text boxes, colour, audio, b-roll) whose HTML preview and FFmpeg export are driven by the same edit model and kept in sync.
- **Campaign rules as data:** a pasted brief or PDF becomes a typed rule set that steers picking, rendering, post texts and pre-post checks, with nothing hard-coded per campaign.
- **Two processes, one strict boundary:** Electron + React UI talking to a FastAPI sidecar over localhost only, with an origin check on every request.
- **Tested offline:** 210 pytest tests that generate their own media and swap AI providers for deterministic fakes, plus a strict TypeScript typecheck and production build in CI.

## Features

**Ingest**
- Paste links (anything [yt-dlp](https://github.com/yt-dlp/yt-dlp) supports: YouTube, Twitch, Kick, TikTok, X...) or drop local files; several videos are processed in parallel with live download progress (including HLS streams).
- Paste a **Twitch or Kick channel** to clip a live stream while it is still on air. See [Live stream clipping](#live-stream-clipping).
- Resumable jobs: transcripts, signals, picks and framing analysis are cached per video, so a retry or an app restart skips finished steps.

**Campaigns**
- Paste a campaign brief or drop its PDF and an LLM turns it into a structured, editable checklist: clip length, clips per video, caption language, required mentions and hashtags, banned words, logo and watermark, target platforms with per-platform rules, music level, editing style, default transition and picking guidance.
- Rules flow into picking, rendering and post captions, and every clip shows a rule check (length, captions, hook title, banned words) before it is posted.
- Campaign → project (one source video) → clips hierarchy, with logos, caption styles and finishing defaults applied campaign-wide and overridable per clip.

**Smart AI clip picking**
- A multi-pass pipeline (fast scout model, then the strongest model, then a critic) with a per-clip **scorecard** (hook, payoff, works without context, emotion, broad appeal, campaign fit) and boundaries snapped to exact word timestamps. Details [below](#how-smart-clip-picking-works).
- Viewer and in-video signals guide the AI: YouTube "most replayed", Twitch chat spikes, live chat speed, loud moments, reactions without speech, laughter and sudden fast talk.
- Learns your taste per campaign from approvals, rejections, trims and clips you added yourself, with no model training.
- Pluggable providers with ordered fallback: Claude through the Claude Code CLI, then Gemini through a free API key. Usage is counted per provider.

**Editor**
- **Review:** a grid sorted by AI score with keyboard shortcuts (approve, reject, next, undo), plus "pick more" on any project.
- **Cutting:** a clip timeline under the preview in every tab. Trim either end, split anywhere (S), delete pieces from the middle (Delete) and bring them back, cut by selecting words in the transcript, and undo/redo every change.
- **Pause cutter:** Gentle / Normal / Tight strength, cutting only where the audio's loudness confirms silence and keeping breathing room around words. Every pause cut is shown on the timeline and can be kept with one click.
- **Transitions:** a Transitions tab listing every join in the clip, with 8 presets (fade, dip to black, swipe, zoom blur, flash, whip pan, glitch, blur) and a length per join, "apply to every join", and a campaign default. Pause cuts get an automatic zoom in/out so jump cuts look intended.
- **Finishing:** per-piece speed (0.5x to 2x) and volume (0 to 200%), freeze frames, free text boxes dragged on the preview, colour (brightness, contrast, saturation and 5 filters), voice clean-up and mute original sound. Captions, images and zooms follow speed changes.
- **B-roll:** drop videos or pictures over any part of a clip, full screen or as a small window you drag on the preview. The voice keeps playing, captions stay on top, and the b-roll takes the clip's colour.
- **Layouts:** auto (chosen per shot), follow the speaker, fixed framing, fit on blur, split screen (webcam over gameplay), two speakers stacked, picture-in-picture, and gameplay focus. Webcam boxes are detected and remembered per channel.
- **Captions:** word-by-word highlighted captions with style presets, bundled and custom fonts, hook titles with colour emoji, and caption text editing.
- **Motion and sound:** zoom punches on the loudest moments snapped to word starts, synthesized sound effects, and background music ducked under speech.
- **Edits (compilations):** short videos stitched from 2-6 moments of one video or of many videos in a campaign, as countdowns (#3, #2, #1 cards) or story recuts (a setup joined to its payoff), with transitions and audio crossfades. The AI proposes them, or you build and reorder them yourself.
- Image overlays, campaign logo and text watermark, and optional **AI upscaling** (Real-ESRGAN) for low-resolution sources with a before/after preview.

**Per-platform output**
- Each clip gets one tab per target platform (TikTok, Instagram, YouTube, X) with its own AI-written post text that follows that platform's rules, its own checks and its own Post button. A platform can be skipped per clip.
- X can get the regular 9:16 clip or a 4:5 "headline" version with the hook title in a bar above the video; every edit (cuts, speed, b-roll, sound) carries over to it.

**Posting**
- YouTube and Instagram post automatically through their official APIs; TikTok and X use an assisted posting window. See [Posting](#posting).
- A posting queue spreads clips over configurable time slots per account; desktop notifications say when posts are due or have failed (with retry), and the app keeps running in the system tray.

**Operations**
- A **Problems** screen collects every caught error (with traceback) and every failed video, clip or post in one list.
- Exports approved clips to a ready-to-post folder per campaign and cleans up large source videos after a configurable number of days (clips are never deleted automatically).
- `update.ps1` pulls `main`, installs new dependencies and restarts a running app.

## Screenshots

| Editor: transitions on every join | Editor: speed, volume and freeze frames |
| --- | --- |
| ![Transitions tab listing every join with a preset and length](docs/screenshots/editor-transitions.png) | ![Selected piece at 1.5x speed with a freeze frame, shown on the timeline](docs/screenshots/editor-finishing.png) |
| **Editor: b-roll** | **Editor: free text boxes** |
| ![B-roll tab with a picture and a video placed over parts of the clip](docs/screenshots/editor-broll.png) | ![Text tab with a draggable text box on the preview](docs/screenshots/editor-text.png) |
| **Create: links, files and live channels** | **AI scorecard and rule checks** |
| ![Create screen with link input, campaign picker and job queue](docs/screenshots/create.png) | ![Clip editor showing the AI score breakdown, viewer signals and campaign rule checks](docs/screenshots/editor-scorecard.png) |
| **Layouts** | **Per-platform posting** |
| ![Layout options: auto, follow speaker, split screen, picture in picture, two speakers](docs/screenshots/editor-layouts.png) | ![Platform tabs with per-platform captions and Post buttons](docs/screenshots/editor-platforms.png) |

![Review grid: AI-scored 9:16 clips for a campaign](docs/screenshots/review-grid.png)

## Architecture

Clip Studio is an Electron app with a Python sidecar. The Electron main process owns the window, tray, notifications and posting windows, and starts the backend as a child process. The React renderer talks to the backend over HTTP and a websocket on `127.0.0.1` only; an ASGI middleware refuses any request from a foreign browser origin, so a web page cannot drive the local API.

```mermaid
flowchart LR
    subgraph Electron["Electron app (TypeScript)"]
        R["Renderer<br/>React 19, Tailwind, shadcn-style UI<br/>editor + live preview"]
        M["Main process<br/>sidecar, tray, notifications"]
        P["Assisted posting windows<br/>one saved session per account"]
    end

    subgraph Backend["Python backend (FastAPI, 127.0.0.1)"]
        API["REST API + websocket events<br/>local-origin check"]
        Q["Job queue<br/>parallel jobs, single GPU lock"]
        LV["Live worker<br/>recorder, chat, chunked picking"]
        AI["AI layer<br/>router, smart picker, signals, taste"]
        ENG["Media engine<br/>download, transcribe, reframe,<br/>cuts, transitions, finishing, render"]
        PUB["Publisher<br/>official API posting"]
        DB[("SQLite<br/>jobs, clips, campaigns,<br/>accounts, posts")]
    end

    subgraph Tools["Local tools"]
        YTDLP[yt-dlp]
        WHISPER["faster-whisper<br/>(CUDA)"]
        CV["OpenCV + YuNet"]
        FF["FFmpeg + libass"]
        ESR[Real-ESRGAN]
    end

    subgraph External["External services"]
        CLAUDE["Claude Code CLI"]
        GEM["Gemini API"]
        CHAT["Twitch IRC / Kick chat"]
        YT["YouTube Data API"]
        IG["Instagram Graph API"]
        TT["TikTok / X web upload"]
    end

    M -- spawns --> Backend
    R <-- "HTTP + WS" --> API
    API --> Q --> ENG
    API --> LV --> ENG
    Q --> AI
    LV --> AI
    LV --> CHAT
    API --> DB
    Q --> DB
    ENG --> YTDLP & WHISPER & CV & FF & ESR
    AI --> CLAUDE & GEM
    PUB --> YT & IG
    M --> P --> TT
```

The backend is split into small layers: `api/` (an `AppContext` plus one route module per area), `worker/` (the `JobQueue` composed from mixins: pipeline, rendering, editor, framing, drafts, texts, library, live), `engine/` (process control, downloader, transcriber, picks, layout, overlays, upscale, render) and pure modules for styles, transitions, finishing, motion and edits that are unit-tested on their own.

### Job lifecycle

```mermaid
flowchart LR
    A[queued] --> W
    subgraph W[" "]
        direction LR
        B[downloading] --> C["transcribing<br/>(waits for GPU)"] --> D[picking] --> E["rendering<br/>(framing + FFmpeg)"]
    end
    E --> F[done]
    W -. error .-> X[failed]
    W -. cancel .-> Y[cancelled]
    X -- retry --> A
```

Each step writes its result into the video's work folder (`source.*`, `transcript.json`, `signals.json`, `picks.json`, framing analysis, `clips/*.mp4`). A step whose output already exists is skipped, which makes jobs resumable after a crash, a cancel or an app restart; retrying keeps clips that were already rendered. Several jobs run at once, but transcription holds a single GPU lock so downloads and renders overlap with it instead of competing for 6 GB of video memory. Child processes (FFmpeg, yt-dlp, the Claude CLI) are tracked in process groups so cancel kills the whole tree, and re-renders are atomic (written to a temp file, then swapped). Progress is pushed to the UI as websocket events.

## How smart clip picking works

Picking decides whether a clip performs, so it gets the most engineering. The pipeline lives in [`backend/clipstudio/ai/picker.py`](backend/clipstudio/ai/picker.py).

```mermaid
flowchart TD
    T["Transcript with word timestamps"] --> S
    SIG["Signals<br/>most replayed, chat spikes, loudness,<br/>reactions, laughter, fast talk"] --> S
    RULES["Campaign rules + taste examples"] --> S & F
    S["1. Scout<br/>fast model, ~15 min parts in parallel"] --> CANDS["candidate moments"]
    CANDS --> F["2. Final rank<br/>strongest model: scorecard + exact quoted first/last words"]
    F --> SNAP["3. Snap<br/>quotes matched to word timestamps,<br/>pause-aware sentence edges, filler trim"]
    SNAP --> CR["4. Critic<br/>re-reads each clip, replaces weak ones from spares"]
    CR --> OUT["picks.json + pick_report.json"]
```

1. **Scout.** The transcript is split into roughly 15-minute parts annotated with signal markers. A fast model shortlists candidates in every part concurrently.
2. **Final rank.** The strongest model sees all candidates with surrounding context, scores each on a weighted scorecard (plus campaign fit when rules exist), and quotes the exact first and last words.
3. **Snap.** Quoted words are located in the word-level timestamps so clips start on the hook and end just after the payoff, preferring natural pauses and avoiding endings on dangling words.
4. **Critic.** A final pass re-reads each clip's exact words and replaces weak or off-brief picks with spares; an off-brief verdict caps the score.

Every stage degrades instead of failing: no signals means transcript only; a failed final pass falls back to the best scout candidates; a failed critic keeps all picks; and if the whole smart path fails, a classic single-prompt picker runs. `pick_report.json` records what happened. A comparison tool, `python -m clipstudio.compare`, re-runs both pickers on already-processed videos against a copy of the database and writes a Markdown report; that is how picker changes were evaluated before merging.

## Live stream clipping

Paste `twitch.tv/<name>` or `kick.com/<name>` and the job becomes a live job ([`live/`](backend/clipstudio/live/), [`worker/live.py`](backend/clipstudio/worker/live.py)):

```mermaid
stateDiagram-v2
    [*] --> waiting: channel offline
    waiting --> waiting: check every few minutes
    waiting --> live: stream starts
    live --> live: every N min, transcribe + pick + render the newest part
    live --> done: stream ends / Stop / time cap
    done --> [*]: recording becomes source.mp4, project works like any other
```

- **Recorder.** FFmpeg saves the stream in short MPEG-TS pieces; each finished piece is appended to one growing `source.ts` with its timestamps shifted into place. MPEG-TS can be appended byte by byte and the written part never changes, so clips are cut and rendered from it while recording continues. A network drop is reconnected and the gap skipped; state is persisted so a restart resumes the same recording.
- **Chunked picking.** Every `live_chunk_min` minutes the newest part (with a minute of overlap) is transcribed and picked; only clips above `live_min_score` are rendered, then a desktop notification goes out. When the live ends, "pick more" works on the whole stream.
- **Chat as a signal.** Message timing (never names or text) from Twitch's anonymous IRC or Kick's public chat websocket marks the moments where chat suddenly speeds up. It is best effort: without chat the live is still clipped.
- **Isolation.** A live runs on its own thread (it lasts hours, so it never holds a slot of the normal queue), one at a time, with caps on duration, waiting time and recorded resolution.

## The editor: one edit model, two renderers

The editor's hard requirement was that **what you see is what you export**, while keeping editing instant. Every edit is stored as small, declarative data on the clip, never as rendered video:

| Edit | Stored as |
| --- | --- |
| Trim, split, delete pieces, transcript cuts | `cuts`, `splits`, `keep` ranges in source time |
| Transitions | `joins: [{t, tr, d}]` per join, plus campaign `join_transition` and `jump_style` |
| Speed, volume, freeze | `speeds`, `volumes`, `freezes` keyed by source time |
| Text boxes, b-roll, images | items with normalized position (0-1) and clip-relative start/end |
| Colour, voice clean-up, pause strength | campaign-wide style values, overridable per clip |

Two renderers read that model:

- **Live preview (TypeScript).** The React preview plays the source video, skips cut ranges, applies speed, draws captions, text and b-roll in HTML/CSS and approximates transitions and colour with CSS. It is fast enough to scrub while editing.
- **Export (Python + FFmpeg).** The backend compiles the same model into one filter graph: kept ranges are trimmed and joined with `xfade` / `acrossfade` (each piece borrows half the transition from the part that was cut, so transitions never shorten the clip), a retime pass applies speed and freezes, and captions, images and zooms are remapped onto the new timeline.

Logic that must agree lives in mirrored modules (`transitions.py` ↔ `lib/transitions.ts`, `finishing.py` ↔ `lib/finishing.ts`) with comments marking them as a pair, and was verified by exporting real clips and comparing durations against the preview (for example 23.77 s exported vs 23.7 s previewed). A subtle mismatch was fixed along the way: libass sizes fonts by the OS/2 line height while browsers use the em box, so the backend exposes a per-font scale that the preview applies.

The pause cutter is a good example of the "don't trust one signal" approach: Whisper word times end words early and miss laughter, so a pause is only cut where the audio's loudness envelope (served by `GET /clips/{id}/loudness`) confirms silence, with a margin around words and short fades at every join so it doesn't click.

## Rendering pipeline

The media engine ([`engine/`](backend/clipstudio/engine/), [`reframe.py`](backend/clipstudio/reframe.py), [`styles.py`](backend/clipstudio/styles.py), [`transitions.py`](backend/clipstudio/transitions.py), [`finishing.py`](backend/clipstudio/finishing.py), [`motion.py`](backend/clipstudio/motion.py)) turns a pick plus its edits into a 1080x1920 MP4:

- **Analysis (cached).** The source stretch is decoded at 10 fps; YuNet face detection, shot-change, black-bar and webcam detection produce a JSON analysis.
- **Camera path.** The analysis becomes a smoothed, steady-cam style crop path per shot, or a composite layout (split, stacked speakers, picture-in-picture). Users can force a subject or drag the framing; only the cheap path step reruns.
- **Cuts and joins.** Manual cuts, transcript cuts and loudness-checked pause and filler cuts are merged into kept ranges, then joined with the chosen transitions.
- **Finishing.** Speed, freeze frames, per-piece volume, voice clean-up, colour filters, text boxes and b-roll (full frame or window) are applied, with b-roll matched to the clip's colour.
- **Captions.** A resolved style (preset < app settings < campaign style < clip style) is compiled into an ASS subtitle file with per-word highlight and pop animation, burned in by libass with bundled open-licence fonts. Colour emoji in hook titles are drawn with Pillow.
- **Motion and audio.** Zoom punches, synthesized sound effects and ducked background music are added in the same filter graph.
- **Upscale (optional).** Real-ESRGAN (ncnn/Vulkan) upscales low-resolution sources on the GPU.

## Posting

| Platform | Method | Why |
| --- | --- | --- |
| YouTube | YouTube Data API v3, resumable upload, desktop OAuth with a loopback redirect to the backend | Official API, free for this volume |
| Instagram | Instagram Graph API, Reels uploaded from the computer then published; tokens refreshed automatically | Official API for Business and Creator accounts |
| TikTok | Assisted window: opens the upload page in the account's own saved session, attaches the clip, types the caption; the user presses Post | Public API posting requires an audited app |
| X | Assisted window, same approach, with a length check | The X API has no free posting tier |

Each account gets an isolated Electron session partition (its own cookies, like a separate browser profile). The posting queue schedules one clip per account per time slot and never posts the same clip on two accounts at the same time. Posted links are collected per campaign so they can be submitted in one copy.

## Tech stack

| Layer | Technologies |
| --- | --- |
| Desktop shell | Electron 45, electron-vite, electron-builder (NSIS installer) |
| UI | React 19, TypeScript 5.9 (strict), Vite 7, Tailwind CSS 4, shadcn-style components, lucide icons |
| Backend | Python 3.12, FastAPI, Uvicorn, websockets, SQLite (stdlib `sqlite3`, additive migrations) |
| Media | yt-dlp, faster-whisper (CUDA), OpenCV with the YuNet ONNX face detector, FFmpeg + libass (`xfade`, `acrossfade`, filter graphs), Pillow, Real-ESRGAN ncnn-vulkan |
| Live | FFmpeg segment recording into appendable MPEG-TS, Twitch IRC over TLS, Kick Pusher websocket |
| AI | Claude via the Claude Code CLI (`claude -p --output-format json`), Google Gemini via REST, provider router with ordered fallback and usage tracking |
| Platform APIs | YouTube Data API v3, Instagram Graph API, implemented with the standard library (`urllib`) only |
| Quality | pytest (unit, API and media tests with fake AI providers and generated media), `tsc --noEmit`, GitHub Actions |

## Getting started

Clip Studio targets Windows with an NVIDIA GPU. The backend and tests also run on Linux (that is what CI uses).

**Prerequisites**
- A Python 3 conda environment named `clip` (the app looks for it under `%USERPROFILE%\miniconda3` or `anaconda3`; another interpreter can be set in the app). CI tests on Python 3.12.
- FFmpeg on `PATH`
- Node.js 20 or newer
- Optional: [Claude Code](https://docs.claude.com/en/docs/claude-code) signed in, and/or a free Gemini API key from Google AI Studio, for AI picking

**Install and run**

```bat
setup.bat    :: installs backend packages into the "clip" env and the app's npm packages
start.bat    :: starts the app; the app starts the backend by itself
```

Then open **Settings**, choose the AI provider order, and check that the providers show "ready". To post automatically, connect accounts under **Settings, Social accounts** with your own Google OAuth client (YouTube) or Meta app token (Instagram).

**Where data lives**

All user data stays outside the repository: on Windows in `C:\Users\<you>\ClipStudio` (database, `settings.json`, logs, assets, music folder, problem log), elsewhere in `~/.clipstudio`, or wherever `CLIPSTUDIO_HOME` points. API keys and tokens are stored only there and are masked when sent to the UI.

## Development, testing and CI

```bash
# Backend: tests (needs ffmpeg)
cd backend
pip install -r requirements-dev.txt
python -m pytest -q

# Backend alone, for API work
python -m clipstudio --port 8765

# App
cd app
npm install
npm run dev          # hot-reload dev mode
npm run typecheck    # strict TypeScript for main, preload and renderer
npm run dist:win     # Windows installer
```

The backend suite (210 tests) covers the API, job queue, campaigns and rule parsing, picking (classic and smart), reframing and layouts, caption styles, cuts and the pause cutter, transitions, finishing (speed, freeze, text, colour, b-roll), edits, motion, live recording and chat, platforms, posting queue, publishing and the problems log. Tests generate their own media with FFmpeg (including a local HLS playlist served to the real yt-dlp), and replace AI providers with deterministic fakes, so they run offline and without a GPU. Render tests check real output (durations, frames) rather than only the generated commands.

[GitHub Actions](.github/workflows/tests.yml) runs on every pull request and every push to `main`:
- **Backend tests:** Python 3.12 on Ubuntu with FFmpeg, full pytest suite.
- **App typecheck and build:** Node 22, `npm ci`, `tsc` typecheck, production `electron-vite` build.

## Engineering decisions

- **Local-first, zero running cost.** Everything heavy runs on the user's machine. Paid services were ruled out, which shaped choices like using the Claude Code CLI with an existing plan, a free Gemini key as fallback, synthesized sound effects instead of licensed packs, and assisted posting where no free API exists.
- **Python sidecar instead of Node for media.** The best tools for transcription, computer vision and video live in Python. FastAPI on localhost gives the UI a typed, testable boundary, and the backend runs and is tested without Electron.
- **Cache every expensive step on disk.** Each pipeline stage writes its result next to the source video. Jobs become idempotent and resumable, "pick more" and re-renders reuse transcripts and framing, and bugs are reproducible from a folder.
- **One GPU lock, many jobs.** A 6 GB laptop GPU cannot run two Whisper models at once, so only transcription is serialized while downloads and CPU renders overlap.
- **Edits as data, not video.** Cuts, joins, speed, text and b-roll are stored as small declarative records in source time. Undo/redo is a stack of states, the preview is instant, and the slow render runs only on export.
- **Preview mirrors render.** Paired TypeScript and Python modules implement the same rules, and parity was checked against real exports.
- **An appendable recording format for lives.** Choosing MPEG-TS for the growing recording let the normal clip pipeline cut from a file that is still being written, so live clipping reuses the existing engine instead of a separate one.
- **Degrade, don't fail.** Signals, chat, providers and each picking stage can fail on their own; the pipeline always produces clips and records what fell back.
- **Campaign rules as data, not code.** Briefs are parsed into a typed rules dictionary where "not specified" means "use app defaults". Nothing is hard-coded for a specific campaign.
- **Human in the loop.** AI proposes, the user approves. Approvals, rejections and trims feed back into later picks for the same campaign.
- **Official APIs first, honest fallbacks.** Posting uses official APIs where they are free, and an assisted window (the user presses Post) everywhere else, rather than automating around platform rules.
- **Secure by default on localhost.** The API binds to `127.0.0.1` and rejects foreign origins; secrets live only in the user's data folder and are masked in the UI.
- **Observable failures.** Errors from the worker, publisher, API and UI land in one Problems list with tracebacks.

## Project structure

```
clip-studio/
├── app/                          Electron + React desktop app
│   └── src/
│       ├── main/                 main process: backend sidecar, tray, notifications, posting windows
│       ├── preload/              typed, context-isolated bridges to the renderer
│       ├── shared/               code shared by main and renderer (platform labels)
│       └── renderer/src/
│           ├── views/            Create, Media, Clip editor, Campaign settings, Posts, Settings, Problems
│           ├── components/       clip grid, clip timeline, live status, scorecard, posting, ui/
│           │   └── editor/       live preview + one panel per tab (cut by text, transitions, style,
│           │                     captions, text, layout, images, b-roll, motion, finishing)
│           └── lib/              API client + types, websocket hook, captions, motion,
│                                 transitions, finishing, framing math
├── backend/
│   ├── clipstudio/
│   │   ├── api/                  FastAPI app, origin check, context, request models,
│   │   │                         routes/ (system, jobs, clips, campaigns, media, posting)
│   │   ├── worker/               JobQueue + mixins: pipeline, rendering, editor, framing, drafts,
│   │   │                         texts, library, live
│   │   ├── engine/               proc, downloader (yt-dlp), transcriber (faster-whisper), picks,
│   │   │                         layout, overlays, upscale, render
│   │   ├── live/                 live links, stream lookup, recorder, chat
│   │   ├── ai/                   providers, router, smart picker, signals, taste learning, usage, prompts
│   │   ├── reframe.py            face/shot/webcam analysis and camera paths
│   │   ├── styles.py             caption styles, ASS generation, cuts and the pause cutter
│   │   ├── transitions.py        join planning, xfade presets, jump-cut zoom
│   │   ├── finishing.py          speed, freeze, volume, text boxes, colour, b-roll
│   │   ├── motion.py             zoom punches, synthesized SFX, music
│   │   ├── edits.py              multi-moment edits and compilations
│   │   ├── campaigns.py          campaign rules from text/PDF via AI
│   │   ├── publish.py            per-platform post texts, rule checks, export
│   │   ├── posting.py, social.py, publisher.py   accounts, queue slots, YouTube/Instagram clients
│   │   ├── problems.py           error log + failed items
│   │   └── db.py, settings.py    SQLite store, user settings
│   └── tests/                    pytest suite
├── .github/workflows/tests.yml   CI
├── setup.bat, start.bat          one-time setup and launcher (Windows)
└── update.ps1                    pull, install and restart
```

## Limitations and next steps

- Windows is the primary target; packaging for macOS and Linux has not been done.
- Assisted posting depends on each site's upload page and can break when the page changes.
- Smart picking costs more AI time than the classic picker (several model calls per video).
- The live preview approximates transitions and colour with CSS; the export is the exact result.
- Kick chat replay for past streams is not used as a signal because it has no official access (live Kick chat is used).
- Possible next steps: keyframed motion, crop and rotate, voiceover recording, export settings, performance feedback from posted clips back into picking, and fully local models as a picking provider.

---

Only clip videos that a campaign or rights holder gives you permission to use.
