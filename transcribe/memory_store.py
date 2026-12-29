import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).resolve().parent.parent
MEMORY_PATH = BASE_DIR / "memory" / "transcript_memory.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_memory(path: Path = MEMORY_PATH) -> dict:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {
        "version": 1,
        "created_at": _now(),
        "updated_at": _now(),
        "vocabulary": {},          # heard/form -> canonical
        "corrections": {},         # regex pattern -> replacement
        "learned_corrections": [], # {wrong, right, count, last_seen, context}
        "runs": [],                # summary of runs
    }


def save_memory(mem: dict, path: Path = MEMORY_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mem["updated_at"] = _now()
    path.write_text(json.dumps(mem, ensure_ascii=False, indent=2), encoding="utf-8")


def memory_vocabulary(mem: dict) -> dict[str, str]:
    return dict(mem.get("vocabulary") or {})


def memory_corrections(mem: dict) -> dict[str, str]:
    return dict(mem.get("corrections") or {})


def learn_vocabulary(mem: dict, vocabulary: dict[str, str]) -> None:
    vocab = mem.setdefault("vocabulary", {})
    for k, v in (vocabulary or {}).items():
        k = (k or "").strip().lower()
        v = (v or "").strip()
        if k and v:
            vocab[k] = v


def learn_corrections_from_diff(mem: dict, before: list[dict], after: list[dict], context: str = "") -> list[dict]:
    """Compare segment texts before/after and persist learned word/phrase corrections."""
    learned = mem.setdefault("learned_corrections", [])
    index = {(item.get("wrong", "").lower(), item.get("right", "")): item for item in learned if isinstance(item, dict)}
    new_items: list[dict] = []

    for b, a in zip(before, after):
        bt = (b.get("text") or "").strip()
        at = (a.get("text") or "").strip()
        if not bt or not at or bt == at:
            continue
        # Find small token-span differences
        b_words = bt.split()
        a_words = at.split()
        # simple case: same length, few differing tokens
        if len(b_words) == len(a_words):
            i = 0
            while i < len(b_words):
                if b_words[i] != a_words[i]:
                    j = i
                    while j < len(b_words) and b_words[j] != a_words[j]:
                        j += 1
                    wrong = " ".join(b_words[i:j]).strip(" .,;:!?\"'()")
                    right = " ".join(a_words[i:j]).strip(" .,;:!?\"'()")
                    if wrong and right and wrong.lower() != right.lower() and len(wrong) <= 60 and len(right) <= 60:
                        key = (wrong.lower(), right)
                        if key in index:
                            index[key]["count"] = int(index[key].get("count", 1)) + 1
                            index[key]["last_seen"] = _now()
                        else:
                            item = {"wrong": wrong, "right": right, "count": 1, "last_seen": _now(), "context": context}
                            learned.append(item)
                            index[key] = item
                            new_items.append(item)
                    i = j
                else:
                    i += 1
        else:
            # store whole-segment correction only if very similar length (small edit)
            if abs(len(bt) - len(at)) < 40:
                wrong, right = bt, at
                key = (wrong.lower(), right)
                if key not in index:
                    item = {"wrong": wrong, "right": right, "count": 1, "last_seen": _now(), "context": context, "type": "segment"}
                    learned.append(item)
                    index[key] = item
                    new_items.append(item)
    return new_items


def record_run(mem: dict, summary: dict) -> None:
    runs = mem.setdefault("runs", [])
    runs.append({"at": _now(), **summary})
    # keep last 50
    if len(runs) > 50:
        del runs[:-50]


def apply_learned_corrections(text: str, mem: dict, min_count: int = 1) -> str:
    """Apply high-confidence learned corrections to text."""
    if not text:
        return text
    learned = mem.get("learned_corrections") or []
    # apply longer wrong strings first
    items = [it for it in learned if isinstance(it, dict) and int(it.get("count", 1)) >= min_count and it.get("type") != "segment"]
    for it in sorted(items, key=lambda x: len(x.get("wrong", "")), reverse=True):
        wrong = (it.get("wrong") or "").strip()
        right = (it.get("right") or "").strip()
        if not wrong or not right:
            continue
        pattern = r"\b" + re.escape(wrong) + r"\b"
        text = re.sub(pattern, right, text, flags=re.IGNORECASE)
    return text

def audit_segments(segments: list[dict], vocabulary: Optional[dict[str, str]] = None) -> dict:
    """Audit transcript segments for inconsistencies. Returns report + suggested fixes."""
    issues: list[dict] = []
    vocab = { (k or '').lower(): v for k, v in (vocabulary or {}).items() }
    seen_texts: dict[str, int] = {}

    for i, seg in enumerate(segments):
        text = (seg.get("text") or "").strip()
        start = float(seg.get("start") or 0)
        end = float(seg.get("end") or 0)
        idx = seg.get("index", i + 1)

        if not text:
            issues.append({"index": idx, "type": "empty", "severity": "high", "message": "Empty segment"})
            continue
        if end < start:
            issues.append({"index": idx, "type": "timestamp_order", "severity": "high", "message": f"End ({end}) < start ({start})"})
        if end - start > 30:
            issues.append({"index": idx, "type": "long_duration", "severity": "low", "message": f"Segment spans {end-start:.1f}s"})
        if len(text) < 4:
            issues.append({"index": idx, "type": "too_short", "severity": "medium", "message": f"Very short text: {text!r}"})
        if text[-1] not in ".!?":
            issues.append({"index": idx, "type": "punctuation", "severity": "low", "message": "Missing terminal punctuation"})
        # repeated word (3+ times)
        m = re.search(r"\b(\w+)(?:\s+\1\b){2,}", text.lower())
        if m:
            issues.append({"index": idx, "type": "repeated_word", "severity": "medium", "message": f"Repeated word: {m.group(1)!r}"})
        # duplicate text
        norm = re.sub(r"\s+", " ", text.lower().strip())
        if norm in seen_texts:
            issues.append({"index": idx, "type": "duplicate", "severity": "high", "message": f"Duplicate of segment {seen_texts[norm]}", "other_index": seen_texts[norm]})
        else:
            seen_texts[norm] = idx
        # vocabulary not in canonical form
        for heard, canon in vocab.items():
            if not heard or not canon:
                continue
            if re.search(r"\b" + re.escape(canon) + r"\b", text):
                continue
            if re.search(r"\b" + re.escape(heard) + r"\b", text, flags=re.IGNORECASE):
                issues.append({"index": idx, "type": "vocabulary", "severity": "medium", "message": f"{heard!r} should be {canon!r}"})
        # overlap with next
        if i + 1 < len(segments):
            next_start = float(segments[i+1].get("start") or 0)
            if next_start < start - 0.05:
                issues.append({"index": idx, "type": "overlap", "severity": "medium", "message": f"Next segment starts before this one ({next_start} < {start})"})

    # consistency: same name appearing in different casings
    name_forms: dict[str, dict[str, int]] = {}
    for seg in segments:
        for token in re.findall(r"\b[A-ZÀ-ÿ][a-zà-ÿ]+(?:\s+[A-ZÀ-ÿ][a-zà-ÿ]+)?\b", seg.get("text") or ""):
            key = token.lower()
            name_forms.setdefault(key, {})
            name_forms[key][token] = name_forms[key].get(token, 0) + 1
    for key, forms in name_forms.items():
        if len(forms) > 1:
            canonical = max(forms.items(), key=lambda kv: (kv[1], len(kv[0])))[0]
            issues.append({"index": None, "type": "name_inconsistency", "severity": "low", "message": f"Inconsistent name forms {forms} -> prefer {canonical!r}", "canonical": canonical})

    summary = {
        "total_segments": len(segments),
        "issue_count": len(issues),
        "by_type": {},
        "by_severity": {},
    }
    for it in issues:
        summary["by_type"][it["type"]] = summary["by_type"].get(it["type"], 0) + 1
        summary["by_severity"][it["severity"]] = summary["by_severity"].get(it["severity"], 0) + 1
    return {"summary": summary, "issues": issues}
import math
from collections import Counter


def _tokenize_words(text: str) -> list[str]:
    return re.findall(r"[A-Za-zÀ-ÿ0-9'\-]+", text.lower())


def build_corpus_stats(mem: dict, segments: list[dict]) -> None:
    """Learn word frequencies from trusted/corrected segments (embedded ML state)."""
    wf = Counter(mem.get("word_freq") or {})
    bf = Counter()
    bigrams_raw = mem.get("bigrams") or {}
    # rebuild bigram counters lightly
    for i, seg in enumerate(segments):
        words = _tokenize_words(seg.get("text") or "")
        for w in words:
            if len(w) > 1:
                wf[w] += 1
        for a, b in zip(words, words[1:]):
            key = f"{a} {b}"
            bigrams_raw[key] = int(bigrams_raw.get(key, 0)) + 1
    mem["word_freq"] = dict(wf.most_common(50000))
    # keep top bigrams
    mem["bigrams"] = dict(sorted(bigrams_raw.items(), key=lambda kv: kv[1], reverse=True)[:50000])


def _edits1(word: str) -> set[str]:
    letters = "abcdefghijklmnopqrstuvwxyzàáâãçéêíóôõúü"
    splits = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    deletes = [L + R[1:] for L, R in splits if R]
    transposes = [L + R[1] + R[0] + R[2:] for L, R in splits if len(R) > 1]
    replaces = [L + c + R[1:] for L, R in splits if R for c in letters]
    inserts = [L + c + R for L, R in splits for c in letters]
    return set(deletes + transposes + replaces + inserts)


def _edits2(word: str) -> set[str]:
    return {e2 for e1 in _edits1(word) for e2 in _edits1(e1)}


def _corpus_score(text: str, mem: dict) -> float:
    """Higher = more familiar to learned corpus. Used to detect garbled segments."""
    words = _tokenize_words(text)
    if not words:
        return 0.0
    wf = mem.get("word_freq") or {}
    known = 0
    for w in words:
        if len(w) <= 2 or wf.get(w, 0) > 0 or w in (mem.get("vocabulary") or {}):
            known += 1
    return known / max(1, len(words))


def repair_segments(segments: list[dict], mem: dict) -> list[dict]:
    """Automatic repair pass: merge fragments, drop garble, fix repetitions using local memory."""
    if not segments:
        return []
    out: list[dict] = []
    for seg in segments:
        s = dict(seg)
        t = (s.get("text") or "").strip()
        if not t:
            continue
        # collapse immediate word/phrase repetitions
        t = re.sub(r'\b(.{6,}?)(?:\s*[,.]?\s+\1\b)+', r'\1', t, flags=re.IGNORECASE)
        t = re.sub(r'\b(\w+(?:\s+\w+){1,4})\s*,?\s+\1\b', r'\1', t, flags=re.IGNORECASE)
        # remove dangling trailing fragments
        t = re.sub(r'\b(mas a|para também molhar a|então lá está)\.$', '.', t, flags=re.IGNORECASE).strip()
        t = re.sub(r'\s{2,}', ' ', t).strip()
        if not t or t == '.':
            continue
        s['text'] = t
        # merge very short fragment into previous if it looks like continuation
        words = _tokenize_words(t)
        if out and (len(words) <= 3 or (len(t) < 22 and _corpus_score(t, mem) < 0.6)):
            prev = out[-1]
            prev_t = (prev.get('text') or '').rstrip()
            if not re.search(r'[?]$', t):
                prev['text'] = (prev_t.rstrip('.!?') + ', ' + t[0].lower() + t[1:]).strip()
                prev['end'] = max(float(prev.get('end', 0)), float(s.get('end', 0)))
                out[-1] = prev
                continue
        # drop very low-confidence garbled short segments
        if len(words) >= 4 and _corpus_score(t, mem) < 0.45 and len(words) <= 6:
            continue
        out.append(s)

    # second pass: merge adjacent near-duplicates/continuations
    merged: list[dict] = []
    for s in out:
        if not merged:
            merged.append(s)
            continue
        prev = merged[-1]
        pt = (prev.get('text') or '').strip()
        ct = (s.get('text') or '').strip()
        if ct.lower().rstrip('.!?') in pt.lower():
            continue
        if pt.lower().rstrip('.!?') in ct.lower() and len(ct) > len(pt):
            prev.update({'text': ct, 'end': max(float(prev.get('end', 0)), float(s.get('end', 0)))})
            merged[-1] = prev
            continue
        pw, cw = set(_tokenize_words(pt)), set(_tokenize_words(ct))
        if pw and cw and len(pw & cw) / len(pw | cw) > 0.80:
            if len(ct) > len(pt):
                prev.update({'text': ct, 'end': max(float(prev.get('end', 0)), float(s.get('end', 0)))})
                merged[-1] = prev
            continue
        merged.append(s)

    # reindex
    for i, s in enumerate(merged, start=1):
        s['index'] = i
        t = s.get('text', '').strip()
        if t and t[-1] not in '.!?':
            t += '.'
        t = t[:1].upper() + t[1:] if t else t
        s['text'] = t
    return merged


def embedded_correct_text(text: str, mem: dict, min_freq: int = 2) -> str:
    """
    Embedded CPU corrector (no external endpoint).
    Uses learned word frequencies + vocabulary + learned corrections.
    Only changes tokens that are rare/unknown and have a close known candidate.
    """
    if not text:
        return text
    wf = mem.get("word_freq") or {}
    if not wf:
        # no learned corpus yet; only apply learned corrections/vocab
        text = apply_learned_corrections(text, mem)
        return text

    vocab = { (k or "").lower(): v for k, v in (mem.get("vocabulary") or {}).items() }
    known = set(wf.keys()) | set(vocab.keys()) | set(v.lower() for v in vocab.values())

    def candidates(word: str) -> list[str]:
        w = word.lower()
        if w in known or wf.get(w, 0) >= min_freq:
            return [w]
        e1 = [e for e in _edits1(w) if e in known]
        if e1:
            return e1
        e2 = [e for e in _edits2(w) if wf.get(e, 0) >= min_freq]
        return e2 or [w]

    def best(word: str) -> str:
        cands = candidates(word)
        if not cands:
            return word
        # prefer vocab canonical, then highest frequency, then shortest edit
        ranked = sorted(cands, key=lambda c: (-(1 if c in vocab else 0), -wf.get(c, 0), abs(len(c)-len(word))))
        return ranked[0]

    tokens = re.split(r"(\W+)", text)
    out = []
    for tok in tokens:
        if not tok or not re.match(r"^[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'\-]+$", tok):
            out.append(tok)
            continue
        w = tok.lower()
        # skip short tokens and tokens that look like proper nouns already known
        if len(w) <= 3 or w in known or wf.get(w, 0) >= min_freq:
            # but still enforce vocabulary canonical form
            if w in vocab:
                canon = vocab[w]
                out.append(canon if tok[0].isupper() else canon.lower())
            else:
                out.append(tok)
            continue
        b = best(w)
        if b != w and (wf.get(b, 0) >= max(3, wf.get(w, 0) + 2)):
            # preserve basic casing
            repl = b
            if tok[0].isupper():
                repl = b[:1].upper() + b[1:]
            out.append(repl)
        else:
            out.append(tok)
    result = "".join(out)
    # apply explicit learned corrections last
    result = apply_learned_corrections(result, mem)
    # enforce vocabulary
    for k, canon in sorted(vocab.items(), key=lambda kv: len(kv[0]), reverse=True):
        result = re.sub(r"\b" + re.escape(k) + r"\b", canon, result, flags=re.IGNORECASE)
    return result
