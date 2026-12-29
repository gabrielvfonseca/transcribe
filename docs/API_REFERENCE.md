# API REFERENCE

Local FastAPI server (default): `http://127.0.0.1:8787`

This API is designed for the local single-user UI. Job state is kept in memory, while job files are stored under `jobs/<job_id>/`.

## Endpoints

### `GET /`
Serves the web UI (`static/index.html`).

### `GET /api/health`
Checks local dependencies.

Response includes:
- `ok` (boolean)
- `ffmpeg` status/path/error
- `faster_whisper` import status/error

### `POST /api/jobs`
Creates and starts a transcription job.

Request (`multipart/form-data`):
- `file` (required): video file
- `model_size` (optional, default `small`): e.g. `base`, `small`, `medium`
- `language` (optional, default `pt`)
- `beam_size` (optional, default `5`)
- `vad_filter` (optional, default `true`)

Behavior notes:
- Upload size limit: 2 GB.
- Language is normalized to Portuguese (`pt`) by the backend.
- Processing runs in a background thread.

### `POST /api/jobs/multi`
Creates and starts a multi-pass transcription job (used for higher-accuracy/reconciliation flows).

Request (`multipart/form-data`):
- `file` (required)
- `language` (optional, default `pt`)
- `vad_filter` (optional, default `true`)

### `GET /api/jobs/{job_id}`
Returns the current job state (status, stage, percent, message, result/error).

### `GET /api/jobs/{job_id}/events`
Server-Sent Events (SSE) stream of job updates.

- Emits `data: <job-json>` on changes
- Emits `event: end` when job is `done` or `error`

### `GET /api/jobs/{job_id}/download/{kind}`
Downloads a generated artifact.

`kind` values:
- `jsx` (`legendas_ae.jsx`)
- `srt` (`legendas.srt`)
- `vtt` (`legendas.vtt`)
- `txt` (`transcricao.txt`)

### `GET /api/jobs/{job_id}/preview`
Returns a small preview payload for the UI:

```json
{
  "srt": "...",
  "txt": "..."
}
```
