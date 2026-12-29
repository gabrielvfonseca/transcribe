# PROJECT OVERVIEW

## What This Is

**Transcribe** is a local macOS app that turns a video's audio into subtitles. It runs entirely on the user's machine (no video/audio upload to external services).

## Core Flow

1. User selects a video file in the web UI.
2. The FastAPI backend creates a job and stores files under `jobs/<job_id>/`.
3. FFmpeg extracts/normalizes audio to 16 kHz mono WAV.
4. `faster-whisper` transcribes the audio locally (Portuguese by default).
5. The app exports subtitle/text outputs and a JSX script for Adobe After Effects.

## Tech Stack

- **Backend:** Python, FastAPI, Uvicorn
- **Transcription:** `faster-whisper`
- **Media processing:** FFmpeg / ffprobe
- **Frontend:** Static HTML/CSS/vanilla JS served by FastAPI (`static/`)

## Main Files

- `app.py` — local web server, job API, SSE progress stream, file downloads
- `transcribe.py` — FFmpeg helpers, transcription, segment post-processing, exporters (SRT/VTT/TXT/JSX)
- `static/index.html` — UI markup
- `static/app.js` — UI logic (upload, progress, preview/download)
- `static/styles.css` — UI styles
- `scripts/run.sh` — local run helper
- `scripts/transcribe.command` — macOS launcher

## Fixed Transcription Defaults

The UI runs with fixed defaults:

- Language: `pt` (Portuguese)
- Model: `small`
- VAD filter: enabled
- Beam size: `5`

## Outputs

Each completed job can produce:

- `AE.jsx` — After Effects script (editable text layers, one per subtitle segment)
- `subtitles.srt` — standard subtitles
- `subtitles.vtt` — web subtitles
- `transcript.txt` — plain-text transcript
