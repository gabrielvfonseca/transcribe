# DEVELOPMENT

## Project Structure

```text
.
├── app.py                  # FastAPI app + job lifecycle + API endpoints
├── transcribe.py           # FFmpeg/transcription/export pipeline
├── static/                 # Frontend (index.html, app.js, styles.css)
├── scripts/                # Local launcher scripts
├── tests/                  # Tests (project test files)
├── docs/                   # Project documentation
├── jobs/                   # Runtime job outputs (generated locally)
├── requirements.txt        # Python runtime dependencies
├── pyproject.toml          # Python project config
├── package.json            # JS tooling scripts (oxlint/oxfmt)
├── oxlint.config.ts        # Oxlint configuration
└── oxfmt.config.ts         # Oxfmt configuration
```

## Local Backend Run

```bash
source .venv/bin/activate
python app.py
```

Server: `http://127.0.0.1:8787`

## JS Lint / Format (Frontend)

The repo includes Oxc tooling for the `static/` JavaScript.

```bash
npm run lint
npm run format
```

Configs:
- `oxlint.config.ts` (lint rules/categories/env)
- `oxfmt.config.ts` (format style)

## Runtime Artifacts

- `jobs/` contains per-job working files and generated outputs (audio, subtitles, transcript, JSX).
- `jobs/` is runtime data and can grow large; clean old job folders when needed.

## Notes

- The app is designed for local single-user use.
- Job state is in-memory (reset when the server restarts).
- Transcription quality/speed depends on model choice and machine performance.
