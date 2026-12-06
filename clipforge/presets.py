"""Editing Presets for ClipForge AI Director.
Defines 8 distinct professional editing styles with typography, effects, transitions, pacing, and visual layout.
"""
from typing import Any, Dict, List, Optional

EDITING_PRESETS: Dict[str, Dict[str, Any]] = {
    "cinematic_breakdown": {
        "id": "cinematic_breakdown",
        "name": "Cinematic GTA Breakdown",
        "description": "Expansive cinematic presentation with subtle pans, elegant typography, and clean full-screen framing.",
        "reframing_mode": "smart_tracking",
        "typography": {
            "title_font": "Arial",
            "title_size": 52,
            "title_color": "&H00FFFFFF",
            "accent_color": "&H00D4AF37",  # Gold accent
            "outline_color": "&H00000000",
            "outline_width": 3,
            "position": "top",
        },
        "transition_type": "crossfade",
        "transition_duration": 0.4,
        "zoom_intensity": 1.04,
        "punch_in_enabled": False,
        "annotation_style": "minimal_badge",
        "audio": {
            "target_lufs": -14.0,
            "fade_in_sec": 0.3,
            "fade_out_sec": 0.5,
            "music_ducking_db": -10.0,
        },
    },
    "hidden_details": {
        "id": "hidden_details",
        "name": "Hidden Details Explained",
        "description": "Analytical breakdown with circular highlights, freeze-frame callouts, and explanatory pointer overlays.",
        "reframing_mode": "smart_tracking",
        "typography": {
            "title_font": "Impact",
            "title_size": 56,
            "title_color": "&H0000FFFF",  # Bright Yellow
            "accent_color": "&H0000E5FF",  # Cyan
            "outline_color": "&H00000000",
            "outline_width": 4,
            "position": "top",
        },
        "transition_type": "hard_cut",
        "transition_duration": 0.0,
        "zoom_intensity": 1.12,
        "punch_in_enabled": True,
        "annotation_style": "circle_callout",
        "audio": {
            "target_lufs": -14.0,
            "fade_in_sec": 0.1,
            "fade_out_sec": 0.3,
            "music_ducking_db": -12.0,
        },
    },
    "graphics_analysis": {
        "id": "graphics_analysis",
        "name": "Graphics and Technology Analysis",
        "description": "Tech-focused HUD overlays, PBR/GI telemetry badges, crisp 60fps tracking, and high-contrast callouts.",
        "reframing_mode": "smart_tracking",
        "typography": {
            "title_font": "DejaVu Sans",
            "title_size": 48,
            "title_color": "&H00E5FFFF",
            "accent_color": "&H003ECF8E",  # Emerald Green
            "outline_color": "&H00000000",
            "outline_width": 3,
            "position": "top",
        },
        "transition_type": "hard_cut",
        "transition_duration": 0.0,
        "zoom_intensity": 1.08,
        "punch_in_enabled": True,
        "annotation_style": "tech_hud",
        "audio": {
            "target_lufs": -14.0,
            "fade_in_sec": 0.15,
            "fade_out_sec": 0.4,
            "music_ducking_db": -12.0,
        },
    },
    "gaming_documentary": {
        "id": "gaming_documentary",
        "name": "Gaming Documentary",
        "description": "Journalistic presentation with formal lower-third title cards, steady subject tracking, and rich narration space.",
        "reframing_mode": "smart_tracking",
        "typography": {
            "title_font": "Arial",
            "title_size": 46,
            "title_color": "&H00FFFFFF",
            "accent_color": "&H003B82F6",  # Blue
            "outline_color": "&H00000000",
            "outline_width": 3,
            "position": "lower_third",
        },
        "transition_type": "dip_to_black",
        "transition_duration": 0.3,
        "zoom_intensity": 1.03,
        "punch_in_enabled": False,
        "annotation_style": "lower_third",
        "audio": {
            "target_lufs": -15.0,
            "fade_in_sec": 0.4,
            "fade_out_sec": 0.6,
            "music_ducking_db": -14.0,
        },
    },
    "fast_paced": {
        "id": "fast_paced",
        "name": "Fast-Paced Gaming Shorts",
        "description": "High-retention mobile short format with dynamic zooms, bold highlighted captions, and rapid scene pacing.",
        "reframing_mode": "smart_tracking",
        "typography": {
            "title_font": "Impact",
            "title_size": 60,
            "title_color": "&H0000FFFF",  # Yellow
            "accent_color": "&H00FF4D8D",  # Neon Pink
            "outline_color": "&H00000000",
            "outline_width": 5,
            "position": "center_top",
        },
        "transition_type": "hard_cut",
        "transition_duration": 0.0,
        "zoom_intensity": 1.15,
        "punch_in_enabled": True,
        "annotation_style": "bold_sticker",
        "audio": {
            "target_lufs": -13.0,
            "fade_in_sec": 0.05,
            "fade_out_sec": 0.2,
            "music_ducking_db": -8.0,
        },
    },
    "gta_comparison": {
        "id": "gta_comparison",
        "name": "GTA Comparison",
        "description": "Side-by-side or split generational comparison layout with clear historical vs next-gen labels.",
        "reframing_mode": "cinematic_stacked",
        "typography": {
            "title_font": "Arial",
            "title_size": 48,
            "title_color": "&H00FFFFFF",
            "accent_color": "&H00F5A623",  # Orange
            "outline_color": "&H00000000",
            "outline_width": 4,
            "position": "top",
        },
        "transition_type": "hard_cut",
        "transition_duration": 0.0,
        "zoom_intensity": 1.0,
        "punch_in_enabled": False,
        "annotation_style": "split_labels",
        "audio": {
            "target_lufs": -14.0,
            "fade_in_sec": 0.2,
            "fade_out_sec": 0.4,
            "music_ducking_db": -10.0,
        },
    },
    "minimal_professional": {
        "id": "minimal_professional",
        "name": "Minimal Professional",
        "description": "Pure focus on high-fidelity video and speech, with distraction-free typography and clean framing.",
        "reframing_mode": "smart_tracking",
        "typography": {
            "title_font": "Arial",
            "title_size": 44,
            "title_color": "&H00FFFFFF",
            "accent_color": "&H00FFFFFF",
            "outline_color": "&H00000000",
            "outline_width": 2,
            "position": "top",
        },
        "transition_type": "hard_cut",
        "transition_duration": 0.0,
        "zoom_intensity": 1.0,
        "punch_in_enabled": False,
        "annotation_style": "none",
        "audio": {
            "target_lufs": -14.0,
            "fade_in_sec": 0.2,
            "fade_out_sec": 0.4,
            "music_ducking_db": -10.0,
        },
    },
    "auto_director": {
        "id": "auto_director",
        "name": "Automatic AI Director",
        "description": "Intelligently selects the optimal preset and visual treatment based on Phase 2 telemetry and scene characteristics.",
        "reframing_mode": "smart_tracking",
        "typography": {
            "title_font": "DejaVu Sans",
            "title_size": 50,
            "title_color": "&H00FFFFFF",
            "accent_color": "&H0000E5FF",
            "outline_color": "&H00000000",
            "outline_width": 3,
            "position": "top",
        },
        "transition_type": "hard_cut",
        "transition_duration": 0.0,
        "zoom_intensity": 1.08,
        "punch_in_enabled": True,
        "annotation_style": "smart_adaptive",
        "audio": {
            "target_lufs": -14.0,
            "fade_in_sec": 0.2,
            "fade_out_sec": 0.4,
            "music_ducking_db": -10.0,
        },
    },
}


def list_presets() -> List[Dict[str, Any]]:
    return list(EDITING_PRESETS.values())


def get_preset(preset_id: str) -> Dict[str, Any]:
    return EDITING_PRESETS.get(preset_id, EDITING_PRESETS["auto_director"])


def resolve_auto_preset(content_mode: str, scenes: List[Dict[str, Any]]) -> str:
    """Choose the best editing style preset based on content mode and scene metrics."""
    if content_mode == "graphics_analysis":
        return "graphics_analysis"
    elif content_mode == "hidden_details":
        return "hidden_details"
    elif content_mode == "gta5_vs_gta6":
        return "gta_comparison"
    elif content_mode == "cinematic_breakdown":
        return "cinematic_breakdown"
    elif content_mode == "funny_moments":
        return "fast_paced"

    # Default based on scenes: check if scenes have high neon / lighting aesthetics
    neon_count = sum(1 for s in scenes if s.get("metrics", {}).get("neon_aesthetic"))
    if neon_count >= 2:
        return "graphics_analysis"
    return "cinematic_breakdown"

