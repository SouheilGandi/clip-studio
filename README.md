# Clip Studio

**A local-first desktop app that turns long-form videos into ready-to-post short clips for TikTok, Instagram Reels, YouTube Shorts and X.**
Paste a link or drop a file, and Clip Studio downloads it, transcribes it on the GPU, has an LLM pick the strongest moments against the campaign's rules, reframes them to 9:16 with animated captions, and queues them for posting. It is built for creators who clip for content-reward campaigns, where speed and following each campaign's brief decide whether a clip earns anything.

[![Tests](https://github.com/SouheilGandi/clip-studio/actions/workflows/tests.yml/badge.svg)](https://github.com/SouheilGandi/clip-studio/actions/workflows/tests.yml)
![Electron](https://img.shields.io/badge/Electron-45-47848F?logo=electron&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5.9-3178C6?logo=typescript&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white)
![FFmpeg](https://img.shields.io/badge/FFmpeg-render-007808?logo=ffmpeg&logoColor=white)

![Clip review grid: AI-scored 9:16 clips for a campaign](docs/screenshots/review-grid.png)

<sub>Screenshots use a generated demo video and a made-up "Demo Podcast" campaign.</sub>

---

## Contents

- [Why it exists](#why-it-exists)
- [Features](#features)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [How smart clip picking works](#how-smart-clip-picking-works)
- [Rendering pipeline](#rendering-pipeline)
- [Posting](#posting)
- [Tech stack](#tech-stack)
- [Getting started](#getting-started)
- [Development, testing and CI](#development-testing-and-ci)
- [Engineering decisions](#engineering-decisions)
- [Project structure](#project-structure)
- [Limitations and next steps](#limitations-and-next-steps)

## Why it exists

Clipping by hand in a video editor means scrubbing an hour of footage for a few good moments, cropping each one to vertical, timing captions word by word, then checking the campaign's rules (length, required tags, banned words, watermark, which platforms) before posting to several accounts. That takes hours per video.

Clip Studio automates the whole path from source video to posted clip, while keeping a human in the loop where judgment matters: every clip lands in a review grid with the AI's reasoning, and nothing goes out without being approved. It runs entirely on a Windows laptop with a 6 GB GPU and costs nothing to operate: no paid APIs, no subscriptions, no cloud rendering.

## Features

**Ingest**
- Paste links (anything [yt-dlp](https://github.com/yt-dlp/yt-dlp) supports: YouTube, Twitch, Kick, TikTok, X...) or drop local files; several videos are processed in parallel.
- Resumable jobs: transcripts, picks and framing analysis are cached per video, so a retry or an app restart skips finished steps.

**Campaigns**
- Paste a campaign brief or drop its PDF and an LLM turns it into a structured, editable checklist: clip length, clips per video, caption language, required mentions and hashtags, banned words, logo and watermark, target platforms with per-platform rules, music level, editing style and picking guidance.
- Rules flow into picking, rendering and post captions, and every clip shows a rule check (length, captions, hook title, banned words) before it is posted.

**Smart AI clip picking**
- A two-pass pipeline (fast scout model, then the strongest model) with a per-clip **scorecard** (hook, payoff, works without context, emotion, broad appeal, campaign fit), boundaries snapped to exact word timestamps, and a critic pass. Details [below](#how-smart-clip-picking-works).
- Viewer and in-video signals guide the AI: YouTube "most replayed", Twitch chat spikes, loud moments, reactions without speech, laughter and sudden fast talk.
- Learns your taste per campaign from approvals, rejections, trims and clips you added yourself, with no model training.
- Providers are pluggable with ordered fallback: Claude through the Claude Code CLI, then Gemini through a free API key.

**Editor**
- Review grid with keyboard shortcuts (approve, reject, next, undo), timeline trimming and "pick more".
- **Cutting:** a clip timeline under the preview to split anywhere (S), delete pieces from the middle of a clip (Delete) and bring them back, cut by selecting words in the transcript, and undo/redo.
- **Transitions:** a Transitions tab with 8 presets (fade, dip to black, swipe, zoom blur, flash, whip pan, glitch, blur) and a length for every join of a clip or edit, a campaign default, and an automatic zoom in/out on jump cuts.
- **Finishing:** per piece speed (0.5x to 2x) and volume (0 to 200%), freeze frames, free text boxes you drag on the preview (Text tab), colour (brightness, contrast, saturation and 5 filters, campaign-wide), voice clean-up and mute original sound. Captions and images follow the speed changes, and the preview draws text at the same size as the export.
- **B-roll:** drop videos or pictures over any part of a clip, full screen or as a small window you drag on the preview (B-roll tab). The voice keeps playing, captions stay on top, and the b-roll takes the clip's colour. It goes in the X version too.
- **Layouts:** auto (chosen per shot), follow the speaker, fixed framing, fit on blur, split screen (webcam over gameplay), two speakers stacked, picture-in-picture, and gameplay focus. Webcam boxes are detected and remembered per channel.
- **Captions:** word-by-word highlighted captions with style presets, custom fonts, hook titles (with colour emoji), caption text editing, and optional removal of long pauses and filler words.
- **Motion and sound:** zoom punches on the loudest moments snapped to word starts, synthesized sound effects, and background music with ducking under speech.
- **Edits:** short videos stitched from 2-6 moments of a video, as compilations (with #3, #2, #1 number cards) or story recuts (a setup early on joined to its payoff much later), with fade, dip, swipe, zoom or flash transitions and audio crossfades. The AI proposes them in the same ranking call as clips (Upload: "AI decides" or 0-3), and you can build or reorder them yourself. Edits can also mix moments from several videos: ask the AI for one from a theme across a whole campaign (or from the clips you ticked, or from new links), or pick moments from any of the campaign's videos yourself.
- Image overlays, campaign logo and text watermark, and optional **AI upscaling** (Real-ESRGAN) for low-resolution sources with a before/after preview.
- A live HTML preview mirrors the final render, so edits show instantly and the slow FFmpeg render runs only on export.

**Per-platform output**
- Each clip gets one tab per target platform (TikTok, Instagram, YouTube, X) with its own AI-written post text that follows that platform's rules, its own checks, and its own Post button. A platform can be skipped per clip.
- X can get the regular 9:16 clip or a 4:5 "headline" version with the hook title in a bar above the video.

**Posting**
- YouTube and Instagram post automatically through their official APIs; TikTok and X use an assisted posting window. See [Posting](#posting).
- A posting queue spreads clips over configurable time slots per account; desktop notifications say when posts are due or have failed (with retry), and the app keeps running in the system tray.

**Operations**
- A **Problems** screen collects every caught error (with traceback) and every failed video, clip or post in one list, so failures can be read instead of described from memory.
- Exports approved clips to a ready-to-post folder and cleans up large source videos after a configurable number of days.

## Screenshots

| Create | Editor: AI scorecard and rule checks |
| --- | --- |
| ![Create screen with link input, campaign picker and job queue](docs/screenshots/create.png) | ![Clip editor showing the AI score breakdown, viewer signals and campaign rule checks](docs/screenshots/editor-scorecard.png) |
| **Editor: layouts** | **Editor: per-platform posting** |
| ![Layout options: auto, follow speaker, split screen, picture in picture, two speakers](docs/screenshots/editor-layouts.png) | ![Platform tabs with per-platform captions and Post buttons](docs/screenshots/editor-platforms.png) |

## Architecture

Clip Studio is an Electron app with a Python sidecar. The Electron main process owns the window, tray, notifications and posting windows, and starts the backend as a child process. The React renderer talks to the backend over HTTP and a websocket on `127.0.0.1` only; nothing listens on the network.

```mermaid
flowchart LR
    subgraph Electron["Electron app (TypeScript)"]
        R["Renderer<br/>React 19, Tailwind, shadcn-style UI"]
        M["Main process<br/>tray, notifications, autostart"]
        P["Assisted posting windows<br/>one saved login per account"]
    end

    subgraph Backend["Python backend (FastAPI, localhost)"]
        API["REST API + websocket events"]
        Q["Job queue<br/>parallel jobs, single GPU lock"]
        AI["AI layer<br/>router, smart picker, signals, taste"]
        ENG["Media engine<br/>download, transcribe, reframe, render"]
        PUB["Publisher<br/>official API posting"]
        DB[("SQLite<br/>jobs, clips, campaigns,<br/>accounts, posts")]
    end

    subgraph Tools["Local tools"]
        YTDLP[yt-dlp]
        WHISPER["faster-whisper<br/>(CUDA)"]
        CV["OpenCV + YuNet<br/>face detection"]
        FF["FFmpeg + libass"]
        ESR[Real-ESRGAN]
    end

    subgraph External["External services"]
        CLAUDE["Claude Code CLI"]
        GEM["Gemini API"]
        YT["YouTube Data API"]
        IG["Instagram Graph API"]
        TT["TikTok / X web upload"]
    end

    M -- spawns --> Backend
    R <-- "HTTP + WS 127.0.0.1" --> API
    API --> Q --> ENG
    Q --> AI
    API --> DB
    Q --> DB
    ENG --> YTDLP & WHISPER & CV & FF & ESR
    AI --> CLAUDE & GEM
    PUB --> YT & IG
    M --> P --> TT
```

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

Each step writes its result into the video's work folder (`source.*`, `transcript.json`, `signals.json`, `picks.json`, framing analysis, `clips/*.mp4`). A step whose output already exists is skipped, which makes jobs resumable after a crash, a cancel or an app restart. Several jobs run at once, but transcription holds a single GPU lock so downloads and renders overlap with it instead of competing for 6 GB of video memory. Progress is pushed to the UI as websocket events.

## How smart clip picking works

Picking is the step that decides whether a clip performs, so it gets the most engineering. The pipeline lives in [`backend/clipstudio/ai/picker.py`](backend/clipstudio/ai/picker.py).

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
2. **Final rank.** The strongest model sees all candidates with surrounding context, scores each on a weighted scorecard (hook, payoff, standalone, emotion, reach, plus campaign fit when rules exist), and quotes the exact first and last words.
3. **Snap.** Quoted words are located in the word-level timestamps so clips start on the hook word and end just after the payoff, preferring natural pauses and avoiding endings on dangling words.
4. **Critic.** A final pass re-reads each clip's exact words and replaces weak or off-brief picks with spares; an off-brief verdict caps the score.

Every stage degrades instead of failing: no signals means transcript only; a failed final pass falls back to the best scout candidates; a failed critic keeps all picks; and if the whole smart path fails, a classic single-prompt picker runs. `pick_report.json` records what happened. A comparison tool, `python -m clipstudio.compare`, re-runs both pickers on already-processed videos against a copy of the database and writes a Markdown report, which is how changes to the picker were evaluated.

## Rendering pipeline

The media engine ([`engine/`](backend/clipstudio/engine/), [`reframe.py`](backend/clipstudio/reframe.py), [`styles.py`](backend/clipstudio/styles.py), [`motion.py`](backend/clipstudio/motion.py)) turns a pick into a 1080x1920 MP4:

- **Analysis (cached).** The source stretch is decoded at 10 fps; YuNet face detection, shot-change detection, black-bar detection and webcam detection produce a JSON analysis.
- **Camera path.** The analysis becomes a smoothed, steady-cam style crop path per shot, or a composite layout (split, stacked speakers, picture-in-picture). Users can force a subject or drag the framing; only the cheap path step reruns.
- **Captions.** A resolved style (preset < app settings < campaign style < clip style) is compiled into an ASS subtitle file with per-word highlight and pop animation, burned in by libass with bundled open-licence fonts. Colour emoji in hook titles are drawn with Pillow from the system emoji font.
- **Cleanup.** Optional cuts of pauses (gentle / normal / tight) and filler words, plus parts deleted by hand, remap captions onto the kept ranges. A pause is only cut where the audio's loudness envelope confirms silence (transcripts end words early and miss laughs), and every join gets a 30 ms audio fade so it doesn't click.
- **Motion and audio.** Zoom punches, synthesized sound effects and ducked background music are added in the same FFmpeg filter graph.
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
| UI | React 19, TypeScript 5.9 (strict typecheck), Vite 7, Tailwind CSS 4, shadcn-style components, lucide icons |
| Backend | Python 3.12, FastAPI, Uvicorn, websockets, SQLite (stdlib `sqlite3`, additive migrations) |
| Media | yt-dlp, faster-whisper (CUDA), OpenCV with YuNet ONNX face detector, FFmpeg + libass, Pillow, Real-ESRGAN ncnn-vulkan |
| AI | Claude via the Claude Code CLI (`claude -p --output-format json`), Google Gemini via REST, provider router with ordered fallback |
| Platform APIs | YouTube Data API v3, Instagram Graph API, implemented with the standard library (`urllib`) only |
| Quality | pytest (unit and API tests with fake AI providers and generated test media), `tsc --noEmit`, GitHub Actions |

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

`update.ps1` pulls `main`, installs new npm packages, and restarts a running app through the backend's `/app/quit` endpoint.

**Where data lives**

All user data stays outside the repository: on Windows in `C:\Users\<you>\ClipStudio` (database, `settings.json`, logs, music folder, problem log), elsewhere in `~/.clipstudio`, or wherever `CLIPSTUDIO_HOME` points. API keys and tokens are stored only there and are masked when sent to the UI.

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

The backend suite covers the API, job queue, campaigns and rule parsing, picking (classic and smart), reframing and layouts, caption styles, motion, platforms, posting queue, publishing and the problems log. Tests generate their own media with FFmpeg and replace AI providers with deterministic fakes, so they run offline and without a GPU.

[GitHub Actions](.github/workflows/tests.yml) runs on every pull request and every push to `main`:
- **Backend tests:** Python 3.12 on Ubuntu with FFmpeg, full pytest suite.
- **App typecheck and build:** Node 22, `npm ci`, `tsc` typecheck, production `electron-vite` build.

## Engineering decisions

- **Local-first, zero running cost.** Everything heavy runs on the user's machine. Paid services were ruled out, which shaped choices like using the Claude Code CLI with an existing plan, a free Gemini key as fallback, synthesized sound effects instead of licensed packs, and assisted posting where no free API exists.
- **Python sidecar instead of Node for media.** The best tools for transcription, computer vision and video (faster-whisper, OpenCV, FFmpeg) live in Python. FastAPI on localhost gives the UI a typed, testable boundary, and the backend can run and be tested without Electron.
- **Cache every expensive step on disk.** Each pipeline stage writes its result next to the source video. This makes jobs idempotent and resumable, lets "pick more" or re-renders reuse transcripts and framing, and makes bugs reproducible from a folder.
- **One GPU lock, many jobs.** A 6 GB laptop GPU cannot run two Whisper models at once, so only transcription is serialized while downloads and CPU renders overlap.
- **Degrade, don't fail.** Signals, providers and each picking stage can fail on their own; the pipeline always produces clips and records what fell back.
- **Preview mirrors render.** The editor draws captions, layouts and motion in HTML/CSS from the same style dictionary that the backend compiles to ASS and FFmpeg filters, so editing is instant and the final render matches what was approved.
- **Campaign rules as data, not code.** Briefs are parsed into a typed rules dictionary where "not specified" means "use app defaults". Nothing is hard-coded for a specific campaign.
- **Human in the loop.** AI proposes, the user approves. Approvals, rejections and trims feed back into later picks for the same campaign.
- **Official APIs first, honest fallbacks.** Posting uses official APIs where they are available for free, and an assisted window (the user presses Post) everywhere else, rather than automating around platform rules.
- **Observable failures.** Errors from the worker, publisher, API and UI land in one Problems list with tracebacks.

## Project structure

```
clip-studio/
├── app/                          Electron + React desktop app
│   └── src/
│       ├── main/                 main process: backend sidecar, tray, notifications, posting windows
│       ├── preload/              typed, context-isolated bridges to the renderer
│       └── renderer/src/
│           ├── views/            Create, Campaigns, Clip editor, Posts, Settings, Problems
│           ├── components/       clip grid, timeline, scorecard, posting, ui/
│           │   └── editor/       live preview and one file per editor panel (style, captions, layout, images, motion)
│           └── lib/              API client (api.ts) + types, websocket hook, caption/motion logic, framing math
├── backend/
│   ├── clipstudio/
│   │   ├── api/                  FastAPI app: context, request models, routes/ (system, jobs, clips, campaigns, media, posting)
│   │   ├── worker/               job queue (JobQueue) + parts: pipeline, rendering, editor, framing, drafts, texts, library
│   │   ├── engine/               proc, downloader (yt-dlp), transcriber (faster-whisper), layout, overlays, upscale, render
│   │   ├── reframe.py            face/shot/webcam analysis and camera paths
│   │   ├── styles.py             caption styles, ASS generation, pause/filler cuts
│   │   ├── motion.py             zoom punches, synthesized SFX, music
│   │   ├── campaigns.py          campaign rules from text/PDF via AI
│   │   ├── publish.py            per-platform post texts, rule checks, export
│   │   ├── posting.py            accounts and posting queue slots
│   │   ├── social.py             YouTube and Instagram API clients
│   │   ├── publisher.py          posts due items automatically
│   │   ├── problems.py           error log + failed items
│   │   ├── db.py, settings.py    SQLite store, user settings
│   │   └── ai/                   providers, router, smart picker, signals, taste learning, prompts
│   └── tests/                    pytest suite
├── .github/workflows/tests.yml   CI
├── setup.bat, start.bat          one-time setup and launcher (Windows)
└── update.ps1                    pull, install and restart
```

## Limitations and next steps

- Windows is the primary target; packaging for macOS and Linux has not been done.
- Assisted posting depends on each site's upload page and can break when the page changes.
- Smart picking costs more AI time than the classic picker (several model calls per video).
- Kick chat replay is not used as a signal because it has no official access.
- Possible next steps: performance feedback from posted clips (views) back into picking, B-roll cutaways, and fully local models as a picking provider.

---

Only clip videos that a campaign or rights holder gives you permission to use.
