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


# Default vocabulary/corrections for European Portuguese podcast/domain terms.
# Keys are regex patterns; values are replacements. Add project-specific names here.
DEFAULT_CORRECTIONS: dict[str, str] = {
    r"\bteras\b": "ter aceito",
    r"\bgarrita\b": "garra",
    r"\balca\b": "Alcobaça",
    r"\bpolvo\b": "polidesportivo",
    r"\bpolva\b": "polidesportivo",
    r"\bSarninha\b": "Sardinha",
    r"\bespeteto aventário\b": "protetor dentário",
    r"\bespeteto aventario\b": "protetor dentário",
    r"\bportetor\b": "protetor",
    r"\btraíblia\b": "treino",
    r"\bhabitoia\b": "vitória",
    r"\bcomando foto\b": "com a derrota",
    r"\bdeprimo-me\b": "suprimo-me",
    r"\bantimédicos\b": "anti-inflamatórios",
    r"\bantes-inflamatórios\b": "anti-inflamatórios",
    r"\bmedicina dentária-discutir\b": "medicina dentária desportiva",
    r"\bmedicina está a discutir\b": "medicina dentária desportiva",
    r"\bbordo dos patins\b": "barulho dos patins",
    r"\bAntónio Padrão\b": "António Padral",
    r"\bpolva\b": "polideportivo",
    r"\bAntónio Padrão\b": "António Padral",
    r"\bAntonio Padrao\b": "António Padral",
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
}

# Proper nouns / domain vocabulary to preserve or prefer (case-insensitive match -> canonical form).
DEFAULT_VOCABULARY: dict[str, str] = {
    "sardinha": "Sardinha",
    "padral": "Padral",
    "antónio padral": "António Padral",
    "antonio padral": "António Padral",
    "alcobaça": "Alcobaça",
    "pavilhão": "Pavilhão",
    "polidesportivo": "polidesportivo",
}


def _apply_vocabulary(text: str, vocabulary: dict[str, str]) -> str:
    """Enforce canonical forms for known proper nouns/terms."""
    if not text or not vocabulary:
        return text
    # Apply longer phrases first to avoid partial overlaps
    for term, canonical in sorted(vocabulary.items(), key=lambda kv: len(kv[0]), reverse=True):
        pattern = r"\b" + re.escape(term) + r"\b"
        text = re.sub(pattern, canonical, text, flags=re.IGNORECASE)
    return text


def _dedupe_segments(segments: list[dict], similarity_threshold: float = 0.92) -> list[dict]:
    """Remove adjacent duplicate/near-duplicate segments (same text repeated)."""
    if not segments:
        return []
    deduped: list[dict] = []
    for seg in segments:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        if deduped:
            prev = (deduped[-1].get("text") or "").strip()
            if prev.lower() == text.lower() or _text_similarity(prev.lower(), text.lower()) >= similarity_threshold:
                # keep the longer/more informative text, extend end time
                if len(text) > len(prev):
                    kept = dict(seg)
                    kept["start"] = deduped[-1].get("start", seg.get("start"))
                    deduped[-1] = kept
                else:
                    deduped[-1]["end"] = max(float(deduped[-1].get("end", 0)), float(seg.get("end", 0)))
                continue
        deduped.append(dict(seg))
    # reindex
    for i, seg in enumerate(deduped, start=1):
        seg["index"] = i
    return deduped


def post_process_segments(
    segments: list[dict],
    language: str = "pt",
    corrections: Optional[dict[str, str]] = None,
    vocabulary: Optional[dict[str, str]] = None,
) -> list[dict]:
    """
    Apply post-processing corrections to transcript segments.

    - Default correction map for common ASR confusions in European Portuguese.
    - Custom corrections dict can override/add entries.
    - Vocabulary enforces canonical proper-noun forms.
    - Dedupes adjacent near-identical segments.
    - Fixes spacing, capitalization, and terminal punctuation.
    """
    merged_corrections = dict(DEFAULT_CORRECTIONS)
    if corrections:
        merged_corrections.update(corrections)

    merged_vocab = dict(DEFAULT_VOCABULARY)
    if vocabulary:
        merged_vocab.update(vocabulary)

    result: list[dict] = []
    for seg in segments:
        text = seg.get("text", "") or ""
        text = text.strip()
        # Collapse whitespace
        text = re.sub(r"\s+", " ", text)
        # Apply corrections (regex patterns)
        for pattern, repl in merged_corrections.items():
            text = re.sub(pattern, repl, text, flags=re.IGNORECASE)
        # Apply vocabulary/canonical proper nouns
        text = _apply_vocabulary(text, merged_vocab)
        # Fix punctuation artifacts
        text = re.sub(r"\s+([,.;:!?])", r"\1", text)
        text = re.sub(r"([,.;:!?]){2,}", r"\1", text)
        text = re.sub(r",\.", ".", text)
        # Capitalize sentence starts
        text = text[:1].upper() + text[1:] if text else text
        # Ensure terminal punctuation
        if text and text[-1] not in ".!?":
            text += "."
        new_seg = dict(seg)
        new_seg["text"] = text.strip()
        result.append(new_seg)

    return _dedupe_segments(result)


def llm_correct_segments(
    segments: list[dict],
    *,
    language: str = "pt",
    vocabulary: Optional[dict[str, str]] = None,
    model: Optional[str] = None,
    api_base: Optional[str] = None,
    api_key: Optional[str] = None,
    context: Optional[str] = None,
    batch_size: int = 20,
    timeout: int = 120,
) -> list[dict]:
    """
    Optional context-aware correction pass using an OpenAI-compatible chat API.

    Config (env vars, used when args not provided):
      LLM_API_BASE  (default: http://localhost:11434/v1 for local Ollama)
      LLM_API_KEY   (default: "ollama" for local)
      LLM_MODEL     (default: "llama3.2" / user-supplied)

    Returns corrected segments. On any failure, returns original segments unchanged.
    """
    import urllib.request
    import urllib.error

    api_base = (api_base or os.environ.get("LLM_API_BASE") or "http://localhost:11434/v1").rstrip("/")
    api_key = api_key or os.environ.get("LLM_API_KEY") or "ollama"
    model = model or os.environ.get("LLM_MODEL") or "llama3.2"
    if not model:
        return segments

    vocab = dict(DEFAULT_VOCABULARY)
    if vocabulary:
        vocab.update(vocabulary)
    vocab_list = ", ".join(f"{k} -> {v}" for k, v in vocab.items()) if vocab else "(none)"

    sys_prompt = (
        "You are a careful transcript editor for European Portuguese (pt-PT) audio transcripts. "
        "Fix obvious ASR errors, wrong homophones, misheard proper nouns, punctuation and casing. "
        "Preserve meaning, timing boundaries, and the speaker's words as much as possible. "
        "Do NOT summarize, translate, or add content. "
        "Use these canonical proper nouns/terms when they appear: " + vocab_list + ". "
        + (f"Context: {context}. " if context else "")
        + "Return ONLY a JSON array of objects with keys: index (int), text (string). Same length and same indexes as input."
    )

    corrected = list(segments)
    for start_i in range(0, len(segments), batch_size):
        batch = segments[start_i:start_i + batch_size]
        payload = {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {
                    "role": "user",
                    "content": "Correct these transcript segments:\n"
                    + json.dumps(
                        [{"index": s.get("index"), "text": s.get("text", "")} for s in batch],
                        ensure_ascii=False,
                    ),
                },
            ],
        }
        req = urllib.request.Request(
            api_base + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            content = body["choices"][0]["message"]["content"]
            # Extract JSON array from response (tolerate fenced blocks)
            m = re.search(r"\[.*\]", content, flags=re.DOTALL)
            if not m:
                continue
            items = json.loads(m.group(0))
            by_index = {int(it["index"]): it.get("text", "") for it in items if "index" in it and "text" in it}
            for j in range(start_i, min(start_i + batch_size, len(corrected))):
                idx = corrected[j].get("index")
                if idx in by_index and isinstance(by_index[idx], str) and by_index[idx].strip():
                    corrected[j] = dict(corrected[j])
                    corrected[j]["text"] = by_index[idx].strip()
        except Exception:
            # LLM correction is best-effort; keep original batch on failure
            continue
    return corrected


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
    corrections: Optional[dict[str, str]] = None,
    vocabulary: Optional[dict[str, str]] = None,
    llm_correct: bool = False,
    llm_model: Optional[str] = None,
    llm_context: Optional[str] = None,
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
                    "message": f"Loading model '{model_size}' ({mi + 1}/{total_models})...",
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
                    "message": f"Transcribing with '{model_size}' ({mi + 1}/{total_models})...",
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
                        "message": f"Transcribing with '{model_size}'... {len(pass_segments)} segments",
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
                    "message": f"Model '{model_size}' done: {len(pass_segments)} segments",
                    "percent": int(((mi + 1) / total_models) * 90),
                }
            )

    # Merge all passes by consensus
    if progress_callback:
        progress_callback(
            {
                "stage": "merging",
                "message": "Merging results across models...",
                "percent": 90,
            }
        )

    merged = merge_multi_pass_segments(all_passes, duration=duration)

    # Post-process corrections
    if progress_callback:
        progress_callback(
            {
                "stage": "post_processing",
                "message": "Applying corrections...",
                "percent": 95,
            }
        )

    merged = post_process_segments(merged, language=language, corrections=corrections, vocabulary=vocabulary)

    if llm_correct:
        if progress_callback:
            progress_callback(
                {
                    "stage": "llm_correcting",
                    "message": "Applying LLM correction...",
                    "percent": 97,
                }
            )
        merged = llm_correct_segments(
            merged,
            language=language,
            vocabulary=vocabulary,
            model=llm_model,
            context=llm_context,
        )
        # Re-apply deterministic cleanup after LLM pass
        merged = post_process_segments(merged, language=language, corrections=corrections, vocabulary=vocabulary)

    if progress_callback:
        progress_callback(
            {"stage": "done", "message": "Multi-pass transcription complete.", "percent": 100}
        )

    detected_language = language
    language_probability = None

    return {
        "language": detected_language,
        "language_probability": language_probability,
        "duration": duration,
        "model_sizes": model_sizes,
        "segments": merged,
        "passes": [
            {"model": m, "segments_count": len(s)} for m, s in all_passes
        ],
        "llm_corrected": bool(llm_correct),
    }
