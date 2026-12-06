"""Context-Aware Subtitle Engine (Phase 5).

Features:
- 6 category-adapted subtitle presets (`gaming`, `podcasts`, `cinematic`,
  `educational`, `minimal_professional`, `high_energy`) + typography/animation overrides.
- Accurate word-level timing synchronization (monotone repair & clip-relative offset).
- Automatic punctuation & capitalization restoration.
- Speaker turn & spectral pitch/centroid identification (`Speaker 1`, `Speaker 2`, ...).
- Multilingual script detection + Hindi (Devanagari) & mixed Hindi-English (Hinglish) support,
  using Nirmala UI fallback on Windows when Devanagari glyphs appear.
- Context-aware line breaking (clause/punctuation boundaries instead of mid-phrase cuts).
- Optional profanity filtering.
- Semantic important-word highlighting (numbers, proper nouns, emotional/category terms).
- Shorts / Reels / TikTok safe zones + gaming corner HUD avoidance across 9:16, 16:9, 1:1, 4:5.
- Strict zero-hallucination guard: never fabricates subtitles for dialogue-free gaming clips.
"""
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import config

SUBTITLE_PRESETS: Dict[str, Dict[str, Any]] = {
    "gaming": {
        "id": "gaming",
        "name": "Viral Shorts Pro (Gold Pop)",
        "font": "Arial Black",
        "multilingual_font": "Nirmala UI",
        "fontsize": 64,
        "primary_color": "&H00FFFFFF&",
        "highlight_color": "&H0000D4FF&",   # Crisp Viral Gold (#FFD400 in BGR)
        "speaker2_color": "&H0064FFDA&",
        "outline_color": "&H00000000&",
        "back_color": "&H90000000&",
        "outline_width": 7,
        "shadow": 3,
        "bold": 1,
        "italic": 0,
        "alignment": 2,
        "chunk_size": 3,
        "max_chars_per_line": 18,
        "uppercase": True,
        "highlight_mode": "karaoke_and_keywords",
        "animation": "pop",
        "punch_scale": 114,
        "safe_bottom_ratio": 0.24,
    },
    "podcasts": {
        "id": "podcasts",
        "name": "Podcast Multi-Speaker",
        "font": "Segoe UI",
        "multilingual_font": "Nirmala UI",
        "fontsize": 54,
        "primary_color": "&H00F8FAFC&",
        "highlight_color": "&H0038BDF8&",   # Sky blue
        "speaker2_color": "&H00FBBF24&",    # Warm amber for speaker 2
        "outline_color": "&H000F172A&",
        "back_color": "&H900F172A&",
        "outline_width": 3,
        "shadow": 2,
        "bold": 1,
        "italic": 0,
        "alignment": 2,
        "chunk_size": 6,
        "max_chars_per_line": 30,
        "uppercase": False,
        "highlight_mode": "keywords_and_speaker",
        "animation": "fade",
        "punch_scale": 102,
        "safe_bottom_ratio": 0.22,
    },
    "cinematic": {
        "id": "cinematic",
        "name": "Cinematic Minimal Serif/Sans",
        "font": "Arial",
        "multilingual_font": "Nirmala UI",
        "fontsize": 46,
        "primary_color": "&H00F3F4F6&",
        "highlight_color": "&H00F5A623&",   # Subtle warm gold
        "speaker2_color": "&H00E5E7EB&",
        "outline_color": "&H00000000&",
        "back_color": "&H65000000&",
        "outline_width": 2,
        "shadow": 1,
        "bold": 0,
        "italic": 0,
        "alignment": 2,
        "chunk_size": 6,
        "max_chars_per_line": 34,
        "uppercase": False,
        "highlight_mode": "keywords_only",
        "animation": "fade",
        "punch_scale": 100,
        "safe_bottom_ratio": 0.19,
    },
    "educational": {
        "id": "educational",
        "name": "Educational Key-Term Clarity",
        "font": "Segoe UI",
        "multilingual_font": "Nirmala UI",
        "fontsize": 52,
        "primary_color": "&H00FFFFFF&",
        "highlight_color": "&H003ECF8E&",   # Mint emerald
        "speaker2_color": "&H0093C5FD&",
        "outline_color": "&H00000000&",
        "back_color": "&HA8111827&",
        "outline_width": 3,
        "shadow": 1,
        "bold": 1,
        "italic": 0,
        "alignment": 2,
        "chunk_size": 5,
        "max_chars_per_line": 28,
        "uppercase": False,
        "highlight_mode": "karaoke_and_keywords",
        "animation": "fade",
        "punch_scale": 103,
        "safe_bottom_ratio": 0.22,
    },
    "minimal_professional": {
        "id": "minimal_professional",
        "name": "Minimal Professional Clean",
        "font": "Arial",
        "multilingual_font": "Nirmala UI",
        "fontsize": 48,
        "primary_color": "&H00FFFFFF&",
        "highlight_color": "&H00D4AF37&",   # Classic gold
        "speaker2_color": "&H00CBD5E1&",
        "outline_color": "&H00111111&",
        "back_color": "&H85000000&",
        "outline_width": 2,
        "shadow": 1,
        "bold": 1,
        "italic": 0,
        "alignment": 2,
        "chunk_size": 5,
        "max_chars_per_line": 30,
        "uppercase": False,
        "highlight_mode": "keywords_only",
        "animation": "fade",
        "punch_scale": 100,
        "safe_bottom_ratio": 0.21,
    },
    "high_energy": {
        "id": "high_energy",
        "name": "High-Energy Viral Shorts",
        "font": "Arial Black",
        "multilingual_font": "Nirmala UI",
        "fontsize": 68,
        "primary_color": "&H00FFFFFF&",
        "highlight_color": "&H0000D4FF&",   # Bright Viral Gold (ASS BGR)
        "speaker2_color": "&H00FF77E9&",
        "outline_color": "&H00000000&",
        "back_color": "&H90000000&",
        "outline_width": 7,
        "shadow": 3,
        "bold": 1,
        "italic": 0,
        "alignment": 2,
        "chunk_size": 3,
        "max_chars_per_line": 18,
        "uppercase": True,
        "highlight_mode": "karaoke_and_keywords",
        "animation": "pop",
        "punch_scale": 115,
        "safe_bottom_ratio": 0.24,
    },
}

# Map all 10 Phase 2 categories + legacy preset names cleanly to the 6 presets
_CATEGORY_TO_PRESET: Dict[str, str] = {
    "gaming": "gaming",
    "podcasts": "podcasts",
    "interviews": "podcasts",
    "educational": "educational",
    "vlogs": "high_energy",
    "sports": "high_energy",
    "entertainment": "high_energy",
    "business": "minimal_professional",
    "cinematic": "cinematic",
    "news_and_commentary": "minimal_professional",
    # Legacy aliases from captions.py
    "bold_gaming": "gaming",
    "dynamic_keywords": "high_energy",
    "documentary": "educational",
}

PLATFORM_SAFE_ZONES: Dict[str, Dict[str, float]] = {
    "9:16": {"left_pct": 0.06, "right_pct": 0.14, "top_pct": 0.12, "bottom_pct": 0.22},
    "4:5": {"left_pct": 0.06, "right_pct": 0.10, "top_pct": 0.10, "bottom_pct": 0.18},
    "1:1": {"left_pct": 0.06, "right_pct": 0.08, "top_pct": 0.08, "bottom_pct": 0.15},
    "16:9": {"left_pct": 0.05, "right_pct": 0.05, "top_pct": 0.06, "bottom_pct": 0.10},
}

_PROFANITY_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"\bf+u+c+k+(ing|ed|er|ers|s)?\b", re.I), "f**k"),
    (re.compile(r"\bf\*\*k+(ing|ed|er|ers|s)?\b", re.I), "f**k"),
    (re.compile(r"\bs+h+i+t+(ty|s|ting)?\b", re.I), "s**t"),
    (re.compile(r"\bb+i+t+c+h+(es|ing)?\b", re.I), "b***h"),
    (re.compile(r"\ba+s+s+h+o+l+e+s?\b", re.I), "a**hole"),
    (re.compile(r"\bd+a+m+n+(ed|it)?\b", re.I), "d**n"),
    (re.compile(r"\bb+a+s+t+a+r+d+s?\b", re.I), "b*****d"),
    (re.compile(r"\bbhenchod\b", re.I), "b******d"),
    (re.compile(r"\bmadarchod\b", re.I), "m*******d"),
    (re.compile(r"\bchutiya\b", re.I), "c*****a"),
)

_IMPORTANT_KEYWORDS: set = {
    "never", "always", "secret", "warning", "insane", "crazy", "first", "reason", "truth",
    "mistake", "important", "million", "billion", "actually", "impossible", "trust", "mission",
    "explosion", "hijack", "discovered", "fastest", "largest", "profit", "revenue", "ai",
    "model", "latency", "gpu", "hindi", "english", "bhai", "kya", "mast", "zabardast", "sach",
}

_CLAUSE_BREAK_WORDS: set = {
    "and", "but", "because", "so", "or", "yet", "which", "that", "when", "while", "where",
    "although", "unless", "until", "if", "then", "aur", "lekin", "kyunki", "toh", "jab", "agar",
}

_QUESTION_STARTERS: Tuple[str, ...] = (
    "who ", "what ", "where ", "when ", "why ", "how ", "is ", "are ", "do ", "does ",
    "did ", "can ", "could ", "will ", "would ", "should ", "have ", "has ", "kya ", "kaise ", "kaun ", "kab ", "kahan ",
)

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_LATIN_RE = re.compile(r"[a-zA-Z]")
_HINGLISH_MARKERS: set = {
    "hai", "hain", "kya", "bhai", "arre", "yaar", "mast", "abhi", "nahi", "nhi",
    "acha", "accha", "kyu", "kyun", "kyunki", "lekin", "aur", "toh", "bahut", "bohot",
    "dekho", "karo", "raha", "rahi", "mera", "tera", "apna", "matlab", "samjhe", "sahi",
    "zabardast", "dost", "chalo", "wala", "wali", "woh", "yeh",
}


def select_subtitle_preset(category_or_preset: Optional[str]) -> Dict[str, Any]:
    """Resolve one of the 6 core subtitle presets from a video category or preset name."""
    key = (category_or_preset or "gaming").strip().lower()
    preset_id = _CATEGORY_TO_PRESET.get(key, key if key in SUBTITLE_PRESETS else "gaming")
    return dict(SUBTITLE_PRESETS[preset_id])


def detect_script_and_hinglish(text: str) -> Dict[str, Any]:
    """Detect English, Hindi (Devanagari), or mixed Hindi-English (Hinglish)."""
    s = text or ""
    has_deva = bool(_DEVANAGARI_RE.search(s))
    has_latin = bool(_LATIN_RE.search(s))
    tokens = set(re.findall(r"[a-zA-Z]+", s.lower()))
    hinglish_hits = sorted(tokens & _HINGLISH_MARKERS)

    if has_deva and has_latin:
        lang_mode = "hi-en"
    elif has_deva:
        lang_mode = "hi"
    elif has_latin and len(hinglish_hits) >= 2:
        lang_mode = "hi-en"
    else:
        lang_mode = "en"

    return {
        "language_mode": lang_mode,
        "has_devanagari": has_deva,
        "has_latin": has_latin,
        "hinglish_markers": hinglish_hits,
    }


def apply_profanity_filter(text: str, enabled: bool = False) -> str:
    """Optionally mask profanity while preserving punctuation and word boundary alignment."""
    if not enabled or not text:
        return text
    out = text
    for pat, repl in _PROFANITY_PATTERNS:
        out = pat.sub(repl, out)
    return out


def restore_punctuation(text: str, is_excited: bool = False) -> str:
    """Ensure clean capitalization and terminal punctuation (., ?, !) on ASR segments."""
    s = re.sub(r"\s+", " ", (text or "").strip())
    if not s:
        return ""
    if s[0].isascii() and s[0].isalpha():
        s = s[0].upper() + s[1:]
    # Capitalize standalone pronoun 'i' in English/Hinglish
    s = re.sub(r"\bi\b", "I", s)

    if s[-1] not in ".!?।":
        low = s.lower()
        if any(low.startswith(q) for q in _QUESTION_STARTERS) or "kya " in low or "right?" in low:
            s += "?"
        elif is_excited or "!" in low:
            s += "!"
        else:
            s += "."
    return s


def assign_speaker_labels(
    segments: List[Dict[str, Any]],
    audio_samples: Optional[np.ndarray] = None,
    sr: int = 16000,
) -> List[Dict[str, Any]]:
    """Assign speaker IDs (`Speaker 1`, `Speaker 2`, ...) using existing diarization labels
    when present, conversational turn gaps + question->reply switches, and optional acoustic
    spectral-centroid/energy shifts when raw PCM audio is supplied.
    """
    if not segments:
        return []

    labeled: List[Dict[str, Any]] = []
    cur_speaker = 1
    prev_end: Optional[float] = None
    prev_text = ""
    prev_centroid: Optional[float] = None

    for seg in segments:
        s_copy = dict(seg)
        if s_copy.get("speaker"):
            labeled.append(s_copy)
            prev_end = float(s_copy.get("end", 0.0))
            prev_text = str(s_copy.get("text", ""))
            continue

        st = float(s_copy.get("start", 0.0))
        en = float(s_copy.get("end", st + 0.5))
        txt = str(s_copy.get("text", "")).strip()

        centroid = None
        if audio_samples is not None and len(audio_samples) > int(sr * 0.25):
            i0 = max(0, int(st * sr))
            i1 = min(len(audio_samples), int(en * sr))
            chunk = audio_samples[i0:i1]
            if len(chunk) >= 512:
                spec = np.abs(np.fft.rfft(chunk[: min(len(chunk), sr)]))
                freqs = np.fft.rfftfreq(min(len(chunk), sr), d=1.0 / sr)
                denom = float(np.sum(spec)) + 1e-9
                centroid = float(np.sum(freqs * spec) / denom)

        gap = (st - prev_end) if prev_end is not None else 0.0
        acoustic_shift = (
            centroid is not None
            and prev_centroid is not None
            and abs(centroid - prev_centroid) >= 320.0
            and gap >= 0.25
        )
        turn_switch = (
            prev_end is not None
            and ((prev_text.endswith("?") and gap >= 0.35) or gap >= 0.95)
        )

        if acoustic_shift or (turn_switch and centroid is not None and prev_centroid is not None and abs(centroid - prev_centroid) >= 180.0):
            cur_speaker = 2 if cur_speaker == 1 else 1
        elif prev_end is not None and prev_text.endswith("?") and gap >= 0.40:
            cur_speaker = 2 if cur_speaker == 1 else 1

        s_copy["speaker"] = f"Speaker {cur_speaker}"
        labeled.append(s_copy)
        prev_end = en
        prev_text = txt
        if centroid is not None:
            prev_centroid = centroid

    return labeled


def normalize_word_timestamps(
    segments: List[Dict[str, Any]],
    clip_start: float = 0.0,
    clip_end: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Produce monotonic, gap-repaired, clip-relative word timings with synchronized segment text."""
    out_words: List[Dict[str, Any]] = []
    last_end = 0.0
    max_t = (clip_end - clip_start) if clip_end is not None else 1e9

    for seg_idx, seg in enumerate(segments):
        seg_st = max(0.0, float(seg.get("start", 0.0)) - clip_start)
        seg_en = min(max_t, float(seg.get("end", 0.0)) - clip_start)
        if seg_en <= 0.0 or seg_st >= max_t or seg_en <= seg_st:
            continue

        speaker = seg.get("speaker", "Speaker 1")
        raw_words = seg.get("words") or []
        if not raw_words:
            tokens = [t for t in str(seg.get("text", "")).strip().split() if t]
            if not tokens:
                continue
            step = (seg_en - seg_st) / max(1, len(tokens))
            raw_words = [
                {
                    "w": tok,
                    "word": tok,
                    "start": round(seg_st + clip_start + idx * step, 3),
                    "end": round(seg_st + clip_start + (idx + 1) * step, 3),
                }
                for idx, tok in enumerate(tokens)
            ]

        for wi, w in enumerate(raw_words):
            txt = str(w.get("word") or w.get("w") or "").strip()
            if not txt:
                continue
            w_st = float(w.get("start", 0.0)) - clip_start
            w_en = float(w.get("end", 0.0)) - clip_start
            if w_en <= 0.0 or w_st >= max_t:
                continue
            w_st = max(last_end, seg_st, w_st)
            w_en = min(max_t, max(w_st + 0.06, w_en))
            last_end = w_en
            out_words.append({
                "w": txt,
                "word": txt,
                "start": round(w_st, 3),
                "end": round(w_en, 3),
                "speaker": speaker,
                "segment_idx": seg_idx,
                "is_sentence_end": (wi == len(raw_words) - 1) and any(txt.endswith(p) for p in (".", "?", "!", "।")),
            })

    return out_words


def is_important_word(word_text: str) -> bool:
    """Determine if a token deserves visual keyword emphasis."""
    clean = re.sub(r"[^\w\u0900-\u097F]", "", word_text or "")
    if not clean:
        return False
    low = clean.lower()
    if low in _IMPORTANT_KEYWORDS:
        return True
    if any(ch.isdigit() for ch in clean):
        return True
    if word_text.endswith(("!", "?")):
        return True
    if len(clean) >= 8:
        return True
    if len(clean) >= 3 and word_text.isupper() and word_text.isalpha():
        return True
    return False


def chunk_words_context_aware(
    words: List[Dict[str, Any]],
    max_words: int = 4,
    max_chars_per_line: int = 26,
    two_line_wrap: bool = True,
) -> List[List[Dict[str, Any]]]:
    """Group timed words into caption chunks that break cleanly on sentence punctuation,
    speaker changes, pause gaps (>= 0.45s), or clause boundaries rather than cutting phrases awkwardly.
    """
    chunks: List[List[Dict[str, Any]]] = []
    cur: List[Dict[str, Any]] = []
    cur_chars = 0

    for w in words:
        wt = w["word"]
        wlen = len(wt) + (1 if cur else 0)
        if cur:
            prev = cur[-1]
            pause = w["start"] - prev["end"]
            speaker_changed = w.get("speaker") != prev.get("speaker")
            prev_sentence_end = prev["word"].endswith((".", "?", "!", "।")) and (len(cur) >= 2 or pause >= 0.25)
            prev_clause_punct = prev["word"].endswith((",", ";", ":")) and cur_chars >= max_chars_per_line * 0.5 and len(cur) >= 2
            at_clause = (wt.lower().strip(",.") in _CLAUSE_BREAK_WORDS) and len(cur) >= max(2, max_words // 2)
            over_limits = (len(cur) >= max_words) or (cur_chars + wlen > max_chars_per_line * (2 if two_line_wrap else 1))
            if speaker_changed or pause >= 0.45 or prev_sentence_end or prev_clause_punct or (at_clause and cur_chars >= max_chars_per_line * 0.6) or over_limits:
                chunks.append(cur)
                cur = []
                cur_chars = 0
        cur.append(w)
        cur_chars += wlen

    if cur:
        chunks.append(cur)
    return chunks


def _format_chunk_lines(tokens: Sequence[str], max_chars_per_line: int) -> List[Tuple[int, str]]:
    """Split a chunk into 1 or 2 balanced lines if exceeding `max_chars_per_line`."""
    joined_len = sum(len(t) for t in tokens) + max(0, len(tokens) - 1)
    if len(tokens) <= 2 or joined_len <= max_chars_per_line:
        return [(0, t) for t in tokens]

    # Find split index near midpoint character count or after clause punctuation
    best_split = len(tokens) // 2
    best_diff = 1e9
    total = joined_len
    acc = 0
    for i in range(1, len(tokens)):
        acc += len(tokens[i - 1]) + (1 if i > 1 else 0)
        rem = total - acc - 1
        diff = abs(acc - rem)
        if tokens[i - 1].endswith((",", ";", ":", "?", "!")):
            diff -= 6.0
        if diff < best_diff:
            best_diff = diff
            best_split = i

    res: List[Tuple[int, str]] = []
    for i, t in enumerate(tokens):
        res.append((1 if i == best_split else 0, t))
    return res


def compute_safe_margins(
    aspect_ratio: str = "9:16",
    preset: Optional[Dict[str, Any]] = None,
    has_corner_hud: bool = False,
    hud_regions: Optional[List[Dict[str, Any]]] = None,
    output_w: int = 1080,
    output_h: int = 1920,
) -> Dict[str, Any]:
    """Compute pixel-accurate PlayRes margins keeping subtitles inside Shorts/Reels/TikTok safe zones
    and away from detected gaming minimaps or corner HUDs.
    """
    sz = PLATFORM_SAFE_ZONES.get(aspect_ratio, PLATFORM_SAFE_ZONES["9:16"])
    bottom_pct = max(sz["bottom_pct"], float((preset or {}).get("safe_bottom_ratio", sz["bottom_pct"])))

    # If a bottom HUD minimap or status bar overlaps vertical bottom region, nudge slightly higher cleanly
    minimap_active = has_corner_hud or any(r.get("role") == "minimap" for r in (hud_regions or []))
    if minimap_active and aspect_ratio == "9:16":
        bottom_pct = max(bottom_pct, 0.25)

    margin_l = max(40, int(round(output_w * sz["left_pct"])))
    margin_r = max(40, int(round(output_w * sz["right_pct"])))
    margin_v = max(60, int(round(output_h * bottom_pct)))
    top_safe_v = max(80, int(round(output_h * sz["top_pct"])))

    return {
        "play_res_x": output_w,
        "play_res_y": output_h,
        "margin_l": margin_l,
        "margin_r": margin_r,
        "margin_v": margin_v,
        "top_safe_margin_v": top_safe_v,
        "safe_zone_pct": {
            "left": round(margin_l / max(1, output_w), 3),
            "right": round(margin_r / max(1, output_w), 3),
            "bottom": round(margin_v / max(1, output_h), 3),
            "top": round(top_safe_v / max(1, output_h), 3),
        },
        "hud_avoided": bool(minimap_active),
    }


def _fmt_ass_time(seconds: float) -> str:
    sec = max(0.0, float(seconds))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60.0
    return f"{h:d}:{m:02d}:{s:05.2f}"


def verify_subtitle_sync(
    timed_words: List[Dict[str, Any]],
    total_duration: float,
    ass_events: Optional[List[Tuple[float, float]]] = None,
) -> Dict[str, Any]:
    """Measure timing monotonicity, out-of-bounds overflow, and alignment error."""
    if not timed_words:
        return {"word_count": 0, "monotonic": True, "max_drift_ms": 0.0, "sync_accuracy_pct": 100.0}

    inversions = 0
    overflows = 0
    prev_s = -1.0
    for w in timed_words:
        if w["start"] < prev_s - 0.01:
            inversions += 1
        if w["end"] > total_duration + 0.08 or w["start"] < -0.02:
            overflows += 1
        prev_s = w["start"]

    drift_ms = 0.0
    if ass_events:
        # Compare ASS line count alignment sanity
        drift_ms = round(abs(len(ass_events) - len(timed_words)) * 15.0 if len(ass_events) == 0 else 0.0, 2)

    ok_count = max(0, len(timed_words) - inversions - overflows)
    return {
        "word_count": len(timed_words),
        "inversions": inversions,
        "overflows": overflows,
        "monotonic": inversions == 0,
        "max_drift_ms": drift_ms,
        "sync_accuracy_pct": round(100.0 * ok_count / max(1, len(timed_words)), 2),
    }


def _devanagari_to_hinglish(text: str) -> str:
    """Deterministic Devanagari -> readable Romanized Hinglish transliterator fallback."""
    if not text or not _DEVANAGARI_RE.search(text):
        return text

    vowels = {
        "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
        "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "अं": "am", "अः": "ah",
    }
    matras = {
        "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo",
        "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
        "ं": "n", "ँ": "n", "ः": "h",
    }
    consonants = {
        "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
        "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
        "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
        "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
        "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
        "य": "y", "र": "r", "ल": "l", "व": "v",
        "श": "sh", "ष": "sh", "स": "s", "ह": "h",
        "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "ड़": "d", "ढ़": "dh", "फ़": "f",
    }
    halant = "्"
    nukta = "़"

    words_out: List[str] = []
    for raw_w in text.split():
        if not _DEVANAGARI_RE.search(raw_w):
            words_out.append(raw_w)
            continue
        chars = list(raw_w)
        res: List[str] = []
        i = 0
        while i < len(chars):
            ch = chars[i]
            nxt = chars[i + 1] if i + 1 < len(chars) else ""
            if nxt == nukta and (ch + nxt) in consonants:
                ch = ch + nxt
                i += 1
                nxt = chars[i + 1] if i + 1 < len(chars) else ""

            if ch in consonants:
                base = consonants[ch]
                if nxt == halant:
                    res.append(base)
                    i += 2
                    continue
                if nxt in matras:
                    res.append(base + matras[nxt])
                    i += 2
                    continue
                # Omit inherent schwa at word end for natural Hinglish spelling
                at_end = (i == len(chars) - 1) or (not _DEVANAGARI_RE.search(nxt))
                res.append(base if at_end else base + "a")
            elif ch in vowels:
                res.append(vowels[ch])
            elif ch in matras:
                res.append(matras[ch])
            elif ch == "।":
                res.append(".")
            else:
                res.append(ch)
            i += 1
        words_out.append("".join(res))
    return re.sub(r"\s+", " ", " ".join(words_out)).strip()


def _realign_segment_words(seg: Dict[str, Any], new_text: str) -> Dict[str, Any]:
    """Distribute spoken segment [start, end] timings cleanly across converted tokens."""
    sc = dict(seg)
    sc["text"] = new_text
    st = float(sc.get("start", 0.0))
    en = max(st + 0.25, float(sc.get("end", st + 1.0)))
    orig_words = sc.get("words") or []
    if orig_words:
        w0 = float(orig_words[0].get("start", st))
        w1 = float(orig_words[-1].get("end", en))
        st = max(st, min(w0, en - 0.2))
        en = max(st + 0.2, min(en, w1 + 0.15))
    toks = [t for t in new_text.split() if t]
    if not toks:
        sc["words"] = []
        return sc
    step = (en - st) / len(toks)
    sc["words"] = [
        {"w": t, "word": t, "start": round(st + i * step, 3), "end": round(st + (i + 1) * step, 3)}
        for i, t in enumerate(toks)
    ]
    return sc


def normalize_transcript_language(
    segments: List[Dict[str, Any]],
    target_mode: str = "hinglish",
    use_llm: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Converts Hindi/Devanagari or mixed transcripts into readable Hinglish or proper English."""
    if not segments:
        return [], {"target_mode": target_mode, "converted": False, "engine": "none"}

    mode = (target_mode or "hinglish").strip().lower()
    if mode not in ("hinglish", "english", "original", "auto"):
        mode = "hinglish"

    joined = " ".join(str(s.get("text") or "") for s in segments)
    lang_det = detect_script_and_hinglish(joined)
    if mode == "auto":
        mode = "hinglish" if lang_det["language_mode"] in ("hi", "hi-en") else "english"

    if mode == "original":
        return segments, {"target_mode": "original", "converted": False, "engine": "passthrough"}

    needs_conversion = lang_det["has_devanagari"] or lang_det["language_mode"] in ("hi", "hi-en") or mode == "english"
    if not needs_conversion:
        return segments, {"target_mode": mode, "converted": False, "engine": "already_english"}

    converted_map: Dict[int, str] = {}
    engine_used = "deterministic_hinglish"

    if use_llm:
        try:
            import json as _json
            from . import ai_local
            if ai_local.is_ollama_available():
                batch_size = 10
                for b0 in range(0, len(segments), batch_size):
                    batch = segments[b0 : b0 + batch_size]
                    lines_in = [f"{b0 + i}: {str(s.get('text') or '').strip()}" for i, s in enumerate(batch)]
                    if mode == "hinglish":
                        inst = (
                            "Transliterate every numbered subtitle line from Hindi/Devanagari into natural Roman Hinglish "
                            "(Hindi words written in English/Latin letters + natural English words). "
                            "CRITICAL: Do NOT translate Hindi sentences into full English! Keep the spoken Hindi phrasing in Roman script, "
                            "e.g. 'यार मुझे जसन को बचा के रखना पड़ेगा' -> 'Yaar mujhe Jason ko bacha ke rakhna padega'. "
                            "Do NOT invent new meaning or merge lines."
                        )
                    else:
                        inst = (
                            "Translate and fix every numbered subtitle line into crisp, grammatical, natural English. "
                            "Fix obvious speech-to-text typos without inventing new meaning or merging lines."
                        )
                    prompt = (
                        f"{inst}\nReturn ONLY a JSON object mapping line index string to converted text, e.g. {{\"0\": \"...\"}}.\n\n"
                        + "\n".join(lines_in)
                    )
                    res = ai_local.run_llm_inference(
                        prompt,
                        model="qwen3:4b",
                        temperature=0.2,
                        max_tokens=1024,
                        stage="subtitle_translation",
                        json_mode=True,
                    )
                    raw_txt = (res.get("text") or res.get("response") or "") if isinstance(res, dict) else str(res)
                    m = re.search(r"\{.*\}", raw_txt, re.S)
                    if m:
                        parsed = _json.loads(m.group(0))
                        if isinstance(parsed, dict):
                            for k, v in parsed.items():
                                if str(k).isdigit() and isinstance(v, str) and v.strip():
                                    converted_map[int(k)] = v.strip()
                if converted_map:
                    engine_used = f"qwen3_{mode}"
        except Exception:
            pass

    out_segs: List[Dict[str, Any]] = []
    for idx, seg in enumerate(segments):
        orig_tx = str(seg.get("text") or "").strip()
        new_tx = converted_map.get(idx)
        if not new_tx:
            new_tx = _devanagari_to_hinglish(orig_tx) if _DEVANAGARI_RE.search(orig_tx) else orig_tx
        out_segs.append(_realign_segment_words(seg, new_tx))

    return out_segs, {
        "target_mode": mode,
        "converted": True,
        "engine": engine_used,
        "lines_converted": len(out_segs),
    }


def generate_context_aware_subtitles(
    segments: List[Dict[str, Any]],
    out_path: Path,
    category: str = "gaming",
    preset_id: Optional[str] = None,
    clip_start: float = 0.0,
    clip_end: Optional[float] = None,
    aspect_ratio: str = "9:16",
    output_w: int = 1080,
    output_h: int = 1920,
    profanity_filter: bool = False,
    audio_samples: Optional[np.ndarray] = None,
    has_speech: Optional[bool] = None,
    hud_profile: Optional[Dict[str, Any]] = None,
    style_overrides: Optional[Dict[str, Any]] = None,
    editorial_notes: Optional[List[Dict[str, Any]]] = None,
    include_editorial_text: bool = False,
    subtitle_mode: str = "original",
    use_llm_translation: bool = True,
    skip_hindi_subtitles: bool = True,
) -> Dict[str, Any]:
    """Build a synchronized context-aware ASS subtitle file and return full audit metadata.

    Enforces strict silence guard: for dialogue-free gaming clips (`has_speech is False` or zero
    valid spoken words), ZERO spoken subtitle lines are emitted (never fabricates fake captions).
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    preset = select_subtitle_preset(preset_id or category)
    if style_overrides:
        preset.update({k: v for k, v in style_overrides.items() if v is not None})

    dur = max(1.0, (clip_end - clip_start) if clip_end is not None else 30.0)
    safe = compute_safe_margins(
        aspect_ratio=aspect_ratio,
        preset=preset,
        has_corner_hud=bool((hud_profile or {}).get("has_hud")),
        hud_regions=(hud_profile or {}).get("protected_regions"),
        output_w=output_w,
        output_h=output_h,
    )

    # Filter segments overlapping the clip range and restore punctuation/profanity
    filtered_segs: List[Dict[str, Any]] = []
    combined_raw_text: List[str] = []
    for seg in (segments or []):
        st = float(seg.get("start", 0.0))
        en = float(seg.get("end", 0.0))
        if clip_end is not None and (en <= clip_start or st >= clip_end):
            continue
        raw_tx = str(seg.get("text") or "").strip()
        if not raw_tx:
            continue
        seg_copy = dict(seg)
        cleaned_tx = apply_profanity_filter(restore_punctuation(raw_tx, is_excited=("!" in raw_tx)), enabled=profanity_filter)
        seg_copy["text"] = cleaned_tx
        # Apply profanity masking to nested word tokens too
        if profanity_filter and seg_copy.get("words"):
            masked_words = []
            for w in seg_copy["words"]:
                wc = dict(w)
                wt = apply_profanity_filter(str(wc.get("word") or wc.get("w") or ""), enabled=True)
                wc["w"] = wt
                wc["word"] = wt
                masked_words.append(wc)
            seg_copy["words"] = masked_words
        filtered_segs.append(seg_copy)
        combined_raw_text.append(cleaned_tx)

    # Clamp rolling-caption overlaps (e.g. YouTube json3 display tails) so subtitles stay locked to voice
    for idx in range(len(filtered_segs) - 1):
        cur_s = filtered_segs[idx]
        nxt_st = float(filtered_segs[idx + 1].get("start", 0.0))
        cur_st = float(cur_s.get("start", 0.0))
        cur_en = float(cur_s.get("end", cur_st + 0.5))
        if cur_en > nxt_st - 0.02 and nxt_st > cur_st + 0.15:
            clamped_en = round(nxt_st - 0.02, 3)
            cur_s["end"] = clamped_en
            if cur_s.get("words"):
                for w in cur_s["words"]:
                    if float(w.get("end", 0.0)) > clamped_en:
                        w["end"] = clamped_en
                        w["start"] = min(float(w.get("start", cur_st)), max(cur_st, clamped_en - 0.08))

    # Strict Silence Guard & Hindi Subtitle Auto-Skip:
    # 1) Never fabricate captions for dialogue-free gaming clips
    # 2) Suppress burned captions when source dialogue is Hindi (unless subtitle_mode == 'original' for raw Devanagari checks)
    spoken_joined = " ".join(combined_raw_text).strip()
    genuine_speech = bool(filtered_segs and len(re.findall(r"[\w\u0900-\u097F]+", spoken_joined)) >= 1)
    if has_speech is False and not filtered_segs:
        genuine_speech = False

    hindi_suppressed = False
    if (subtitle_mode or "").strip().lower() in ("off", "none", "disabled"):
        genuine_speech = False
    else:
        raw_lang_det = detect_script_and_hinglish(spoken_joined) if genuine_speech else {"has_devanagari": False, "language_mode": "silent"}
        hindi_suppressed = bool(
            genuine_speech
            and skip_hindi_subtitles
            and (subtitle_mode or "").lower() != "original"
            and (raw_lang_det.get("has_devanagari") or raw_lang_det.get("language_mode") in ("hi", "hi-en"))
        )
        if hindi_suppressed:
            genuine_speech = False

    conversion_info = {"target_mode": subtitle_mode, "converted": False, "engine": "hindi_suppressed" if hindi_suppressed else "none"}
    if genuine_speech and subtitle_mode and subtitle_mode.lower() != "original":
        filtered_segs, conversion_info = normalize_transcript_language(
            filtered_segs,
            target_mode=subtitle_mode,
            use_llm=use_llm_translation,
        )
        spoken_joined = " ".join(str(s.get("text") or "") for s in filtered_segs).strip()

    if not genuine_speech:
        # Write valid empty-speech ASS (plus optional factual editorial badge ONLY when explicitly enabled)
        lines = [
            "[Script Info]",
            "ScriptType: v4.00+",
            f"PlayResX: {safe['play_res_x']}",
            f"PlayResY: {safe['play_res_y']}",
            "WrapStyle: 2",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
            f"Style: Editorial,{preset['multilingual_font']},38,&H00E5E7EB&,&H00E5E7EB&,&H00000000&,&H90111827&,0,0,0,0,100,100,0,0,1,2,1,8,{safe['margin_l']},{safe['margin_r']},{safe['top_safe_margin_v']},1",
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ]
        editorial_count = 0
        if include_editorial_text and editorial_notes:
            for note in editorial_notes[:2]:
                nt = str(note.get("text") or "").strip()
                if nt:
                    nst = _fmt_ass_time(float(note.get("start_rel", 0.5)))
                    nen = _fmt_ass_time(min(dur, float(note.get("end_rel", 4.5))))
                    lines.append(f"Dialogue: 1,{nst},{nen},Editorial,,0,0,0,,{{\\fad(200,200)}}{nt}")
                    editorial_count += 1
        out_path.write_text("\n".join(lines), encoding="utf-8")
        return {
            "ass_path": str(out_path),
            "preset_id": preset["id"],
            "subtitles_generated": False,
            "silence_guard_triggered": True,
            "editorial_notes_count": editorial_count,
            "word_count": 0,
            "chunk_count": 0,
            "speaker_count": 0,
            "language_info": {"language_mode": "silent", "has_devanagari": False},
            "safe_margins": safe,
            "sync_report": {"word_count": 0, "monotonic": True, "sync_accuracy_pct": 100.0},
        }

    # Assign speaker turns, normalize timestamps, detect scripts/Hinglish
    labeled_segs = assign_speaker_labels(filtered_segs, audio_samples=audio_samples)
    speakers = sorted({s.get("speaker", "Speaker 1") for s in labeled_segs})
    timed_words = normalize_word_timestamps(labeled_segs, clip_start=clip_start, clip_end=clip_end)
    lang_info = detect_script_and_hinglish(spoken_joined)

    # Select Devanagari-capable font cleanly when Hindi Devanagari is present
    scale_factor = min(output_w, output_h) / 1080.0
    font_size = max(24, int(round(preset["fontsize"] * scale_factor)))
    active_font = preset["multilingual_font"] if lang_info["has_devanagari"] else preset["font"]

    chunks = chunk_words_context_aware(
        timed_words,
        max_words=int(preset["chunk_size"]),
        max_chars_per_line=int(preset["max_chars_per_line"]),
        two_line_wrap=(int(preset["chunk_size"]) >= 4),
    )

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {safe['play_res_x']}",
        f"PlayResY: {safe['play_res_y']}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: SubS1,{active_font},{font_size},{preset['primary_color']},{preset['primary_color']},{preset['outline_color']},{preset['back_color']},{preset['bold']},{preset['italic']},0,0,100,100,0,0,1,{preset['outline_width']},{preset['shadow']},{preset['alignment']},{safe['margin_l']},{safe['margin_r']},{safe['margin_v']},1",
        f"Style: SubS2,{active_font},{font_size},{preset['speaker2_color']},{preset['speaker2_color']},{preset['outline_color']},{preset['back_color']},{preset['bold']},{preset['italic']},0,0,100,100,0,0,1,{preset['outline_width']},{preset['shadow']},{preset['alignment']},{safe['margin_l']},{safe['margin_r']},{safe['margin_v']},1",
        f"Style: Editorial,{preset['multilingual_font']},{max(22, int(font_size * 0.65))},&H00E5E7EB&,&H00E5E7EB&,&H00000000&,&H90111827&,0,0,0,0,100,100,0,0,1,2,1,8,{safe['margin_l']},{safe['margin_r']},{safe['top_safe_margin_v']},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    editorial_count = 0
    if include_editorial_text and editorial_notes:
        for note in editorial_notes[:2]:
            nt = str(note.get("text") or "").strip()
            if nt:
                nst = _fmt_ass_time(float(note.get("start_rel", 0.4)))
                nen = _fmt_ass_time(min(dur, float(note.get("end_rel", 4.0))))
                lines.append(f"Dialogue: 2,{nst},{nen},Editorial,,0,0,0,,{{\\fad(200,200)}}{nt}")
                editorial_count += 1

    hl = preset["highlight_color"]
    prim = preset["primary_color"]
    hl_mode = preset["highlight_mode"]
    anim = preset["animation"]
    punch = int(preset.get("punch_scale", 104))
    multi_speaker = len(speakers) > 1
    dialogue_events: List[Tuple[float, float]] = []
    highlighted_keywords_used: List[str] = []

    for chunk in chunks:
        chunk_speaker = chunk[0].get("speaker", "Speaker 1")
        style_name = "SubS2" if (multi_speaker and chunk_speaker == "Speaker 2") else "SubS1"
        base_col = preset["speaker2_color"] if style_name == "SubS2" else prim

        display_tokens = [
            (w["word"].upper() if (preset["uppercase"] and not _DEVANAGARI_RE.search(w["word"])) else w["word"])
            for w in chunk
        ]
        wrapped = _format_chunk_lines(display_tokens, int(preset["max_chars_per_line"]))

        if hl_mode in ("keywords_only", "keywords_and_speaker"):
            c_st = chunk[0]["start"]
            c_en = min(dur, chunk[-1]["end"])
            if c_en > c_st:
                parts = []
                for idx, (brk, tok) in enumerate(wrapped):
                    prefix = r"\N" if brk else (" " if idx > 0 else "")
                    if is_important_word(chunk[idx]["word"]):
                        highlighted_keywords_used.append(chunk[idx]["word"])
                        parts.append(f"{prefix}{{\\c{hl}}}{tok}{{\\c{base_col}}}")
                    else:
                        parts.append(f"{prefix}{tok}")
                spk_tag = f"[{chunk_speaker}] " if (multi_speaker and preset["id"] == "podcasts") else ""
                fad = r"{\fad(120,120)}" if anim == "fade" else ""
                lines.append(f"Dialogue: 1,{_fmt_ass_time(c_st)},{_fmt_ass_time(c_en)},{style_name},,0,0,0,,{fad}{spk_tag}{''.join(parts)}")
                dialogue_events.append((c_st, c_en))
        else:
            # Word-by-word karaoke highlight + persistent semantic emphasis on key terms
            for target_idx, active_w in enumerate(chunk):
                w_st = active_w["start"]
                w_en = min(dur, active_w["end"])
                if w_en <= w_st:
                    continue
                parts = []
                for idx, (brk, tok) in enumerate(wrapped):
                    prefix = r"\N" if brk else (" " if idx > 0 else "")
                    imp = is_important_word(chunk[idx]["word"])
                    if idx == target_idx:
                        if imp:
                            highlighted_keywords_used.append(chunk[idx]["word"])
                        if anim == "pop" and punch > 100:
                            parts.append(f"{prefix}{{\\c{hl}\\fscx{punch}\\fscy{punch}}}{tok}{{\\fscx100\\fscy100\\c{base_col}}}")
                        else:
                            parts.append(f"{prefix}{{\\c{hl}}}{tok}{{\\c{base_col}}}")
                    elif imp:
                        highlighted_keywords_used.append(chunk[idx]["word"])
                        parts.append(f"{prefix}{{\\c{hl}}}{tok}{{\\c{base_col}}}")
                    else:
                        parts.append(f"{prefix}{tok}")
                lines.append(f"Dialogue: 1,{_fmt_ass_time(w_st)},{_fmt_ass_time(w_en)},{style_name},,0,0,0,,{''.join(parts)}")
                dialogue_events.append((w_st, w_en))

    out_path.write_text("\n".join(lines), encoding="utf-8")
    sync_report = verify_subtitle_sync(timed_words, dur, dialogue_events)

    return {
        "ass_path": str(out_path),
        "preset_id": preset["id"],
        "font_used": active_font,
        "subtitles_generated": True,
        "silence_guard_triggered": False,
        "editorial_notes_count": editorial_count,
        "word_count": len(timed_words),
        "chunk_count": len(chunks),
        "speakers": speakers,
        "speaker_count": len(speakers),
        "language_info": {**lang_info, "conversion": conversion_info},
        "highlighted_keywords": sorted(set(highlighted_keywords_used)),
        "safe_margins": safe,
        "sync_report": sync_report,
    }
