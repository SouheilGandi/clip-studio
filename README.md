# Clip Studio

A free, personal desktop app that turns campaign video links into ready-to-post 9:16 clips
(TikTok, Reels, Shorts): paste links, walk away, come back to clips.

Plan: [Free clipping desktop app plan](https://claude.ai/artifact/RgK5CqTQieqGpifsCRVfQA)

![Queue](docs/queue.png)

## How it works

```
Electron app (React + TypeScript)
   │  HTTP + websocket on 127.0.0.1:8765
   ▼
Python backend (FastAPI, conda env "clip")
   job queue (SQLite) ─ download (yt-dlp) ─ transcribe (faster-whisper, GPU)
                      ─ AI picks (Claude Code → Gemini fallback) ─ render (OpenCV + ffmpeg)
```

- **Queue:** several videos run at once, but only one uses the GPU at a time (6 GB laptop GPU).
- **Resumable:** transcripts and picks are cached in each video's folder, so "Run again" skips
  finished steps. Jobs interrupted by closing the app resume on the next start.
- **AI picking:** tried in the order set in Settings.
  1. **Claude** through the Claude Code CLI (`claude -p --output-format json`), signed in with your Claude plan, so no extra cost. It shares your plan's usage limits.
  2. **Gemini Flash** with a free AI Studio key. If a model says "high demand", the next model is tried.
  The prompt is also saved as `transcript_for_claude.txt` in every video folder for manual copy-paste.
- **Smart picking** (Settings → Clip picking, default): free viewer signals are marked on the transcript
  (YouTube "most replayed", Twitch chat spikes when Twitch allows it, loud moments in the audio; cached in
  `signals.json`). A fast model (`claude_scan_model`, sonnet) scouts 15-minute parts in parallel for ~20
  candidates, the strongest model (`claude_final_model`, opus) ranks them, marks a scorecard (hook, payoff,
  no context needed, emotion, broad appeal, campaign rules) and quotes the exact first/last words, which are
  snapped to word timestamps. A critic pass drops weak picks. Approvals, rejections, trims and clips you add
  in a campaign are fed back as taste examples. Every stage degrades (classic picker as last resort);
  `pick_report.json` says what happened. Compare both pickers on past projects with
  `python -m clipstudio.compare [project ids]` (run in `backend`, writes a report to `<data>\compare\`).
- **Posting:** add your accounts in Settings → Social accounts. **YouTube** (YouTube Data API, connect once
  in your normal browser with your own free Google client) and **Instagram** (Instagram API, Business/Creator
  accounts, token from your own Meta app) post by themselves through the official APIs, like clipping websites.
  **TikTok** only allows public API posts for reviewed apps, so it opens the upload page in a window with its own
  saved login, attaches the clip and types the caption, and you press Post. Post now or add to the queue: posts
  are spread over your posting times (one clip per account per time, never the same clip on two accounts at once).
  Windows notifications tell you when a TikTok post is due and when automatic posts went out (or failed, with Retry).
  The Posts tab copies all post links of a campaign for submission. Closing the window keeps the app in the tray,
  and it starts with Windows.
- **Files:** each video gets `work\<id>_<title>\` with `source.mp4`, `transcript.json`, `picks.json`
  and `clips\NN_title.mp4`. Settings live in `%APPDATA%\ClipStudio\settings.json` (the Gemini key stays there, never in this repo).

## Setup (Windows, once)

Needs the conda env `clip` from the v1 clipping-workflow setup, ffmpeg, and Node 20+.

1. If Node is older than 20: `nvm install 22` then `nvm use 22` (your Node 18 stays installed).
2. Install [Claude Code](https://docs.claude.com/en/docs/claude-code) if missing, run `claude` once and sign in.
3. Run `setup.bat` in this folder.
4. Run `start.bat`. In **Settings**, paste your Gemini key and check both AI pickers show "ready".

## Development

```bash
# backend tests (ffmpeg needed)
cd backend && pip install -r requirements-dev.txt && python -m pytest -q
# run backend alone
cd backend && python -m clipstudio --port 8765
# app
cd app && npm install && npm run dev     # npm run build / npm run dist:win for an installer
```

## Roadmap

1. Backend + queue + app shell ← this version
2. Review screen: previews, approve/reject, timeline with draggable picks, nudges, "pick more"
3. Presets per campaign + more settings
4. Manual Claude/DeepSeek copy-paste flow in the UI, approve/reject stats
5. Later: local AI (Ollama), silence trimming, zooms, keyword colour captions

Only clip videos a campaign gives you permission to use.
