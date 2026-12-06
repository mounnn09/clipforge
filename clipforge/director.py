"""AI Editing Director (Phase 6).

Translates multimodal scene analysis, category strategies, HUD profiles, and user preferences
into a validated, non-excessive editing plan across 9:16, 16:9, 1:1, and 4:5 formats.
"""
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import presets, reframing, subtitles


class EditingPlanValidationError(Exception):
    pass


def create_editing_plan(
    video_path: Path,
    clip_start: float,
    clip_end: float,
    scenes: List[Dict[str, Any]],
    script_data: Optional[Dict[str, Any]] = None,
    preset_id: str = "auto_director",
    manual_overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Assemble a validated, category-aware, non-excessive editing plan."""
    overrides = manual_overrides or {}
    duration = round(clip_end - clip_start, 2)
    if duration <= 0:
        raise EditingPlanValidationError("Clip duration must be strictly positive.")

    category = str(overrides.get("category") or (script_data or {}).get("category") or "gaming")
    aspect_ratio = str(overrides.get("aspect_ratio") or "9:16")
    hud_profile = overrides.get("hud_profile") or (script_data or {}).get("hud_profile")

    # 1. Resolve Editing Preset (prefer explicit -> category fallback -> auto preset)
    resolved_preset_id = preset_id
    if preset_id == "auto_director":
        content_mode = (script_data or {}).get("content_mode", "auto")
        if category == "cinematic":
            resolved_preset_id = "cinematic_breakdown"
        elif category in ("business", "podcasts", "interviews"):
            resolved_preset_id = "minimal_professional"
        elif category in ("entertainment", "vlogs", "sports"):
            resolved_preset_id = "fast_paced"
        else:
            resolved_preset_id = presets.resolve_auto_preset(content_mode, scenes)

    preset = dict(presets.get_preset(resolved_preset_id))
    # Cap aggressive legacy zoom intensity so edits stay clean & natural
    preset["zoom_intensity"] = min(1.12, float(overrides.get("zoom_intensity", preset.get("zoom_intensity", 1.06))))
    if "reframing_mode" in overrides:
        preset["reframing_mode"] = str(overrides["reframing_mode"])
    elif category == "cinematic" and aspect_ratio == "9:16":
        preset["reframing_mode"] = "cinematic_stacked"

    # 2. Fast Multi-Aspect & HUD-Aware Reframing Plan
    reframer = reframing.SmartReframer()
    manual_pan = int(overrides.get("manual_pan_offset", 0))
    reframe_plan = reframer.generate_clip_reframing_plan(
        video_path,
        clip_start,
        clip_end,
        scenes,
        manual_pan_offset=manual_pan,
        framing_mode=preset["reframing_mode"],
        aspect_ratio=aspect_ratio,
        hud_profile=hud_profile,
        category=category,
    )
    out_w, out_h = reframe_plan["target_resolution"]

    # 3. Dynamic Multi-Beat Scene-Aware Zoom (2-3 smooth punch-in ramps for engaging pacing)
    zoom_instructions: List[Dict[str, Any]] = []
    allow_zoom = bool(overrides.get("scene_aware_zoom", preset.get("punch_in_enabled", True)))
    if allow_zoom and category != "cinematic" and duration >= 10.0:
        zf_base = round(min(1.12, max(1.06, preset["zoom_intensity"])), 2)
        beat_anchors = [0.16, 0.50] if duration < 32.0 else [0.14, 0.46, 0.76]
        for b_idx, frac in enumerate(beat_anchors):
            zs = round(max(1.2, duration * frac), 2)
            zd = round(min(3.8, max(2.2, duration * 0.14)), 2)
            ze = round(min(duration - 0.5, zs + zd), 2)
            if ze - zs >= 1.2:
                zoom_instructions.append({
                    "type": "smooth_scene_zoom",
                    "start_rel": zs,
                    "end_rel": ze,
                    "zoom_factor": round(min(1.12, zf_base + (0.02 if b_idx % 2 == 1 else 0.0)), 2),
                    "smoothing": "ease_in_out",
                })

    # 4. Opening Hook & Editorial Overlays (strictly opt-in via include_editorial_text to avoid clutter)
    include_editorial = bool(overrides.get("include_editorial_text", False))
    hook_text = (script_data or {}).get("script", {}).get("hook", "")
    hook_words = (hook_text or "").split()
    short_hook = " ".join(hook_words[:9]).upper() if len(hook_words) > 9 else hook_text.upper()

    hook_overlay = {
        "text": overrides.get("hook_text", short_hook if include_editorial else ""),
        "start_rel": 0.2,
        "end_rel": min(3.5, duration * 0.25),
        "style": "animated_headline",
        "typography": preset["typography"],
        "safe_margin_top": 180,
    }

    annotations: List[Dict[str, Any]] = []
    if include_editorial and (script_data or {}).get("script", {}).get("visual_annotation"):
        annotations.append({
            "type": preset.get("annotation_style", "editorial"),
            "text": str(script_data["script"]["visual_annotation"]),
            "start_rel": 1.0,
            "end_rel": min(duration - 0.5, 5.5),
            "position": "top",
        })

    # 5. Audio Adjustments & Subtitle Style
    audio_adj = dict(preset.get("audio", {}))
    audio_adj.setdefault("target_lufs", -14.0)
    audio_adj.setdefault("fade_in_sec", 0.15)
    audio_adj.setdefault("fade_out_sec", 0.30)
    audio_adj["noise_reduction"] = bool(overrides.get("noise_reduction", True))
    audio_adj["remove_silence"] = bool(overrides.get("remove_silence", category in ("podcasts", "interviews", "educational", "business")))
    if "music_volume" in overrides:
        audio_adj["music_volume"] = float(overrides["music_volume"])
    if "original_volume" in overrides:
        audio_adj["original_volume"] = float(overrides["original_volume"])

    subtitle_preset = str(overrides.get("subtitle_preset") or subtitles.select_subtitle_preset(category)["id"])

    # 6. Assemble Complete Editing Plan
    plan = {
        "preset_id": resolved_preset_id,
        "preset_name": preset["name"],
        "category": category,
        "aspect_ratio": aspect_ratio,
        "output_width": out_w,
        "output_height": out_h,
        "subtitle_preset": subtitle_preset,
        "subtitle_mode": str(overrides.get("subtitle_mode") or "hinglish"),
        "profanity_filter": bool(overrides.get("profanity_filter", False)),
        "include_editorial_text": include_editorial,
        "has_speech": overrides.get("has_speech"),
        "hud_profile": hud_profile,
        "clip_start": round(clip_start, 2),
        "clip_end": round(clip_end, 2),
        "duration": duration,
        "source_video": str(video_path),
        "reframing": reframe_plan,
        "zoom_instructions": zoom_instructions,
        "hook_overlay": hook_overlay,
        "annotations": annotations,
        "audio_adjustments": audio_adj,
        "transition_type": overrides.get("transition_type", "smooth_fade" if category in ("cinematic", "educational", "podcasts") else "hard_cut"),
        "transition_duration": float(overrides.get("transition_duration", 0.22 if category in ("cinematic", "educational") else 0.12)),
        "scene_count": len(reframe_plan.get("scene_segments", [])),
    }

    validate_editing_plan(plan)
    return plan


def validate_editing_plan(plan: Dict[str, Any]) -> None:
    """Validate all AI-generated editing instructions before execution."""
    dur = plan.get("duration", 0)
    if dur < 1.0 or dur > 120.0:
        raise EditingPlanValidationError(f"Invalid clip duration: {dur}s (must be between 1s and 120s)")

    ref = plan.get("reframing", {})
    for seg in ref.get("scene_segments", []):
        if seg.get("crop_x_start", 0) < 0 or seg.get("crop_x_end", 0) < 0:
            raise EditingPlanValidationError(f"Negative crop coordinates detected in segment: {seg}")
        if seg.get("end", 0) > plan["clip_end"] + 1.0:
            raise EditingPlanValidationError(f"Segment end {seg['end']} exceeds clip boundary {plan['clip_end']}")

    hook = plan.get("hook_overlay", {})
    if hook.get("end_rel", 0) > dur:
        hook["end_rel"] = round(dur * 0.25, 2)

    # Strict restraint guard: reject jarring excessive zoom factors or too many zooms
    zooms = plan.get("zoom_instructions", [])
    if len(zooms) > max(1, int(dur // 12) + 1):
        plan["zoom_instructions"] = zooms[: max(1, int(dur // 12))]
    for z in plan.get("zoom_instructions", []):
        if z["zoom_factor"] < 1.0 or z["zoom_factor"] > 1.35:
            raise EditingPlanValidationError(f"Excessive zoom factor: {z['zoom_factor']} (safe limit 1.00-1.35)")
        if z["end_rel"] > dur:
            z["end_rel"] = dur
