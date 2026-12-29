# SETUP AND USAGE

## Requirements (macOS)

- macOS
- Python 3.10+
- FFmpeg (`brew install ffmpeg` if missing)

Notes:
- The first run of a Whisper model may download model files. After that, transcription runs locally.
- FFmpeg is resolved from `FFMPEG_BIN`, `PATH`, or common Homebrew locations.

## Install (One Time)

```bash
cd /Users/gabrielfonseca/Desktop/transcribe
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## Run

### Easy (Recommended)

- Double-click `Transcribe.app` (Desktop), or
- Double-click `scripts/transcribe.command`

### Manual (Terminal)

```bash
cd /Users/gabrielfonseca/Desktop/transcribe
source .venv/bin/activate
python app.py
```

Then open: `http://127.0.0.1:8787`

## Use The App

1. Drag/drop a video file (MP4, MOV, MKV, AVI, etc.) into the UI.
2. Click **"Criar legendas"**.
3. Wait for extraction/transcription to finish.
4. Download the output you need (JSX/SRT/TXT/VTT).

## Import Into After Effects

1. Open After Effects.
2. Go to **File > Scripts > Run Script File...**
3. Select the downloaded `.jsx` file.
4. A composition is created with editable text layers (one layer per subtitle segment).

## Tips

- Cleaner audio gives better results (less echo/background noise).
- Long videos can take time on CPU; let the Mac work uninterrupted.
- If a difficult audio segment fails to detect speech, retry (the app includes a retry path for no-speech cases).
