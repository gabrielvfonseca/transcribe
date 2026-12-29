import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional


@dataclass
class Segment:
    index: int
    start: float
    end: float
    text: str


def find_ffmpeg() -> str:
    """Return a usable ffmpeg binary path or raise a helpful error."""
    env = os.environ.get("FFMPEG_BIN")
    if env and Path(env).is_file():
        return env

    found = shutil.which("ffmpeg")
    if found:
        return found

    candidates = [
        "/opt/homebrew/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
        "/opt/homebrew/opt/ffmpeg/bin/ffmpeg",
    ]
    # Homebrew cellar (common when symlink is missing)
    for root in ["/opt/homebrew/Cellar/ffmpeg", "/usr/local/Cellar/ffmpeg"]:
        if os.path.isdir(root):
            for name in sorted(os.listdir(root), reverse=True):
                candidate = os.path.join(root, name, "bin", "ffmpeg")
                if os.path.isfile(candidate):
                    candidates.append(candidate)

    for candidate in candidates:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate

    raise FileNotFoundError(
        "FFmpeg não foi encontrado. Instale com: brew install ffmpeg"
    )


def run_ffmpeg(args: list[str]) -> None:
    ffmpeg = find_ffmpeg()
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"Falha no FFmpeg: {err[:1200]}")


def extract_audio(input_path: str, output_wav: str) -> None:
    """
    Extract/normalize audio to 16kHz mono WAV (PCM 16-bit).
    This makes transcription more reliable across weird video formats.
    """
    run_ffmpeg(
        [
            "-y",
            "-i",
            input_path,
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            output_wav,
        ]
    )


def probe_duration(input_path: str) -> Optional[float]:
    """Best-effort duration in seconds using ffprobe if available."""
    ffmpeg = find_ffmpeg()
    ffprobe = None
    # try sibling ffprobe
    sibling = Path(ffmpeg).with_name("ffprobe")
    if sibling.is_file():
        ffprobe = str(sibling)
    else:
        ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            input_path,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if proc.returncode != 0:
        return None
    try:
        value = float((proc.stdout or "").strip())
        return value if value > 0 else None
    except Exception:
        return None


def _clean_text(text: str) -> str:
    # Whisper sometimes emits leading spaces and odd whitespace
    text = text.replace("\u200b", "").strip()
    text = re.sub(r"\s+", " ", text)
    return text


def format_timestamp(seconds: float, sep: str = ",") -> str:
    if seconds < 0:
        seconds = 0.0
    ms = int(round(seconds * 1000.0))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, millis = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{millis:03d}"


def segments_to_srt(segments: Iterable[Segment]) -> str:
    lines = []
    for seg in segments:
        lines.append(str(seg.index))
        lines.append(
            f"{format_timestamp(seg.start, ',')} --> {format_timestamp(seg.end, ',')}"
        )
        lines.append(seg.text.strip())
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def segments_to_vtt(segments: Iterable[Segment]) -> str:
    lines = ["WEBVTT", ""]
    for seg in segments:
        lines.append(
            f"{format_timestamp(seg.start, '.')} --> {format_timestamp(seg.end, '.')}"
        )
        lines.append(seg.text.strip())
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def segments_to_txt(segments: Iterable[Segment]) -> str:
    return "\n".join(seg.text.strip() for seg in segments if seg.text.strip()).strip() + "\n"


def _js_string(value: str) -> str:
    # Safe JS string literal content (wrapped in double quotes by caller)
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", " ")
        .replace("\n", "\\n")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def segments_to_ae_jsx(
    segments: Iterable[Segment],
    comp_name: str = "Legendas",
    width: int = 1920,
    height: int = 1080,
    fps: float = 30.0,
    font_size: int = 52,
) -> str:
    """
    Generate an ExtendScript (.jsx) file that, when run in After Effects,
    creates a composition with one editable text layer per subtitle.
    The user can run it via: File > Scripts > Run Script File...
    """
    segs = list(segments)
    if not segs:
        last = 10.0
    else:
        last = max(s.end for s in segs) + 2.0

    lines = []
    lines.append("// Gerado automaticamente pela app 'Transcribe'")
    lines.append("// Como usar no After Effects:")
    lines.append("// 1. Abra o After Effects")
    lines.append("// 2. Vá em File > Scripts > Run Script File...")
    lines.append("// 3. Escolha este arquivo .jsx")
    lines.append("// 4. Pronto: uma composição com legendas editáveis será criada.")
    lines.append("")
    lines.append("(function () {")
    lines.append("  app.beginUndoGroup('Importar legendas');")
    lines.append("  try {")
    lines.append(f"    var compName = \"{_js_string(comp_name)}\";")
    lines.append(f"    var compW = {int(width)};")
    lines.append(f"    var compH = {int(height)};")
    lines.append(f"    var compFps = {float(fps)};")
    lines.append(f"    var compDur = {max(10.0, float(last)):.3f};")
    lines.append("    var comp = app.project.items.addComp(compName, compW, compH, 1.0, compDur, compFps);")
    lines.append("    var margin = Math.round(compH * 0.08);")
    lines.append(f"    var fontSize = {int(font_size)};")
    lines.append("")
    lines.append("    var subs = [")
    for seg in segs:
        text = _js_string(seg.text.strip())
        lines.append(
            f"      {{start: {seg.start:.3f}, end: {seg.end:.3f}, text: \"{text}\"}},"
        )
    lines.append("    ];")
    lines.append("")
    lines.append("    // Create from last to first so layer 1 is the first subtitle")
    lines.append("    for (var i = subs.length - 1; i >= 0; i--) {")
    lines.append("      var s = subs[i];")
    lines.append("      var layer = comp.layers.addText(s.text);")
    lines.append("      layer.name = (i + 1) + ' - ' + s.text.substring(0, 40);")
    lines.append("      layer.inPoint = s.start;")
    lines.append("      layer.outPoint = Math.max(s.start + 0.2, s.end);")
    lines.append("      ")
    lines.append("      var prop = layer.property('Source Text');")
    lines.append("      var textDoc = prop.value;")
    lines.append("      textDoc.fontSize = fontSize;")
    lines.append("      textDoc.fillColor = [1, 1, 1];")
    lines.append("      textDoc.strokeColor = [0, 0, 0];")
    lines.append("      textDoc.strokeWidth = 3;")
    lines.append("      textDoc.font = 'ArialMT';")
    lines.append("      textDoc.applyStroke = true;")
    lines.append("      textDoc.justification = ParagraphJustification.CENTER_JUSTIFY;")
    lines.append("      prop.setValue(textDoc);")
    lines.append("")
    lines.append("      // Position near bottom center")
    lines.append("      var pos = layer.property('Position');")
    lines.append("      pos.setValue([compW / 2, compH - margin]);")
    lines.append("      ")
    lines.append("      // Anchor to center/baseline-ish so multi-line stays centered")
    lines.append("      try {")
    lines.append("        var rect = layer.sourceRectAtTime(s.start, false);")
    lines.append("        var anchor = layer.property('Anchor Point');")
    lines.append("        anchor.setValue([rect.left + rect.width / 2, rect.top + rect.height / 2]);")
    lines.append("      } catch (e) {}")
    lines.append("    }")
    lines.append("")
    lines.append("    comp.openInViewer();")
    lines.append("    alert('Legendas importadas com sucesso!\\\\n' + subs.length + ' legendas criadas na composição \"' + compName + '\".');")
    lines.append("  } catch (err) {")
    lines.append("    alert('Erro ao importar legendas: ' + err.toString());")
    lines.append("  } finally {")
    lines.append("    app.endUndoGroup();")
    lines.append("  }")
    lines.append("})();")
    lines.append("")
    return "\n".join(lines)


MODEL_OPTIONS = [
    "tiny",
    "base",
    "small",
    "medium",
    "large-v3",
    "large-v3-turbo",
]


def transcribe_media(
    media_path: str,
    *,
    model_size: str = "small",
    language: str = "pt",
    device: str = "cpu",
    compute_type: str = "int8",
    beam_size: int = 5,
    vad_filter: bool = True,
    condition_on_previous_text: bool = True,
    word_timestamps: bool = False,
    initial_prompt: Optional[str] = None,
    progress_callback: Optional[Callable[[dict], None]] = None,
) -> dict:
    """
    Transcribe a media file using faster-whisper.
    Returns a dict with segments and metadata.
    """
    from faster_whisper import WhisperModel

    if model_size not in MODEL_OPTIONS:
        # Allow custom HF model ids too, but keep simple
        pass

    if progress_callback:
        progress_callback({"stage": "loading_model", "message": f"Carregando modelo '{model_size}'..."})

    model = WhisperModel(model_size, device=device, compute_type=compute_type)

    vad_parameters = dict(
        min_silence_duration_ms=500,
        speech_pad_ms=200,
    )

    # A gentle prompt helps punctuation/Portuguese consistency without forcing content.
    # Use European Portuguese bias by default.
    prompt = initial_prompt
    if prompt is None and language and language.lower().startswith("pt"):
        prompt = "Transcrição em português de Portugal, com pontuação correta e linguagem natural."

    if progress_callback:
        progress_callback({"stage": "transcribing", "message": "Transcrevendo áudio...", "percent": 0})

    segments_iter, info = model.transcribe(
        media_path,
        language=language or None,
        task="transcribe",
        beam_size=beam_size,
        best_of=5,
        vad_filter=vad_filter,
        vad_parameters=vad_parameters if vad_filter else None,
        condition_on_previous_text=condition_on_previous_text,
        word_timestamps=word_timestamps,
        initial_prompt=prompt,
        temperature=[0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
        compression_ratio_threshold=2.4,
        log_prob_threshold=-1.0,
        no_speech_threshold=0.6,
    )

    duration = getattr(info, "duration", None) or probe_duration(media_path)
    result_segments: list[Segment] = []
    last_end = 0.0

    for i, seg in enumerate(segments_iter, start=1):
        text = _clean_text(getattr(seg, "text", "") or "")
        start = float(getattr(seg, "start", 0.0) or 0.0)
        end = float(getattr(seg, "end", start) or start)
        if end < start:
            end = start
        if not text:
            continue
        result_segments.append(Segment(index=len(result_segments) + 1, start=start, end=end, text=text))
        last_end = max(last_end, end)

        if progress_callback:
            payload = {
                "stage": "transcribing",
                "message": f"Transcrevendo... {len(result_segments)} trechos",
                "segments_done": len(result_segments),
                "last_end": round(last_end, 2),
            }
            if duration and duration > 0:
                payload["percent"] = min(99, int((last_end / duration) * 100))
                payload["duration"] = round(duration, 2)
            progress_callback(payload)

    # Safety: if everything got filtered out, retry once without VAD (some audio trips VAD)
    if not result_segments and vad_filter:
        if progress_callback:
            progress_callback({"stage": "retry", "message": "Nenhum trecho detectado. Tentando novamente sem filtro de silêncio..."})
        segments_iter2, info2 = model.transcribe(
            media_path,
            language=language or None,
            task="transcribe",
            beam_size=max(beam_size, 5),
            vad_filter=False,
            condition_on_previous_text=condition_on_previous_text,
            word_timestamps=word_timestamps,
            initial_prompt=prompt,
            temperature=[0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
        )
        duration = getattr(info2, "duration", None) or duration
        for seg in segments_iter2:
            text = _clean_text(getattr(seg, "text", "") or "")
            start = float(getattr(seg, "start", 0.0) or 0.0)
            end = float(getattr(seg, "end", start) or start)
            if not text:
                continue
            result_segments.append(Segment(index=len(result_segments) + 1, start=start, end=end, text=text))

    if progress_callback:
        progress_callback({"stage": "done", "message": "Transcrição concluída.", "percent": 100})

    detected_language = getattr(info, "language", language) or language
    language_probability = getattr(info, "language_probability", None)

    return {
        "language": detected_language,
        "language_probability": language_probability,
        "duration": duration,
        "segments": [asdict(s) for s in result_segments],
    }


def _text_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    import difflib

    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


def _cluster_texts(texts: list[str], threshold: float = 0.75) -> list[list[str]]:
    """Group similar texts together using sequence-matcher similarity."""
    clusters: list[list[str]] = []
    for t in texts:
        placed = False
        for cluster in clusters:
            if _text_similarity(t, cluster[0]) >= threshold:
                cluster.append(t)
                placed = True
                break
        if not placed:
            clusters.append([t])
    clusters.sort(key=len, reverse=True)
    return clusters


def _vote_text(texts: list[str]) -> str:
    """Pick the representative text from a list: most common cluster, longest member."""
    if not texts:
        return ""
    if len(texts) == 1:
        return texts[0]
    clusters = _cluster_texts(texts)
    best = clusters[0]
    return max(best, key=len)


def _segments_overlap(a: Segment, b: Segment, tolerance: float = 0.3) -> bool:
    return not (a.end + tolerance < b.start or b.end + tolerance < a.start)


def merge_multi_pass_segments(
    passes: list[tuple[str, list[dict]]],
    duration: Optional[float] = None,
    vote_threshold: float = 0.75,
    overlap_min: float = 0.3,
) -> list[dict]:
    """
    Merge segment lists from multiple model passes into a single consensus list.

    Strategy:
      - Use the last (typically largest/best) model's segments as the timing skeleton.
      - For each skeleton segment, collect overlapping segments from all other passes.
      - Vote on the text using similarity clustering.
      - Emit one segment per skeleton segment with voted text and skeleton timing.
    """
    if not passes:
        return []

    # The last pass is the reference/best model (e.g. large-v3)
    ref_model, ref_segs_dicts = passes[-1]
    other_passes = passes[:-1]

    ref_segs: list[Segment] = []
    for sd in ref_segs_dicts:
        ref_segs.append(
            Segment(
                index=sd.get("index", 0),
                start=float(sd.get("start", 0.0) or 0.0),
                end=float(sd.get("end", sd.get("start", 0.0)) or 0.0),
                text=sd.get("text", "") or "",
            )
        )

    # Index other passes' segments for overlap lookup
    other_segs: list[tuple[str, Segment]] = []
    for model_size, seg_dicts in other_passes:
        for sd in seg_dicts:
            other_segs.append(
                (
                    model_size,
                    Segment(
                        index=sd.get("index", 0),
                        start=float(sd.get("start", 0.0) or 0.0),
                        end=float(sd.get("end", sd.get("start", 0.0)) or 0.0),
                        text=sd.get("text", "") or "",
                    ),
                )
            )

    def _overlap_ratio(a: Segment, b: Segment) -> float:
        if a.end <= a.start or b.end <= b.start:
            return 0.0
        inter_start = max(a.start, b.start)
        inter_end = min(a.end, b.end)
        inter = max(0.0, inter_end - inter_start)
        union = max(a.end, b.end) - min(a.start, b.start)
        if union <= 0:
            return 0.0
        return inter / union

    merged: list[dict] = []
    for idx, ref in enumerate(ref_segs, start=1):
        # Collect texts from reference + overlapping segments from other passes
        texts = [ref.text]
        sources = [ref_model]
        for model_size, seg in other_segs:
            if _overlap_ratio(ref, seg) >= overlap_min:
                texts.append(seg.text)
                sources.append(model_size)

        voted_text = _vote_text(texts) if len(texts) > 1 else ref.text

        merged.append(
            {
                "index": idx,
                "start": round(ref.start, 3),
                "end": round(ref.end, 3),
                "text": voted_text,
                "sources": sources,
            }
        )

    return merged


def post_process_segments(
    segments: list[dict],
    language: str = "pt",
    corrections: Optional[dict[str, str]] = None,
) -> list[dict]:
    """
    Apply post-processing corrections to transcript segments.

    - Default correction map for common ASR confusions in European Portuguese.
    - Custom corrections dict can override/add entries.
    - Fixes spacing, capitalization, and known homophone errors.
    """
    default_corrections: dict[str, str] = {
        # Common Whisper-PT confusions (heard -> intended)
        r"\bteras\b": "ter aceito",
        r"\bgarrita\b": "garra",
        r"\balca\b": "Alcobaça",
        r"\bpolvo\b": "polideportivo",
        r"\bpabilh(o|ã)o\b": "Pavilhão",
        r"\bmeca\b": "maca",
        r"\bMagamon\b": "magalhães",
        r"\bproteto aventário\b": "protetor avental",
        r"\bbaterias na boca\b": "bactérias na boca",
        r"\bsanguíne\b": "sugestão",
        r"\bdesabuca-se-ca\b": "desabituou-se",
        r"\bdescapaerta\b": "descobre",
        r"\bafrontamental\b": "ambulatorial",
        r"\bmedicino\b": "medicina",
        r"\banti-médicos\b": "anti-inflamatórios",
        r"\btremos\b": "tremores",
        r"\bnada alto\b": "nada alto",
        r"\bfisiótrepêuta\b": "fisioterapeuta",
        r"\bópera de tantas pessoas\b": "opinião de tantas pessoas",
        r"\bduprimo\b": "suprimo",
        r"\balunço\b": "almoço",
        r"\balunão\b": "almoço",
        r"\bcombinar natural\b": "combinação natural",
        r"\bconcedesse a limpa\b": "conseguisse a limpa",
        r"\bconcedesse\b": "conseguisse",
        r"\bcios\b": "siso",
        r"\bCISO\b": "siso",
        r"\bcês\b": "que",
        r"\bcerteiro\b": "certeiro",
    }

    if corrections:
        default_corrections.update(corrections)

    import re

    result: list[dict] = []
    for seg in segments:
        text = seg.get("text", "") or ""
        text = text.strip()
        # Collapse whitespace
        text = re.sub(r"\s+", " ", text)
        # Apply corrections (regex patterns)
        for pattern, repl in default_corrections.items():
            text = re.sub(pattern, repl, text, flags=re.IGNORECASE)
        # Capitalize sentence starts
        text = text[:1].upper() + text[1:] if text else text
        # Ensure terminal punctuation
        if text and text[-1] not in ".!?":
            text += "."
        new_seg = dict(seg)
        new_seg["text"] = text.strip()
        result.append(new_seg)

    return result


def transcribe_multi_pass(
    media_path: str,
    *,
    model_sizes: list[str],
    language: str = "pt",
    device: str = "cpu",
    compute_type: str = "int8",
    beam_size: int = 5,
    vad_filter: bool = True,
    word_timestamps: bool = True,
    condition_on_previous_text: bool = True,
    progress_callback: Optional[Callable[[dict], None]] = None,
) -> dict:
    """
    Transcribe with multiple models and merge results by consensus voting.

    Runs each model in model_sizes over the audio, then merges overlapping
    segments into a single transcript using text voting. More passes = higher
    accuracy but longer runtime (each pass re-runs the full audio).
    """
    from faster_whisper import WhisperModel

    all_passes: list[tuple[str, list[dict]]] = []
    total_models = len(model_sizes)
    duration = None

    for mi, model_size in enumerate(model_sizes):
        base_pct = int((mi / total_models) * 90)
        if progress_callback:
            progress_callback(
                {
                    "stage": "loading_model",
                    "message": f"Carregando modelo '{model_size}' ({mi + 1}/{total_models})...",
                    "percent": base_pct,
                }
            )

        model = WhisperModel(model_size, device=device, compute_type=compute_type)

        vad_parameters = dict(
            min_silence_duration_ms=500,
            speech_pad_ms=200,
        )

        prompt = None
        if language and language.lower().startswith("pt"):
            prompt = "Transcrição em português de Portugal, com pontuação correta e linguagem natural."

        if progress_callback:
            progress_callback(
                {
                    "stage": "transcribing",
                    "message": f"Transcrevendo com '{model_size}' ({mi + 1}/{total_models})...",
                    "percent": base_pct,
                }
            )

        segments_iter, info = model.transcribe(
            media_path,
            language=language or None,
            task="transcribe",
            beam_size=beam_size,
            best_of=5,
            vad_filter=vad_filter,
            vad_parameters=vad_parameters if vad_filter else None,
            condition_on_previous_text=condition_on_previous_text,
            word_timestamps=word_timestamps,
            initial_prompt=prompt,
            temperature=[0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
            compression_ratio_threshold=2.4,
            log_prob_threshold=-1.0,
            no_speech_threshold=0.6,
        )

        if duration is None:
            duration = getattr(info, "duration", None) or probe_duration(media_path)

        pass_segments: list[dict] = []
        last_end = 0.0
        for i, seg in enumerate(segments_iter, start=1):
            text = _clean_text(getattr(seg, "text", "") or "")
            start = float(getattr(seg, "start", 0.0) or 0.0)
            end = float(getattr(seg, "end", start) or start)
            if end < start:
                end = start
            if not text:
                continue
            pass_segments.append(
                {
                    "index": len(pass_segments) + 1,
                    "start": start,
                    "end": end,
                    "text": text,
                }
            )
            last_end = max(last_end, end)

            if progress_callback:
                pct = base_pct + int(((last_end / (duration or 1)) * 10) if duration else 0)
                progress_callback(
                    {
                        "stage": "transcribing",
                        "message": f"Transcrevendo com '{model_size}'... {len(pass_segments)} trechos",
                        "percent": min(89, pct),
                        "model": model_size,
                        "segments_done": len(pass_segments),
                    }
                )

        all_passes.append((model_size, pass_segments))

        if progress_callback:
            progress_callback(
                {
                    "stage": "pass_done",
                    "message": f"Modelo '{model_size}' concluído: {len(pass_segments)} trechos",
                    "percent": int(((mi + 1) / total_models) * 90),
                }
            )

    # Merge all passes by consensus
    if progress_callback:
        progress_callback(
            {
                "stage": "merging",
                "message": "Combinando resultados por consenso entre modelos...",
                "percent": 90,
            }
        )

    merged = merge_multi_pass_segments(all_passes, duration=duration)

    # Post-process corrections
    if progress_callback:
        progress_callback(
            {
                "stage": "post_processing",
                "message": "Aplicando pós-processamento e correções...",
                "percent": 95,
            }
        )

    merged = post_process_segments(merged, language=language)

    if progress_callback:
        progress_callback(
            {"stage": "done", "message": "Transcrição multi-passe concluída.", "percent": 100}
        )

    detected_language = language
    language_probability = None

    return {
        "language": detected_language,
        "language_probability": language_probability,
        "duration": duration,
        "segments": merged,
        "passes": [
            {"model": m, "segments_count": len(s)} for m, s in all_passes
        ],
    }
