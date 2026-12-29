import asyncio
import json
import os
import shutil
import threading
import logging
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from transcribe import (
    extract_audio,
    find_ffmpeg,
    merge_multi_pass_segments,
    post_process_segments,
    segments_to_ae_jsx,
    segments_to_srt,
    segments_to_txt,
    segments_to_vtt,
    transcribe_media,
    transcribe_multi_pass,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
JOBS_DIR = BASE_DIR / "jobs"
JOBS_DIR.mkdir(exist_ok=True)

app = FastAPI(title="Transcribe", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory job state (single-user local app)
JOBS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()
logger = logging.getLogger("transcribe")
logging.basicConfig(level=logging.INFO)
MAX_UPLOAD_BYTES = 2*1024*1024*1024


def _set_job(job_id: str, **updates: Any) -> None:
    with JOBS_LOCK:
        job = JOBS.setdefault(job_id, {"id": job_id})
        job.update(updates)


def _get_job(job_id: str) -> dict[str, Any]:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise KeyError(job_id)
        # return a copy to avoid races
        return json.loads(json.dumps(job))


def _safe_name(name: str) -> str:
    name = os.path.basename(name or "video")
    # keep extension if present
    stem, ext = os.path.splitext(name)
    safe_stem = "".join(c for c in stem if c.isalnum() or c in ("-", "_", " ", ".")).strip()
    safe_stem = safe_stem[:80] or "video"
    safe_ext = "".join(c for c in ext if c.isalnum() or c == ".")[:15]
    return safe_stem + safe_ext


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        return HTMLResponse("<h1>App não encontrado (static/index.html).</h1>", status_code=500)
    return HTMLResponse(index_path.read_text(encoding="utf-8"))


@app.get("/api/health")
def health() -> dict:
    ffmpeg_ok = True
    ffmpeg_path = None
    ffmpeg_error = None
    try:
        ffmpeg_path = find_ffmpeg()
    except Exception as e:
        ffmpeg_ok = False
        ffmpeg_error = str(e)

    # faster-whisper import check (do not load model here)
    fw_ok = True
    fw_error = None
    try:
        import faster_whisper  # noqa: F401
    except Exception as e:
        fw_ok = False
        fw_error = str(e)

    return {
        "ok": ffmpeg_ok and fw_ok,
        "ffmpeg": {"ok": ffmpeg_ok, "path": ffmpeg_path, "error": ffmpeg_error},
        "faster_whisper": {"ok": fw_ok, "error": fw_error},
    }


def _run_job(
    job_id: str,
    source_path: str,
    *,
    model_size: str,
    language: str,
    beam_size: int,
    vad_filter: bool,
) -> None:
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    audio_path = str(job_dir / "audio.wav")

    def progress(payload: dict) -> None:
        _set_job(job_id, **payload)

    try:
        _set_job(job_id, status="running", stage="extracting", message="Preparando o áudio do vídeo...", percent=0)
        extract_audio(source_path, audio_path)

        result = transcribe_media(
            audio_path,
            model_size=model_size,
            language=language,
            beam_size=beam_size,
            vad_filter=vad_filter,
            condition_on_previous_text=True,
            word_timestamps=False,
            progress_callback=progress,
        )

        segments = result.get("segments", [])
        # Build export files
        base_name = Path(source_path).stem or "legendas"
        safe_base = _safe_name(base_name)

        srt_path = job_dir / f"{safe_base}.srt"
        vtt_path = job_dir / f"{safe_base}.vtt"
        txt_path = job_dir / f"{safe_base}.txt"
        json_path = job_dir / f"{safe_base}.json"
        jsx_path = job_dir / f"{safe_base}.after-effects.jsx"

        # Re-hydrate segment objects for formatters
        from transcribe import Segment

        seg_objs = [Segment(**s) for s in segments]

        srt_path.write_text(segments_to_srt(seg_objs), encoding="utf-8")
        vtt_path.write_text(segments_to_vtt(seg_objs), encoding="utf-8")
        txt_path.write_text(segments_to_txt(seg_objs), encoding="utf-8")
        json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        jsx_path.write_text(
            segments_to_ae_jsx(seg_objs, comp_name=f"Legendas - {safe_base}"),
            encoding="utf-8",
        )

        _set_job(
            job_id,
            status="done",
            stage="done",
            message="Pronto! Legendas geradas com sucesso.",
            percent=100,
            result={
                "language": result.get("language"),
                "language_probability": result.get("language_probability"),
                "duration": result.get("duration"),
                "segments_count": len(segments),
            },
            files={
                "srt": srt_path.name,
                "vtt": vtt_path.name,
                "txt": txt_path.name,
                "json": json_path.name,
                "jsx": jsx_path.name,
            },
        )
    except Exception as e:
        _set_job(
            job_id,
            status="error",
            stage="error",
            message=f"Erro: {e}",
            error=str(e),
        )
    finally:
        # Clean up extracted audio to save disk (keep source + outputs)
        try:
            if os.path.exists(audio_path):
                os.remove(audio_path)
        except Exception:
            pass


def _run_job_multi(
    job_id: str,
    source_path: str,
    *,
    model_sizes: list[str],
    language: str,
    beam_size: int,
    vad_filter: bool,
    word_timestamps: bool,
    combine: bool,
    post_process: bool,
) -> None:
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    audio_path = str(job_dir / "audio.wav")

    def progress(payload: dict) -> None:
        _set_job(job_id, **payload)

    try:
        _set_job(job_id, status="running", stage="extracting", message="Preparando o áudio do vídeo...", percent=0)
        extract_audio(source_path, audio_path)

        base_name = Path(source_path).stem or "legendas"
        safe_base = _safe_name(base_name)

        result = transcribe_multi_pass(
            audio_path,
            model_sizes=model_sizes,
            language=language,
            beam_size=beam_size,
            vad_filter=vad_filter,
            word_timestamps=word_timestamps,
            progress_callback=progress,
        )

        segments = result.get("segments", [])

        srt_path = job_dir / f"{safe_base}.srt"
        vtt_path = job_dir / f"{safe_base}.vtt"
        txt_path = job_dir / f"{safe_base}.txt"
        json_path = job_dir / f"{safe_base}.json"
        jsx_path = job_dir / f"{safe_base}.after-effects.jsx"

        from transcribe import Segment

        seg_objs = [Segment(**{k: s[k] for k in ("index", "start", "end", "text") if k in s}) for s in segments]

        srt_path.write_text(segments_to_srt(seg_objs), encoding="utf-8")
        vtt_path.write_text(segments_to_vtt(seg_objs), encoding="utf-8")
        txt_path.write_text(segments_to_txt(seg_objs), encoding="utf-8")
        json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        jsx_path.write_text(
            segments_to_ae_jsx(seg_objs, comp_name=f"Legendas - {safe_base}"),
            encoding="utf-8",
        )

        _set_job(
            job_id,
            status="done",
            stage="done",
            message="Pronto! Legendas geradas com sucesso (multi-passe).",
            percent=100,
            result={
                "language": result.get("language"),
                "language_probability": result.get("language_probability"),
                "duration": result.get("duration"),
                "segments_count": len(segments),
                "passes": result.get("passes"),
            },
            files={
                "srt": srt_path.name,
                "vtt": vtt_path.name,
                "txt": txt_path.name,
                "json": json_path.name,
                "jsx": jsx_path.name,
            },
        )
    except Exception as e:
        _set_job(
            job_id,
            status="error",
            stage="error",
            message=f"Erro: {e}",
            error=str(e),
        )
    finally:
        try:
            if os.path.exists(audio_path):
                os.remove(audio_path)
        except Exception:
            pass


@app.post("/api/jobs/multi")
async def create_job_multi(
    file: UploadFile = File(...),
    model_sizes: str = Form("small,medium,large-v3"),
    language: str = Form("pt"),
    beam_size: int = Form(5),
    vad_filter: bool = Form(True),
    word_timestamps: bool = Form(True),
    combine: bool = Form(True),
    post_process: bool = Form(True),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="Nenhum arquivo enviado.")

    allowed_models = {"tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"}
    requested = [m.strip() for m in model_sizes.split(",") if m.strip()]
    model_sizes = [m for m in requested if m in allowed_models] or ["small"]
    # Deduplicate preserving order
    seen = set()
    model_sizes = [m for m in model_sizes if not (m in seen or seen.add(m))]

    language = "pt"
    beam_size = 5
    vad_filter = True

    job_id = uuid.uuid4().hex[:12]
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    safe_filename = _safe_name(file.filename)
    source_path = job_dir / safe_filename

    try:
        with open(source_path, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Falha ao salvar upload: {e}")
    finally:
        await file.close()

    _set_job(
        job_id,
        status="queued",
        stage="queued",
        message="Arquivo recebido. Iniciando multi-passe...",
        percent=0,
        filename=safe_filename,
        model_sizes=model_sizes,
        language=language,
    )

    thread = threading.Thread(
        target=_run_job_multi,
        args=(job_id, str(source_path)),
        kwargs={
            "model_sizes": model_sizes,
            "language": language,
            "beam_size": beam_size,
            "vad_filter": vad_filter,
            "word_timestamps": word_timestamps,
            "combine": combine,
            "post_process": post_process,
        },
        daemon=True,
    )
    thread.start()

    return {"job_id": job_id}


@app.post("/api/jobs")
async def create_job(
    file: UploadFile = File(...),
    model_size: str = Form("small"),
    language: str = Form("pt"),
    beam_size: int = Form(5),
    vad_filter: bool = Form(True),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="Nenhum arquivo enviado.")

    # Fixed configuration: standard Portuguese (Portugal) for simplicity/reliability.
    allowed_models = {"tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"}
    if model_size not in allowed_models:
        model_size = "small"
    model_size = "small"  # fixed for consistent, fast local results
    language = "pt"
    beam_size = 5
    vad_filter = True

    job_id = uuid.uuid4().hex[:12]
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    safe_filename = _safe_name(file.filename)
    source_path = job_dir / safe_filename

    # Save upload to disk in chunks
    try:
        with open(source_path, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Falha ao salvar upload: {e}")
    finally:
        await file.close()

    _set_job(
        job_id,
        status="queued",
        stage="queued",
        message="Arquivo recebido. Iniciando...",
        percent=0,
        filename=safe_filename,
        model_size=model_size,
        language=language,
    )

    thread = threading.Thread(
        target=_run_job,
        args=(job_id, str(source_path)),
        kwargs={
            "model_size": model_size,
            "language": language,
            "beam_size": beam_size,
            "vad_filter": vad_filter,
        },
        daemon=True,
    )
    thread.start()

    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    try:
        return _get_job(job_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Job não encontrado.")


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str):
    """
    Server-Sent Events stream for job progress.
    """
    try:
        _get_job(job_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Job não encontrado.")

    async def event_gen():
        last_payload = None
        while True:
            try:
                job = _get_job(job_id)
            except KeyError:
                break
            payload = json.dumps(job, ensure_ascii=False)
            if payload != last_payload:
                yield f"data: {payload}\n\n"
                last_payload = payload
            if job.get("status") in ("done", "error"):
                break
            await asyncio.sleep(0.7)

    return StreamingResponse(event_gen(), media_type="text/event-stream")


@app.get("/api/jobs/{job_id}/download/{kind}")
def download_file(job_id: str, kind: str):
    try:
        job = _get_job(job_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Job não encontrado.")

    if job.get("status") != "done":
        raise HTTPException(status_code=400, detail="A transcrição ainda não terminou.")

    files = job.get("files") or {}
    filename = files.get(kind)
    if not filename:
        raise HTTPException(status_code=404, detail="Arquivo não encontrado.")

    path = JOBS_DIR / job_id / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="Arquivo não encontrado no disco.")

    media_types = {
        "srt": "application/x-subrip",
        "vtt": "text/vtt",
        "txt": "text/plain; charset=utf-8",
        "json": "application/json",
        "jsx": "text/plain; charset=utf-8",
    }
    return FileResponse(
        str(path),
        media_type=media_types.get(kind, "application/octet-stream"),
        filename=filename,
    )


@app.get("/api/jobs/{job_id}/preview")
def preview(job_id: str):
    """Return SRT/VTT/TXT content for inline preview."""
    try:
        job = _get_job(job_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Job não encontrado.")
    if job.get("status") != "done":
        raise HTTPException(status_code=400, detail="A transcrição ainda não terminou.")
    files = job.get("files") or {}
    out = {}
    for kind in ("srt", "txt"):
        name = files.get(kind)
        if name:
            p = JOBS_DIR / job_id / name
            if p.exists():
                out[kind] = p.read_text(encoding="utf-8", errors="replace")
    return JSONResponse(out)


# Serve static assets (css/js)
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8787, reload=False)
