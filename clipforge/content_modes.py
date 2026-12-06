"""Content mode definitions and validation for GTA 6 Shorts creation.
Supports the 8 official GTA 6 content strategies with GTA 6 Exclusive Mode enforcement.
"""
from typing import Any, Dict, List, Optional, Tuple

CONTENT_MODES: Dict[str, Dict[str, Any]] = {
    "auto": {
        "id": "auto",
        "name": "Automatic Intelligent Selection",
        "description": "Automatically selects the best GTA 6 strategy (lighting, hidden details, or environment) based on scene telemetry.",
        "requires_comparison_source": False,
        "gta6_exclusive_eligible": True,
        "title_prefix": "GTA 6 Breakdown",
        "is_speculation": False,
    },
    "hidden_details": {
        "id": "hidden_details",
        "name": "Hidden Details & Easter Eggs",
        "description": "Focuses on background environmental storytelling, store signs, parody brands, and subtle world details.",
        "requires_comparison_source": False,
        "gta6_exclusive_eligible": True,
        "title_prefix": "GTA 6 Secret Details",
        "is_speculation": False,
    },
    "trailer_analysis": {
        "id": "trailer_analysis",
        "name": "Trailer Breakdown & Analysis",
        "description": "Factual scene-by-scene analysis of official promotional trailers, character introductions, and cinematography.",
        "requires_comparison_source": False,
        "gta6_exclusive_eligible": True,
        "title_prefix": "GTA 6 Trailer Breakdown",
        "is_speculation": False,
    },
    "graphics_lighting": {
        "id": "graphics_lighting",
        "name": "Graphics & Lighting Analysis",
        "description": "Examines global illumination, PBR materials, screen-space reflections, shadow maps, and atmospheric volumetric fog.",
        "requires_comparison_source": False,
        "gta6_exclusive_eligible": True,
        "title_prefix": "GTA 6 Next-Gen Graphics",
        "is_speculation": False,
    },
    "graphics_analysis": {
        # Alias for graphics_lighting to preserve backward compatibility
        "id": "graphics_analysis",
        "name": "Graphics & Lighting Analysis",
        "description": "Examines global illumination, PBR materials, screen-space reflections, ray-traced shadows, and volumetric fog.",
        "requires_comparison_source": False,
        "gta6_exclusive_eligible": True,
        "title_prefix": "GTA 6 Next-Gen Graphics",
        "is_speculation": False,
    },
    "vice_city_environment": {
        "id": "vice_city_environment",
        "name": "Vice City Environmental Details",
        "description": "Explores Leonida's coastline, waterways, dynamic ocean physics, urban neon architecture, and wildlife ecosystems.",
        "requires_comparison_source": False,
        "gta6_exclusive_eligible": True,
        "title_prefix": "Vice City World Details",
        "is_speculation": False,
    },
    "game_design": {
        "id": "game_design",
        "name": "Game Design & Engine Analysis",
        "description": "Educates viewers on RAGE engine architecture, dense crowd streaming, LOD rendering, and world streaming.",
        "requires_comparison_source": False,
        "gta6_exclusive_eligible": True,
        "title_prefix": "GTA 6 Game Design",
        "is_speculation": False,
    },
    "game_dev_explained": {
        # Alias for game_design for backward compatibility
        "id": "game_dev_explained",
        "name": "Game Design & Engine Analysis",
        "description": "Educates viewers on how Rockstar's RAGE engine handles dense crowds, level of detail, and streaming assets.",
        "requires_comparison_source": False,
        "gta6_exclusive_eligible": True,
        "title_prefix": "How GTA 6 Was Built",
        "is_speculation": False,
    },
    "cinematic_breakdown": {
        "id": "cinematic_breakdown",
        "name": "Cinematic & Directing Breakdown",
        "description": "Explores camera framing, focal length, depth-of-field, color grading, and directorial pacing.",
        "requires_comparison_source": False,
        "gta6_exclusive_eligible": True,
        "title_prefix": "GTA 6 Cinematic Analysis",
        "is_speculation": False,
    },
    "official_updates": {
        "id": "official_updates",
        "name": "Verified Official Updates",
        "description": "Covers confirmed announcements, press releases, and verified details directly from Rockstar Games.",
        "requires_comparison_source": False,
        "gta6_exclusive_eligible": True,
        "title_prefix": "GTA 6 Official News",
        "is_speculation": False,
    },
    "evidence_based_theories": {
        "id": "evidence_based_theories",
        "name": "Evidence-Based Theories (Speculation)",
        "description": "Explores plausible narrative and gameplay theories rooted in observable visual evidence, strictly labeled as speculation.",
        "requires_comparison_source": False,
        "gta6_exclusive_eligible": True,
        "title_prefix": "GTA 6 Theory [Speculation]",
        "is_speculation": True,
    },
    "gta5_vs_gta6": {
        "id": "gta5_vs_gta6",
        "name": "GTA 5 vs GTA 6 Comparison (Test-Only)",
        "description": "Legacy technical test mode comparing Los Santos (2013) and Vice City (2026). Ineligible for production queue.",
        "requires_comparison_source": True,
        "gta6_exclusive_eligible": False,
        "title_prefix": "GTA 5 vs GTA 6",
        "is_speculation": False,
    },
}


def list_content_modes(gta6_exclusive: bool = True) -> List[Dict[str, Any]]:
    """Returns active content modes. When gta6_exclusive is True, filters out non-eligible test modes."""
    unique_modes = []
    seen_names = set()
    for m in CONTENT_MODES.values():
        if gta6_exclusive and not m.get("gta6_exclusive_eligible", True):
            continue
        if m["name"] not in seen_names:
            seen_names.add(m["name"])
            unique_modes.append(m)
    return unique_modes


def validate_mode_for_source(
    mode_id: str,
    source_info: Dict[str, Any],
    gta6_exclusive: bool = True
) -> Tuple[bool, Optional[str]]:
    """Validate whether the chosen mode is allowed for the source footage and mode constraints."""
    mode = CONTENT_MODES.get(mode_id)
    if not mode:
        return False, f"Unknown content mode: {mode_id}"

    if gta6_exclusive and not mode.get("gta6_exclusive_eligible", True):
        return False, (
            f"The mode '{mode['name']}' is disabled in GTA 6 Exclusive Mode. "
            "GTA V and cross-game comparison content are excluded from the production content pipeline."
        )

    if mode.get("requires_comparison_source"):
        title = (source_info.get("title") or "").lower()
        desc = (source_info.get("description") or "").lower()
        text = f"{title} {desc}"
        has_comparison = any(term in text for term in ("vs", "versus", "comparison", "side by side"))
        if not has_comparison:
            return False, (
                "The selected comparison mode requires source footage containing explicit comparison or side-by-side clips."
            )

    return True, None


def select_best_mode(scenes: List[Dict[str, Any]], audio_data: Dict[str, Any]) -> str:
    """Intelligently recommend the optimal GTA 6 content mode for the given footage."""
    neon_count = sum(1 for s in scenes if s.get("metrics", {}).get("neon_aesthetic"))
    golden_count = sum(1 for s in scenes if s.get("metrics", {}).get("golden_hour"))
    high_detail = sum(1 for s in scenes if s.get("metrics", {}).get("detail_complexity", 0) > 0.5)

    if (neon_count + golden_count) >= max(2, len(scenes) * 0.3):
        return "graphics_lighting"
    elif high_detail >= max(2, len(scenes) * 0.4):
        return "hidden_details"
    else:
        return "trailer_analysis"
