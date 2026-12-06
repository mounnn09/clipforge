"""Advanced ASS Subtitle & Word-Level Karaoke Caption Generator.
Supports 5 caption presets, karaoke active-word punch highlighting, safe-zone positioning,
maximum words per chunk, and distinct layers for voiceover narration and source dialogue.
"""
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import subtitles

CAPTION_PRESETS: Dict[str, Dict[str, Any]] = {
    "bold_gaming": {
        "id": "bold_gaming",
        "name": "Bold Gaming Captions",
        "font": "Impact",
        "fontsize": 68,
        "primary_color": "&H00FFFFFF&",
        "highlight_color": "&H0000E5FF&",  # Vibrant Cyan
        "outline_color": "&H00000000&",
        "outline_width": 5,
        "margin_v": 420,
        "chunk_size": 3,
        "punch_scale": 108,
    },
    "dynamic_keywords": {
        "id": "dynamic_keywords",
        "name": "Dynamic Keyword Highlighting",
        "font": "DejaVu Sans",
        "fontsize": 62,
        "primary_color": "&H00FFFFFF&",
        "highlight_color": "&H003ECF8E&",  # Mint Green
        "outline_color": "&H00000000&",
        "outline_width": 4,
        "margin_v": 420,
        "chunk_size": 4,
        "punch_scale": 106,
    },
    "minimal_professional": {
        "id": "minimal_professional",
        "name": "Minimal Professional",
        "font": "Arial",
        "fontsize": 48,
        "primary_color": "&H00FFFFFF&",
        "highlight_color": "&H00D4AF37&",  # Gold
        "outline_color": "&H00000000&",
        "outline_width": 2,
        "margin_v": 400,
        "chunk_size": 5,
        "punch_scale": 100,
    },
    "documentary": {
        "id": "documentary",
        "name": "Documentary Subtitles",
        "font": "Arial",
        "fontsize": 46,
        "primary_color": "&H00F0F0F0&",
        "highlight_color": "&H003B82F6&",  # Sapphire Blue
        "outline_color": "&H00000000&",
        "outline_width": 2,
        "margin_v": 380,
        "chunk_size": 5,
        "punch_scale": 100,
    },
    "cinematic": {
        "id": "cinematic",
        "name": "Cinematic Captions",
        "font": "DejaVu Sans",
        "fontsize": 54,
        "primary_color": "&H00FFFFFF&",
        "highlight_color": "&H00F5A623&",  # Amber
        "outline_color": "&H00000000&",
        "outline_width": 3,
        "margin_v": 440,
        "chunk_size": 4,
        "punch_scale": 104,
    },
}


def list_caption_presets() -> List[Dict[str, Any]]:
    """Return catalog of available caption presets (including all 6 Phase 5 category presets)."""
    combined = {}
    for k, v in subtitles.SUBTITLE_PRESETS.items():
        combined[k] = {
            "id": k,
            "name": v["name"],
            "font": v["font"],
            "fontsize": v["fontsize"],
            "safe_bottom_ratio": v["safe_bottom_ratio"],
        }
    for k, v in CAPTION_PRESETS.items():
        if k not in combined:
            combined[k] = {
                "id": k,
                "name": v["name"],
                "font": v["font"],
                "fontsize": v["fontsize"],
                "margin_v": v["margin_v"],
            }
    return list(combined.values())


generate_context_aware_ass = subtitles.generate_context_aware_subtitles


def fmt_ass_time(seconds: float) -> str:
    """Format seconds into ASS timestamp H:MM:SS.cs."""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h:d}:{m:02d}:{s:05.2f}"


def generate_karaoke_ass(
    word_timings: List[Dict[str, Any]],
    out_path: Path | str,
    preset_id: str = "bold_gaming",
    hook_overlay: Optional[Dict[str, Any]] = None,
    annotations: Optional[List[Dict[str, Any]]] = None,
    total_duration: float = 30.0,
    source_dialogue: Optional[List[Dict[str, Any]]] = None,
) -> Path:
    """Generates a complete multi-layer ASS subtitle script featuring:
    1. Opening hook headline (0-3s top safe zone)
    2. Telemetry HUD annotations (safe margins)
    3. Karaoke active-word punch highlighted captions
    4. Optional distinct layer for source dialogue
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    preset = CAPTION_PRESETS.get(preset_id, CAPTION_PRESETS["bold_gaming"])
    font = preset["font"]
    size = preset["fontsize"]
    prim = preset["primary_color"]
    hl = preset["highlight_color"]
    outl = preset["outline_color"]
    outl_w = preset["outline_width"]
    mv = preset["margin_v"]
    chunk_sz = preset["chunk_size"]
    punch = preset.get("punch_scale", 106)

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: 1080",
        "PlayResY: 1920",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        # Style K: Karaoke voiceover captions at safe bottom area (MarginV)
        f"Style: K,{font},{size},{prim},{prim},{outl},&H90000000,1,0,0,0,100,100,0,0,1,{outl_w},2,2,60,60,{mv},1",
        # Style Hook: Impactful animated top hook headline (MarginV: 200)
        "Style: Hook,Impact,64,&H0000FFFF&,&H0000FFFF&,&H00000000,&H90000000,1,0,0,0,100,100,1,0,1,6,3,8,60,60,200,1",
        # Style HUD: Tech annotation badge (MarginV: 1520)
        "Style: HUD,Consolas,38,&H003ECF8E&,&H003ECF8E&,&H00000000,&HA0000000,1,0,0,0,100,100,0,0,1,3,1,1,60,60,1520,1",
        # Style Dialogue: Lower opacity distinct layer for original game speech (MarginV: 620)
        "Style: Dialogue,Arial,42,&H00D0D0D0&,&H00D0D0D0&,&H00000000,&H80000000,0,1,0,0,100,100,0,0,1,2,1,2,60,60,620,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    # 1. Opening Hook Headline Event
    if hook_overlay and hook_overlay.get("text"):
        h_st = fmt_ass_time(hook_overlay.get("start_rel", 0.2))
        h_en = fmt_ass_time(min(total_duration, hook_overlay.get("end_rel", 3.2)))
        h_text = hook_overlay["text"].upper()
        lines.append(f"Dialogue: 2,{h_st},{h_en},Hook,,0,0,0,,{{\\fad(150,300)}}{h_text}")

    # 2. Telemetry HUD Annotation Events
    if annotations:
        for anno in annotations:
            a_st = fmt_ass_time(anno.get("start_rel", 1.0))
            a_en = fmt_ass_time(min(total_duration, anno.get("end_rel", 5.5)))
            a_text = anno.get("text", "")
            lines.append(f"Dialogue: 2,{a_st},{a_en},HUD,,0,0,0,,{{\\fad(200,250)}}[ {a_text} ]")

    # 3. Source Game Dialogue (Layer 0, above subtitles)
    if source_dialogue:
        for dg in source_dialogue:
            st = float(dg.get("start", 0.0))
            en = float(dg.get("end", 0.0))
            txt = dg.get("text", "").strip()
            if txt and en > st:
                lines.append(f"Dialogue: 0,{fmt_ass_time(st)},{fmt_ass_time(en)},Dialogue,,0,0,0,,({txt})")

    # 4. Word-Level Karaoke Voiceover Captions (Layer 1)
    if word_timings:
        # Group words into digestible mobile chunks (3-4 words per line)
        for i in range(0, len(word_timings), chunk_sz):
            chunk = word_timings[i : i + chunk_sz]
            for target_idx, active_item in enumerate(chunk):
                w_st = max(0.0, float(active_item.get("start", 0.0)))
                w_en = min(total_duration, float(active_item.get("end", w_st + 0.3)))
                if w_en <= w_st:
                    continue

                phrase_parts = []
                for idx, item in enumerate(chunk):
                    raw_w = item.get("word", "").upper()
                    if idx == target_idx:
                        # Highlight active word with accent color and optional subtle scale punch
                        if punch > 100:
                            phrase_parts.append(f"{{\\c{hl}}}{{\\fscx{punch}\\fscy{punch}}}{raw_w}{{\\fscx100\\fscy100}}{{\\c{prim}}}")
                        else:
                            phrase_parts.append(f"{{\\c{hl}}}{raw_w}{{\\c{prim}}}")
                    else:
                        phrase_parts.append(raw_w)

                caption_line = " ".join(phrase_parts)
                lines.append(f"Dialogue: 1,{fmt_ass_time(w_st)},{fmt_ass_time(w_en)},K,,0,0,0,,{caption_line}")

    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path
