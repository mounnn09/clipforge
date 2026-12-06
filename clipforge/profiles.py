"""ClipForge Reusable Production Profiles & Settings Engine.
Defines 8 curated production strategies and non-sensitive profile export/import.
"""

import json
import logging
from typing import Any, Dict, List, Optional

from . import database

log = logging.getLogger("clipforge.profiles")

BUILT_IN_PROFILES = [
    {
        "profile_id": "auto",
        "name": "Automatic Content Selection",
        "description": "Intelligently analyzes source footage visual and audio signals to select the optimal editorial angle.",
        "content_mode": "auto",
        "editing_preset": "auto_director",
        "voice_id": "tech_analyst",
        "caption_preset": "dynamic_keywords",
        "target_duration": 30.0,
        "min_score": 45.0,
        "max_overlap_pct": 30.0,
        "is_built_in": True
    },
    {
        "profile_id": "hidden_details",
        "name": "GTA Hidden Details",
        "description": "Focuses on environmental storytelling, background NPC behaviors, secret Easter eggs, and world details.",
        "content_mode": "hidden_details",
        "editing_preset": "hidden_details",
        "voice_id": "curious_storyteller",
        "caption_preset": "dynamic_keywords",
        "target_duration": 30.0,
        "min_score": 50.0,
        "max_overlap_pct": 25.0,
        "is_built_in": True
    },
    {
        "profile_id": "graphics_analysis",
        "name": "Gaming Technology Explained",
        "description": "Deep-dives into next-gen rendering, volumetric lighting, water simulation, shaders, and physics fidelity.",
        "content_mode": "graphics_analysis",
        "editing_preset": "graphics_analysis",
        "voice_id": "tech_analyst",
        "caption_preset": "clean_minimal",
        "target_duration": 35.0,
        "min_score": 45.0,
        "max_overlap_pct": 30.0,
        "is_built_in": True
    },
    {
        "profile_id": "cinematic_analysis",
        "name": "Cinematic Analysis",
        "description": "Examines cinematography, color grading, focal length, framing composition, and scene pacing.",
        "content_mode": "cinematic_breakdown",
        "editing_preset": "cinematic_breakdown",
        "voice_id": "cinematic_narrator",
        "caption_preset": "word_by_word",
        "target_duration": 30.0,
        "min_score": 45.0,
        "max_overlap_pct": 30.0,
        "is_built_in": True
    },
    {
        "profile_id": "game_dev_explained",
        "name": "Game Design Breakdown",
        "description": "Examines level design, mission pacing, open-world density, encounter balance, and player guidance systems.",
        "content_mode": "game_dev_explained",
        "editing_preset": "auto_director",
        "voice_id": "documentary_narrator",
        "caption_preset": "dynamic_keywords",
        "target_duration": 40.0,
        "min_score": 40.0,
        "max_overlap_pct": 30.0,
        "is_built_in": True
    },
    {
        "profile_id": "gta5_vs_gta6",
        "name": "GTA Comparisons",
        "description": "Direct side-by-side technical and visual comparisons between GTA 5 and GTA 6 fidelity and simulation.",
        "content_mode": "gta5_vs_gta6",
        "editing_preset": "fast_paced",
        "voice_id": "energetic_commentator",
        "caption_preset": "dynamic_keywords",
        "target_duration": 25.0,
        "min_score": 55.0,
        "max_overlap_pct": 20.0,
        "is_built_in": True
    },
    {
        "profile_id": "documentary",
        "name": "Gaming Documentary",
        "description": "Authoritative historical and architectural documentary voiceover detailing world scale and fidelity.",
        "content_mode": "game_dev_explained",
        "editing_preset": "minimal_professional",
        "voice_id": "documentary_narrator",
        "caption_preset": "clean_minimal",
        "target_duration": 45.0,
        "min_score": 45.0,
        "max_overlap_pct": 25.0,
        "is_built_in": True
    },
    {
        "profile_id": "funny_moments",
        "name": "Funny Gaming Moments",
        "description": "High-energy comedic timing, physics glitches, chaotic traffic encounters, and bizarre NPC moments.",
        "content_mode": "funny_moments",
        "editing_preset": "fast_paced",
        "voice_id": "energetic_commentator",
        "caption_preset": "word_by_word",
        "target_duration": 20.0,
        "min_score": 50.0,
        "max_overlap_pct": 20.0,
        "is_built_in": True
    }
]


def init_built_in_profiles():
    """Initializes standard profiles in SQLite database if not present."""
    database.init_db()
    for p in BUILT_IN_PROFILES:
        database.save_production_profile(
            profile_id=p["profile_id"],
            name=p["name"],
            description=p["description"],
            content_mode=p["content_mode"],
            editing_preset=p["editing_preset"],
            voice_id=p["voice_id"],
            caption_preset=p["caption_preset"],
            target_duration=p["target_duration"],
            min_score=p["min_score"],
            max_overlap_pct=p["max_overlap_pct"],
            is_built_in=p["is_built_in"]
        )
    log.info(f"Initialized {len(BUILT_IN_PROFILES)} built-in production profiles.")


def get_profile(profile_id: str) -> Dict[str, Any]:
    """Retrieves profile from database or falls back to built-in default."""
    p = database.get_production_profile(profile_id)
    if p:
        return p
    for b in BUILT_IN_PROFILES:
        if b["profile_id"] == profile_id:
            return b
    return BUILT_IN_PROFILES[0]


def list_profiles() -> List[Dict[str, Any]]:
    """Returns all profiles from SQLite."""
    init_built_in_profiles()
    return database.list_production_profiles()


def export_profiles_json() -> str:
    """Exports all non-sensitive production profiles as formatted JSON.
    Never exports credentials, tokens, or secrets.
    """
    profiles = list_profiles()
    export_payload = {
        "version": "1.0.0",
        "type": "clipforge_production_profiles",
        "exported_at": database.datetime.datetime.now(database.datetime.timezone.utc).isoformat(),
        "profiles": profiles
    }
    return json.dumps(export_payload, indent=2)


def import_profiles_json(json_str: str) -> int:
    """Imports profiles from JSON payload into SQLite database."""
    try:
        data = json.loads(json_str)
        profiles = data.get("profiles", []) if isinstance(data, dict) else data
        imported = 0
        for p in profiles:
            if not p.get("profile_id") or not p.get("name"):
                continue
            database.save_production_profile(
                profile_id=p["profile_id"],
                name=p["name"],
                description=p.get("description", ""),
                content_mode=p.get("content_mode", "auto"),
                editing_preset=p.get("editing_preset", "auto_director"),
                voice_id=p.get("voice_id", "tech_analyst"),
                caption_preset=p.get("caption_preset", "dynamic_keywords"),
                target_duration=float(p.get("target_duration", 30.0)),
                min_score=float(p.get("min_score", 45.0)),
                max_overlap_pct=float(p.get("max_overlap_pct", 30.0)),
                is_built_in=False
            )
            imported += 1
        return imported
    except Exception as e:
        log.error(f"Failed to import profiles: {e}")
        raise ValueError(f"Invalid profile JSON: {e}")
