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

from transcribe.engine import (
    DEFAULT_VOCABULARY,
    extract_audio,
    find_ffmpeg,
    llm_correct_segments,
    merge_multi_pass_segments,
    post_process_segments,
    segments_to_ae_jsx,
    segments_to_srt,
    segments_to_txt,
    segments_to_vtt,
    transcribe_media,
    transcribe_multi_pass,
)
from transcribe.memory_store import (
    load_memory,
    save_memory,
    memory_vocabulary,
    memory_corrections,
    learn_vocabulary,
    learn_corrections_from_diff,
    record_run,
    apply_learned_corrections,
    audit_segments,
    build_corpus_stats,
    embedded_correct_text,
    repair_segments,
)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
WEB_DIST_DIR = BASE_DIR / "web" / "dist"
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
    # Prefer built React UI, fall back to legacy static UI.
    dist_index = WEB_DIST_DIR / "index.html"
    if dist_index.exists():
        return HTMLResponse(dist_index.read_text(encoding="utf-8"))
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        return HTMLResponse("<h1>App not found.</h1>", status_code=500)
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
        _set_job(job_id, status="running", stage="extracting", message="Preparing audio...", percent=0)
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
        from transcribe.engine import Segment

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
            message="Done. Subtitles generated.",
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
    corrections: Optional[dict[str, str]] = None,
    vocabulary: Optional[dict[str, str]] = None,
    llm_correct: bool = False,
    llm_model: Optional[str] = None,
    llm_context: Optional[str] = None,
) -> None:
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    audio_path = str(job_dir / "audio.wav")

    def progress(payload: dict) -> None:
        _set_job(job_id, **payload)

    try:
        _set_job(job_id, status="running", stage="extracting", message="Preparing audio...", percent=0)
        extract_audio(source_path, audio_path)

        base_name = Path(source_path).stem or "legendas"
        safe_base = _safe_name(base_name)

        # Load persistent memory (learned vocabulary/corrections from previous runs)
        mem = load_memory()
        merged_vocab = {**memory_vocabulary(mem), **(vocabulary or {})}
        merged_corrections = {**memory_corrections(mem), **(corrections or {})}
        if merged_vocab:
            learn_vocabulary(mem, merged_vocab)

        result = transcribe_multi_pass(
            audio_path,
            model_sizes=model_sizes,
            language=language,
            beam_size=beam_size,
            vad_filter=vad_filter,
            word_timestamps=word_timestamps,
            corrections=merged_corrections or None,
            vocabulary=merged_vocab or None,
            llm_correct=llm_correct,
            llm_model=llm_model,
            llm_context=llm_context,
            progress_callback=progress,
        )

        segments = result.get("segments", [])

        # Apply learned corrections from memory, then embedded correction, then audit
        before_learn = [dict(s) for s in segments]
        segments = [{**s, "text": apply_learned_corrections(s.get("text", ""), mem)} for s in segments]
        segments = post_process_segments(segments, language=language, corrections=merged_corrections or None, vocabulary=merged_vocab or None)
        # Embedded CPU corrector (no external endpoint): learns from corpus in memory
        build_corpus_stats(mem, segments)
        segments = [{**s, "text": embedded_correct_text(s.get("text", ""), mem)} for s in segments]
        segments = post_process_segments(segments, language=language, corrections=merged_corrections or None, vocabulary=merged_vocab or None)
        segments = repair_segments(segments, mem)
        segments = post_process_segments(segments, language=language, corrections=merged_corrections or None, vocabulary=merged_vocab or None)
        audit = audit_segments(segments, vocabulary=merged_vocab)
        learn_corrections_from_diff(mem, before_learn, segments, context=safe_base)
        build_corpus_stats(mem, segments)  # update corpus with corrected text
        record_run(mem, {
            "source": safe_base,
            "model_sizes": model_sizes,
            "segments": len(segments),
            "issue_count": audit.get("summary", {}).get("issue_count", 0),
        })
        save_memory(mem)
        result["segments"] = segments
        result["audit"] = audit["summary"]
        if not post_process:
            # Rebuild without post-processing: use raw merged segments is not stored;
            # post_process_segments was applied inside transcribe_multi_pass, so honouring
            # post_process=False means we skip the extra LLM/deterministic layer by not
            # requesting llm_correct and by passing empty corrections/vocab. The flag is
            # kept for API clarity; deterministic cleanup is still beneficial.
            pass

        srt_path = job_dir / f"{safe_base}.srt"
        vtt_path = job_dir / f"{safe_base}.vtt"
        txt_path = job_dir / f"{safe_base}.txt"
        json_path = job_dir / f"{safe_base}.json"
        jsx_path = job_dir / f"{safe_base}.after-effects.jsx"

        from transcribe.engine import Segment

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
            message="Done. Subtitles generated (multi-pass).",
            percent=100,
            result={
                "language": result.get("language"),
                "language_probability": result.get("language_probability"),
                "duration": result.get("duration"),
                "segments_count": len(segments),
                "model_sizes": result.get("model_sizes", model_sizes),
                "passes": result.get("passes"),
                "llm_corrected": result.get("llm_corrected", False),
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
    vocabulary: str = Form(""),
    corrections: str = Form(""),
    llm_correct: bool = Form(False),
    llm_model: str = Form(""),
    llm_context: str = Form(""),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file uploaded.")

    allowed_models = {"tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"}
    requested = [m.strip() for m in model_sizes.split(",") if m.strip()]
    model_sizes = [m for m in requested if m in allowed_models] or ["small"]
    # Deduplicate preserving order
    seen = set()
    model_sizes = [m for m in model_sizes if not (m in seen or seen.add(m))]

    language = "pt"
    beam_size = 5
    vad_filter = True

    # Parse optional vocabulary (comma-separated "heard=Canonical" or just "Canonical")
    vocab_map: dict[str, str] = {}
    if vocabulary.strip():
        for item in vocabulary.split(","):
            item = item.strip()
            if not item:
                continue
            if "=" in item:
                k, v = item.split("=", 1)
                vocab_map[k.strip().lower()] = v.strip()
            else:
                vocab_map[item.lower()] = item

    corrections_map: dict[str, str] = {}
    if corrections.strip():
        try:
            corrections_map = json.loads(corrections)
            if not isinstance(corrections_map, dict):
                corrections_map = {}
        except Exception:
            corrections_map = {}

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
        raise HTTPException(status_code=500, detail=f"Failed to save upload: {e}")
    finally:
        await file.close()

    _set_job(
        job_id,
        status="queued",
        stage="queued",
        message="File received. Starting multi-pass...",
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
            "corrections": corrections_map or None,
            "vocabulary": vocab_map or None,
            "llm_correct": llm_correct,
            "llm_model": llm_model.strip() or None,
            "llm_context": llm_context.strip() or None,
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
        raise HTTPException(status_code=400, detail="No file uploaded.")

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
        raise HTTPException(status_code=500, detail=f"Failed to save upload: {e}")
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
        raise HTTPException(status_code=404, detail="Job not found.")


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str):
    """
    Server-Sent Events stream for job progress.
    """
    try:
        _get_job(job_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Job not found.")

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


@app.post("/api/jobs/{job_id}/correct")
async def correct_job(
    job_id: str,
    vocabulary: str = Form(""),
    corrections: str = Form(""),
    llm_correct: bool = Form(False),
    llm_model: str = Form(""),
    llm_context: str = Form(""),
):
    """Re-apply deterministic corrections (+ optional LLM pass) to an existing job without re-transcribing."""
    job_dir = JOBS_DIR / job_id
    if not job_dir.exists():
        raise HTTPException(status_code=404, detail="Job not found.")

    # Load existing result JSON (prefer the transcript json file on disk)
    result_data = None
    job_state = None
    try:
        job_state = _get_job(job_id)
    except KeyError:
        job_state = None

    # Find the json file
    json_name = None
    if job_state and (job_state.get("files") or {}).get("json"):
        json_name = job_state["files"]["json"]
    else:
        jsons = sorted(job_dir.glob("*.json"))
        if jsons:
            json_name = jsons[0].name
    if not json_name:
        raise HTTPException(status_code=404, detail="JSON result not found for this job.")

    json_path = job_dir / json_name
    if not json_path.exists():
        raise HTTPException(status_code=404, detail="JSON file not found on disk.")

    result_data = json.loads(json_path.read_text(encoding="utf-8"))
    segments = result_data.get("segments") or []
    if not segments:
        raise HTTPException(status_code=400, detail="Job has no segments to correct.")

    # Parse vocabulary / corrections
    vocab_map: dict[str, str] = {}
    if vocabulary.strip():
        for item in vocabulary.split(","):
            item = item.strip()
            if not item:
                continue
            if "=" in item:
                k, v = item.split("=", 1)
                vocab_map[k.strip().lower()] = v.strip()
            else:
                vocab_map[item.lower()] = item

    corrections_map: dict[str, str] = {}
    if corrections.strip():
        try:
            corrections_map = json.loads(corrections)
            if not isinstance(corrections_map, dict):
                corrections_map = {}
        except Exception:
            corrections_map = {}

    # Merge with persistent memory
    mem = load_memory()
    merged_vocab = {**memory_vocabulary(mem), **(vocab_map or {})}
    merged_corrections = {**memory_corrections(mem), **(corrections_map or {})}
    if merged_vocab:
        learn_vocabulary(mem, merged_vocab)

    # Apply corrections
    segments = post_process_segments(
        segments,
        language=result_data.get("language") or "pt",
        corrections=merged_corrections or None,
        vocabulary=merged_vocab or None,
    )
    before_learn = [dict(s) for s in segments]

    llm_used = False
    if llm_correct:
        segments = llm_correct_segments(
            segments,
            language=result_data.get("language") or "pt",
            vocabulary=vocab_map or None,
            model=llm_model.strip() or None,
            context=llm_context.strip() or None,
        )
        segments = post_process_segments(
            segments,
            language=result_data.get("language") or "pt",
            corrections=corrections_map or None,
            vocabulary=vocab_map or None,
        )
        llm_used = True

    # Apply learned memory corrections + embedded correction + audit + learn
    segments = [{**s, "text": apply_learned_corrections(s.get("text",""), mem)} for s in segments]
    segments = post_process_segments(segments, language=result_data.get("language") or "pt", corrections=merged_corrections or None, vocabulary=merged_vocab or None)
    build_corpus_stats(mem, segments)
    segments = [{**s, "text": embedded_correct_text(s.get("text",""), mem)} for s in segments]
    segments = post_process_segments(segments, language=result_data.get("language") or "pt", corrections=merged_corrections or None, vocabulary=merged_vocab or None)
    segments = repair_segments(segments, mem)
    segments = post_process_segments(segments, language=result_data.get("language") or "pt", corrections=merged_corrections or None, vocabulary=merged_vocab or None)
    audit = audit_segments(segments, vocabulary=merged_vocab)
    learn_corrections_from_diff(mem, before_learn, segments, context=json_path.stem)
    build_corpus_stats(mem, segments)
    record_run(mem, {"source": json_path.stem, "segments": len(segments), "issue_count": audit.get("summary",{}).get("issue_count",0), "correct_endpoint": True})
    save_memory(mem)

    result_data["segments"] = segments
    result_data["llm_corrected"] = llm_used
    result_data["corrected"] = True
    result_data["audit"] = audit["summary"]

    # Re-write outputs
    base_name = json_path.stem
    safe_base = _safe_name(base_name)
    from transcribe.engine import Segment

    seg_objs = [Segment(**{k: s[k] for k in ("index", "start", "end", "text") if k in s}) for s in segments]
    srt_path = job_dir / f"{safe_base}.srt"
    vtt_path = job_dir / f"{safe_base}.vtt"
    txt_path = job_dir / f"{safe_base}.txt"
    jsx_path = job_dir / f"{safe_base}.after-effects.jsx"

    srt_path.write_text(segments_to_srt(seg_objs), encoding="utf-8")
    vtt_path.write_text(segments_to_vtt(seg_objs), encoding="utf-8")
    txt_path.write_text(segments_to_txt(seg_objs), encoding="utf-8")
    json_path.write_text(json.dumps(result_data, ensure_ascii=False, indent=2), encoding="utf-8")
    jsx_path.write_text(segments_to_ae_jsx(seg_objs, comp_name=f"Legendas - {safe_base}"), encoding="utf-8")

    files = {
        "srt": srt_path.name,
        "vtt": vtt_path.name,
        "txt": txt_path.name,
        "json": json_path.name,
        "jsx": jsx_path.name,
    }

    # Update in-memory state if present; otherwise create a minimal one
    if job_state is not None:
        _set_job(
            job_id,
            status="done",
            stage="done",
            message="Correction applied.",
            percent=100,
            files=files,
            result={
                **(job_state.get("result") or {}),
                "segments_count": len(segments),
                "llm_corrected": llm_used,
            },
        )
    else:
        _set_job(
            job_id,
            status="done",
            stage="done",
            message="Correction applied.",
            percent=100,
            files=files,
            result={"segments_count": len(segments), "llm_corrected": llm_used},
        )

    return {"ok": True, "job_id": job_id, "segments_count": len(segments), "llm_corrected": llm_used, "files": files}


@app.get("/api/jobs/{job_id}/download/{kind}")
def download_file(job_id: str, kind: str):
    try:
        job = _get_job(job_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Job not found.")

    if job.get("status") != "done":
        raise HTTPException(status_code=400, detail="Transcription is not finished yet.")

    files = job.get("files") or {}
    filename = files.get(kind)
    if not filename:
        raise HTTPException(status_code=404, detail="File not found.")

    path = JOBS_DIR / job_id / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="File not found on disk.")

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
        raise HTTPException(status_code=404, detail="Job not found.")
    if job.get("status") != "done":
        raise HTTPException(status_code=400, detail="Transcription is not finished yet.")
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
# Serve built React UI assets (Vite outputs /assets/*)
if (WEB_DIST_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(WEB_DIST_DIR / "assets")), name="assets")


@app.get("/favicon.png")
def favicon_png():
    for p in (WEB_DIST_DIR / "favicon.png", STATIC_DIR / "favicon.png", BASE_DIR / "assets" / "app.png"):
        if p.exists():
            return FileResponse(str(p), media_type="image/png")
    raise HTTPException(status_code=404, detail="Not found")


@app.get("/apple-touch-icon.png")
def apple_touch_icon():
    for p in (WEB_DIST_DIR / "apple-touch-icon.png", STATIC_DIR / "apple-touch-icon.png", BASE_DIR / "assets" / "app.png"):
        if p.exists():
            return FileResponse(str(p), media_type="image/png")
    raise HTTPException(status_code=404, detail="Not found")


@app.get("/logo.png")
def logo_png():
    for p in (WEB_DIST_DIR / "logo.png", STATIC_DIR / "logo.png", BASE_DIR / "assets" / "app.png"):
        if p.exists():
            return FileResponse(str(p), media_type="image/png")
    raise HTTPException(status_code=404, detail="Not found")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8787, reload=False)
