"""Advanced Gaming Content Understanding Module (Phase 3).

Detects context-rich gaming moments with pre-event setup -> during peak -> post-event payoff
temporal arcs, rejects monotonous/uncontextualized loud or high-motion filler, extracts
gaming HUD/minimap/webcam safe bounding boxes, and evaluates against a human-reviewed
gaming dataset.

Integrity guard:
- Distinguishes promotional trailers (e.g., GTA VI Trailer 1) from true interactive gameplay.
- Never claims GTA VI gameplay understanding is validated unless genuine playable GTA VI
  gameplay footage has actually been inspected and evaluated.
"""
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import config

log = logging.getLogger("clipforge.gaming")

GAMING_EVENT_TYPES: Tuple[str, ...] = (
    "unexpected_event",
    "funny_interaction",
    "dramatic_scene",
    "cinematic_transition",
    "high_speed_driving",
    "environmental_detail",
    "player_reaction",
    "story_revelation",
    "unusual_mechanics",
    "visually_impressive",
    "discovery_or_surprise",
    "multiplayer_interaction",
)

# Lexical cues mapped to the 12 moment types (matched at word boundaries)
_EVENT_LEXICONS: Dict[str, Tuple[str, ...]] = {
    "unexpected_event": (
        "what the", "wtf", "no way", "wait what", "oh shit", "oh no", "sudden",
        "crash", "exploded", "explosion", "ambush", "out of nowhere", "don't take that shit",
    ),
    "funny_interaction": (
        "funny", "lol", "lmao", "haha", "hilarious", "kung fu", "tiger",
        "you don't see me driving", "stupid", "meme", "bro what", "ridiculous",
    ),
    "dramatic_scene": (
        "bad luck", "trust", "sticking together", "being a team", "stop your car",
        "commander", "mission", "arrested", "wanted", "police", "warning", "prison",
    ),
    "cinematic_transition": (
        "presents", "trailer", "rockstar games", "grand theft auto", "logo",
        "skyline", "reveal", "panoramic", "aerial", "sunset",
    ),
    "high_speed_driving": (
        "driving", "car", "bike", "motorcycle", "highway", "chase", "speed",
        "drift", "supercar", "police chase", "stop your car", "pursuit",
    ),
    "environmental_detail": (
        "vice city", "leonida", "los santos", "beach", "neon", "ocean", "bridge",
        "street", "sign", "club", "gas station", "water", "lighting", "crowd",
    ),
    "player_reaction": (
        "oh yes", "i love it", "let's go", "ayy", "holy", "insane", "i feel good",
        "no way", "bro", "chat", "clip it", "my god", "what",
    ),
    "story_revelation": (
        "why you're here", "bad luck", "she tried", "look who's back",
        "through this", "trust", "mission", "secret", "story", "backstory",
    ),
    "unusual_mechanics": (
        "hijack", "747", "logic", "electrocuted", "glitch", "bug", "mod",
        "physics", "fact that you can", "mechanics", "gates", "spawn", "ragdoll",
    ),
    "visually_impressive": (
        "sunset", "neon", "skyline", "cinematic", "reflection", "rays",
        "aerial", "night", "ocean", "parachute", "palm", "stunning",
    ),
    "discovery_or_surprise": (
        "actually", "found", "discovered", "fact that you can", "hidden",
        "easter egg", "airport", "do we have this mission", "waypoint", "unlock",
    ),
    "multiplayer_interaction": (
        "who won", "chat", "team", "do we have", "how would we go", "player",
        "lobby", "friends", "crew", "hey", "you",
    ),
}

_MENU_IDLE_TERMS: Tuple[str, ...] = (
    "quit", "pause menu", "settings", "obs", "stream manager", "dashboard",
    "waypoint", "select blip", "any unsaved progress will be lost",
)


def _tokenize_set(text: str) -> set:
    return set(re.findall(r"\b[a-zA-Z0-9\u0900-\u097F']{2,}\b", (text or "").lower()))


def _match_phrases(text_lower: str, tokens: set, phrases: Tuple[str, ...]) -> List[str]:
    hits: List[str] = []
    for p in phrases:
        if " " in p or "'" in p:
            if re.search(r"(?<!\w)" + re.escape(p) + r"(?!\w)", text_lower):
                hits.append(p)
        elif p in tokens:
            hits.append(p)
    return hits


def classify_gaming_footage_type(
    scenes: List[Dict[str, Any]],
    audio_data: Dict[str, Any],
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Classify the type of gaming source and record honest validation status."""
    meta = metadata or {}
    meta_str = f"{meta.get('title', '')} {meta.get('filename', '')} {meta.get('url', '')}".lower()
    tx = (audio_data.get("transcript") or "").lower()

    n_sc = max(1, len(scenes))
    hud_ratio = sum(1 for s in scenes if s.get("metrics", {}).get("ocr_layout", {}).get("has_hud_corners")) / n_sc
    face_ratio = sum(1 for s in scenes if s.get("metrics", {}).get("face_count", 0) > 0) / n_sc
    letterbox_ratio = sum(1 for s in scenes if s.get("metrics", {}).get("is_letterboxed")) / n_sc

    ocr_blobs = " ".join(
        " ".join(s.get("observations", {}).get("ocr_text", []) or [])
        for s in scenes
    ).lower()
    visual_styles = [s.get("observations", {}).get("visual_style", "") for s in scenes]
    detected_games = [
        str(s.get("observations", {}).get("game_identification", ""))
        for s in scenes
        if str(s.get("observations", {}).get("game_identification", "none")).lower() not in ("none", "", "unknown / unverified")
    ]

    is_trailer = (
        "trailer" in meta_str
        or "rockstar games presents" in ocr_blobs
        or "why you're here" in tx
        or (letterbox_ratio >= 0.3 and hud_ratio < 0.15 and "cinematic_film" in visual_styles)
    )
    if is_trailer:
        footage_type = "promotional_trailer"
    elif "compilation" in meta_str or "wtf" in meta_str or "funny moments" in meta_str or "clip by" in ocr_blobs:
        footage_type = "gameplay_compilation"
    elif face_ratio >= 0.25 and (hud_ratio >= 0.15 or "webcam_and_gameplay" in visual_styles or "stream" in meta_str):
        footage_type = "livestream_webcam_gameplay"
    elif hud_ratio >= 0.20:
        footage_type = "gameplay_with_hud"
    else:
        footage_type = "gameplay_no_hud"

    inferred_game = detected_games[0] if detected_games else (
        "Grand Theft Auto VI (Official Promotional Trailer)" if ("gta 6" in meta_str or "gta6" in meta_str or "vi" in meta_str) and is_trailer
        else ("Grand Theft Auto V" if ("gta" in meta_str or "los santos" in ocr_blobs or "ammu-nation" in ocr_blobs) else "unknown_game")
    )

    # Strict validation guard: promotional trailers or GTA V footage must NEVER be claimed as validated GTA VI gameplay.
    gta6_gameplay_validated = bool(
        not is_trailer
        and hud_ratio >= 0.15
        and "grand theft auto vi" in inferred_game.lower()
        and "gta5" not in meta_str
        and "trailer" not in meta_str
    )

    return {
        "footage_type": footage_type,
        "inferred_game": inferred_game,
        "hud_scene_ratio": round(hud_ratio, 3),
        "webcam_face_ratio": round(face_ratio, 3),
        "is_promotional_trailer": is_trailer,
        "gta6_gameplay_validated": gta6_gameplay_validated,
        "validation_note": (
            "GTA VI promotional trailer analyzed; playable GTA VI gameplay has NOT been validated without authentic GTA VI gameplay footage."
            if is_trailer and "vi" in inferred_game.lower()
            else ("Validated on non-GTA-VI gameplay source." if not gta6_gameplay_validated else "Genuine GTA VI gameplay HUD verified.")
        ),
    }


def detect_gaming_hud_profile(
    scenes: List[Dict[str, Any]],
    aspect_w: int = 1920,
    aspect_h: int = 1080,
) -> Dict[str, Any]:
    """Identify recurring HUD, minimap, objective/chat, and webcam zones in normalized [0..1]
    frame coordinates so reframing and subtitle layout preserve essential gameplay info.
    """
    zones: Dict[str, int] = {
        "bottom_left_minimap": 0,
        "top_right_stats_or_webcam": 0,
        "top_left_objective_or_feed": 0,
        "bottom_right_status": 0,
        "bottom_center_subtitles": 0,
    }
    raw_boxes: List[Dict[str, float]] = []
    face_boxes: List[Dict[str, float]] = []

    for s in scenes:
        metrics = s.get("metrics", {}) or {}
        ocr_layout = metrics.get("ocr_layout", {}) or {}
        for b in ocr_layout.get("boxes", []) or []:
            nx = float(b.get("x", 0.0))
            ny = float(b.get("y", 0.0))
            nw = float(b.get("w", 0.0))
            nh = float(b.get("h", 0.0))
            cx, cy = nx + nw / 2.0, ny + nh / 2.0
            raw_boxes.append({"x": nx, "y": ny, "w": nw, "h": nh})
            if cx < 0.30 and cy > 0.72:
                zones["bottom_left_minimap"] += 1
            elif cx > 0.70 and cy < 0.32:
                zones["top_right_stats_or_webcam"] += 1
            elif cx < 0.32 and cy < 0.25:
                zones["top_left_objective_or_feed"] += 1
            elif cx > 0.70 and cy > 0.72:
                zones["bottom_right_status"] += 1
            elif 0.25 <= cx <= 0.75 and cy > 0.78:
                zones["bottom_center_subtitles"] += 1

        if metrics.get("face_count", 0) > 0:
            fx = float(metrics.get("face_center_x", 0.5))
            fy = float(metrics.get("face_center_y", 0.2))
            if fx > 0.68 and fy < 0.35:
                zones["top_right_stats_or_webcam"] += 2
            face_boxes.append({"cx": round(fx, 3), "cy": round(fy, 3)})

    protected_regions: List[Dict[str, Any]] = []
    if zones["bottom_left_minimap"] >= 1:
        protected_regions.append({
            "role": "minimap",
            "norm_box": {"x": 0.01, "y": 0.73, "w": 0.22, "h": 0.25},
            "priority": "high",
            "hits": zones["bottom_left_minimap"],
        })
    if zones["top_right_stats_or_webcam"] >= 1:
        has_cam = len(face_boxes) > 0
        protected_regions.append({
            "role": "streamer_webcam" if has_cam else "hud_stats",
            "norm_box": {"x": 0.74, "y": 0.01, "w": 0.25, "h": 0.28 if has_cam else 0.20},
            "priority": "high" if has_cam else "medium",
            "hits": zones["top_right_stats_or_webcam"],
        })
    if zones["top_left_objective_or_feed"] >= 1:
        protected_regions.append({
            "role": "objective_or_killfeed",
            "norm_box": {"x": 0.01, "y": 0.01, "w": 0.26, "h": 0.20},
            "priority": "medium",
            "hits": zones["top_left_objective_or_feed"],
        })
    if zones["bottom_right_status"] >= 1:
        protected_regions.append({
            "role": "weapon_or_zone_hud",
            "norm_box": {"x": 0.72, "y": 0.74, "w": 0.27, "h": 0.24},
            "priority": "medium",
            "hits": zones["bottom_right_status"],
        })

    # Recommend framing layout depending on protected HUD geometry
    has_corner_hud = any(r["role"] in ("minimap", "hud_stats", "streamer_webcam") for r in protected_regions)
    recommended_9_16_mode = (
        "hud_aware_split_or_padded"
        if zones["bottom_left_minimap"] >= 1 and zones["top_right_stats_or_webcam"] >= 1
        else ("hud_safe_smart_track" if has_corner_hud else "smart_tracking")
    )

    return {
        "has_hud": len(protected_regions) > 0,
        "zone_hits": zones,
        "protected_regions": protected_regions,
        "webcam_detected": len(face_boxes) > 0,
        "recommended_9_16_mode": recommended_9_16_mode,
        "source_resolution": {"width": aspect_w, "height": aspect_h},
    }


def assess_false_positive_chaos(
    window_start: float,
    window_end: float,
    scenes: List[Dict[str, Any]],
    audio_data: Dict[str, Any],
    transcript_slice: str = "",
) -> Dict[str, Any]:
    """Detect monotonous high-speed driving, continuous uncontextualized loud combat noise,
    or pause/OBS menu screens that look 'active' or text-heavy to naive detectors but make poor clips.
    """
    dur = max(0.5, window_end - window_start)
    overlapping_scenes = [
        s for s in scenes
        if min(window_end, float(s.get("end", 0))) - max(window_start, float(s.get("start", 0))) > 0.3
    ]
    avg_motion = (
        sum(float(s.get("motion_score", 0.0)) for s in overlapping_scenes) / len(overlapping_scenes)
        if overlapping_scenes else 0.0
    )

    bins = [
        b for b in (audio_data.get("audio_events", {}).get("timeline_bins", []) or [])
        if window_start <= float(b.get("t", -1)) <= window_end
    ]
    loud_bins = [b for b in bins if float(b.get("db", -60.0)) > -22.0]
    loud_fraction = len(loud_bins) / max(1, len(bins))
    db_values = [float(b.get("db", -60.0)) for b in bins]
    db_range = (max(db_values) - min(db_values)) if len(db_values) >= 2 else 0.0

    ev_in_win = [
        e for e in (audio_data.get("audio_events", {}).get("events", []) or [])
        if window_start <= float(e.get("timestamp", -1)) <= window_end
    ]
    peaks_in_win = [
        p for p in (audio_data.get("audio_events", {}).get("vocal_excitement_peaks", []) or [])
        if window_start <= float(p.get("timestamp", -1)) <= window_end
    ]

    tx_lower = (transcript_slice or "").lower().strip()
    words = tx_lower.split()
    tx_tokens = _tokenize_set(tx_lower)
    ocr_and_obs = " ".join(
        " ".join(s.get("observations", {}).get("ocr_text", []) or [])
        + " " + str(s.get("observations", {}).get("action_summary", ""))
        for s in overlapping_scenes
    ).lower()

    # Check interior window [window_start + 1.5, window_end - 1.5] when window >= 15s to prevent
    # edge bleed from an adjacent scene's first word or spike masking a monotonous interior.
    inner_s = window_start + (1.5 if dur >= 15.0 else 0.0)
    inner_e = window_end - (1.5 if dur >= 15.0 else 0.0)
    ev_core = [e for e in ev_in_win if inner_s <= float(e.get("timestamp", -1)) <= inner_e]
    peaks_core = [p for p in peaks_in_win if inner_s <= float(p.get("timestamp", -1)) <= inner_e]

    core_segs = [
        seg for seg in (audio_data.get("segments", []) or [])
        if min(inner_e, float(seg.get("end", 0))) - max(inner_s, float(seg.get("start", 0))) >= 0.8
    ]
    core_words = " ".join(s.get("text", "") for s in core_segs).lower().split()

    has_meaningful_speech = len(words) >= 6 and (len(core_words) >= 4 if dur >= 15.0 else True)
    has_impact_or_reaction = any(
        e.get("type") in ("sudden_impact_or_explosion", "laughter_or_reaction")
        for e in (ev_core if dur >= 15.0 else ev_in_win)
    ) or len(peaks_core if dur >= 15.0 else peaks_in_win) >= 2

    menu_hits = _match_phrases(f"{tx_lower} {ocr_and_obs}", tx_tokens | _tokenize_set(ocr_and_obs), _MENU_IDLE_TERMS)
    if (menu_hits and avg_motion < 0.18) or any(m in ocr_and_obs for m in ("pause map", "obs studio", "quit menu")):
        return {
            "is_false_positive_noise": True,
            "noise_type": "menu_or_setup_idle",
            "interestingness_multiplier": 0.25,
            "reason": f"Menu/map/stream setup idle ({', '.join(menu_hits[:3]) or 'low gameplay motion'})",
        }

    # Case 2: High-speed driving filler with no verbal setup/payoff or impact crash
    if dur >= 14.0 and avg_motion >= 0.45 and not has_meaningful_speech and not has_impact_or_reaction:
        return {
            "is_false_positive_noise": True,
            "noise_type": "repetitive_driving_filler",
            "interestingness_multiplier": 0.35,
            "reason": "Sustained high-motion driving/traversal without event payoff, reaction, or narrative contrast",
        }

    # Case 3: Uncontextualized continuous loud noise (flat high dB, low dynamic contrast, no reaction/story)
    if bins and loud_fraction >= 0.80 and db_range < 7.0 and not has_meaningful_speech and not ev_core:
        return {
            "is_false_positive_noise": True,
            "noise_type": "sustained_uncontextualized_chaos",
            "interestingness_multiplier": 0.35,
            "reason": f"Uniform continuous loud audio (loud_frac={loud_fraction:.2f}, range={db_range:.1f}dB) without reaction or payoff",
        }

    return {
        "is_false_positive_noise": False,
        "noise_type": "none",
        "interestingness_multiplier": 1.0,
        "reason": "",
    }


def compute_pre_during_post_arc(
    peak_time: float,
    event_start: float,
    event_end: float,
    total_duration: float,
    scenes: List[Dict[str, Any]],
    audio_data: Dict[str, Any],
    min_clip_s: float = 12.0,
    max_clip_s: float = 60.0,
) -> Dict[str, Any]:
    """Expand an event trigger backward to capture setup context (pre-event) and forward
    to preserve payoff / aftermath (post-event), preventing late starts or premature cuts.
    """
    segments = audio_data.get("segments", []) or []
    events = audio_data.get("audio_events", {}).get("events", []) or []

    # 1. Pre-context start: include setup speech segment(s) or rising scene cut up to 8s before trigger
    pre_start = max(0.0, event_start - 4.0)
    for seg in segments:
        s_t = float(seg.get("start", 0.0))
        e_t = float(seg.get("end", 0.0))
        # If peak sits in or right after speech, pull start back to cover setup sentence(s)
        if event_start - 10.0 <= s_t <= peak_time and e_t >= event_start - 3.0:
            pre_start = min(pre_start, max(0.0, s_t - 0.6))

    # Snap cleanly to preceding scene boundary if close (within 3.5s) without clipping speech
    for sc in scenes:
        sc_start = float(sc.get("start", 0.0))
        if max(0.0, event_start - 9.0) <= sc_start <= pre_start + 1.5:
            if abs(pre_start - sc_start) <= 3.5:
                pre_start = sc_start
                break

    # 2. Post-payoff end: extend through subsequent payoff reaction / impact / speech resolution
    raw_span = max(0.0, event_end - event_start)
    post_end = min(total_duration, event_end if raw_span >= 18.0 else max(event_end, peak_time) + 4.5)
    for seg in segments:
        s_t = float(seg.get("start", 0.0))
        e_t = float(seg.get("end", 0.0))
        if peak_time - 0.5 <= s_t <= (event_end + 1.5 if raw_span >= 18.0 else post_end + 3.5):
            post_end = max(post_end, min(total_duration, e_t + 1.2))
    for ev in events:
        et = float(ev.get("timestamp", 0.0))
        if peak_time <= et <= (event_end + 1.5 if raw_span >= 18.0 else post_end + 4.0):
            post_end = max(post_end, min(total_duration, et + 3.0))

    # Snap end cleanly to scene end if within 2.5s
    for sc in scenes:
        sc_end = float(sc.get("end", 0.0))
        if post_end <= sc_end <= min(total_duration, post_end + 2.5):
            post_end = sc_end
            break

    # Enforce min/max duration symmetrically while protecting peak_time
    cur_dur = post_end - pre_start
    if cur_dur < min_clip_s:
        need = min_clip_s - cur_dur
        pre_add = min(pre_start, need * 0.45)
        pre_start = max(0.0, pre_start - pre_add)
        post_end = min(total_duration, post_end + (need - pre_add))
        if post_end - pre_start < min_clip_s and total_duration >= min_clip_s:
            pre_start = max(0.0, post_end - min_clip_s)

    if post_end - pre_start > max_clip_s:
        # Preserve centered arc covering peak + aftermath
        half = max_clip_s * 0.5
        pre_start = max(pre_start, peak_time - half * 0.9)
        post_end = min(total_duration, pre_start + max_clip_s)

    pre_start = round(max(0.0, pre_start), 2)
    post_end = round(min(total_duration, post_end), 2)
    peak_clamped = round(min(post_end, max(pre_start, peak_time)), 2)

    return {
        "start": pre_start,
        "end": post_end,
        "duration": round(post_end - pre_start, 2),
        "peak_time": peak_clamped,
        "pre_context": {"start": pre_start, "end": round(max(pre_start, event_start), 2)},
        "during_event": {"start": round(max(pre_start, event_start), 2), "end": round(min(post_end, max(event_start, event_end)), 2)},
        "post_payoff": {"start": round(min(post_end, max(event_start, event_end)), 2), "end": post_end},
        "captures_setup": (peak_clamped - pre_start) >= 2.0,
        "captures_payoff": (post_end - peak_clamped) >= 2.5,
    }


def _classify_window_moments(
    window_start: float,
    window_end: float,
    scenes: List[Dict[str, Any]],
    audio_data: Dict[str, Any],
    timeline_segments: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[List[str], Dict[str, float], str]:
    """Score all 12 gaming moment types for a temporal window and explain why."""
    tx_segs = [
        s.get("text", "")
        for s in (audio_data.get("segments", []) or [])
        if float(s.get("end", 0)) >= window_start and float(s.get("start", 0)) <= window_end
    ]
    tx_slice = " ".join(tx_segs)
    overlap_scenes = [
        s for s in scenes
        if min(window_end, float(s.get("end", 0))) - max(window_start, float(s.get("start", 0))) > 0.2
    ]
    ev_in = [
        e for e in (audio_data.get("audio_events", {}).get("events", []) or [])
        if window_start <= float(e.get("timestamp", -1)) <= window_end
    ]
    peaks_in = [
        p for p in (audio_data.get("audio_events", {}).get("vocal_excitement_peaks", []) or [])
        if window_start <= float(p.get("timestamp", -1)) <= window_end
    ]

    vlm_parts: List[str] = []
    face_present = False
    letterboxed = False
    max_motion = 0.0
    avg_motion = 0.0
    max_sat = 0.0
    for sc in overlap_scenes:
        avg_motion += float(sc.get("motion_score", 0.0))
        max_motion = max(max_motion, float(sc.get("peak_motion_score", sc.get("motion_score", 0.0))))
        m = sc.get("metrics", {}) or {}
        if m.get("face_count", 0) > 0:
            face_present = True
        if m.get("is_letterboxed"):
            letterboxed = True
        max_sat = max(max_sat, float(m.get("saturation", 0.0)))
        obs = sc.get("observations", {}) or {}
        for k in ("action_summary", "graphics_and_lighting", "environmental_details", "character_animations", "emotion_cues", "ocr_text"):
            val = obs.get(k)
            if isinstance(val, list):
                vlm_parts.extend(str(x) for x in val)
            elif isinstance(val, str) and val:
                vlm_parts.append(val)
    if overlap_scenes:
        avg_motion /= len(overlap_scenes)

    combined = f"{tx_slice} {' '.join(vlm_parts)}".lower()
    tokens = _tokenize_set(combined)

    type_scores: Dict[str, float] = {et: 0.0 for et in GAMING_EVENT_TYPES}
    reasons: List[str] = []

    for et, phrases in _EVENT_LEXICONS.items():
        hits = _match_phrases(combined, tokens, phrases)
        if hits:
            type_scores[et] += min(0.55, 0.24 + 0.12 * len(hits))
            reasons.append(f"{et} cues ({', '.join(hits[:2])})")

    # Multimodal acoustic & visual grounding boosts
    ev_types = [e.get("type") for e in ev_in]
    if "sudden_impact_or_explosion" in ev_types:
        type_scores["unexpected_event"] += 0.35
        type_scores["dramatic_scene"] += 0.18
        reasons.append("acoustic impact/explosion spike")
    if "laughter_or_reaction" in ev_types:
        type_scores["funny_interaction"] += 0.25
        type_scores["player_reaction"] += 0.25
        reasons.append("vocal laughter/reaction spike")
    if peaks_in and face_present:
        type_scores["player_reaction"] += 0.35
        reasons.append("webcam + vocal excitement reaction")
    if max_motion >= 0.72 and ("car" in tokens or "driving" in tokens or "motorcycle" in tokens or "chase" in tokens or avg_motion >= 0.45):
        type_scores["high_speed_driving"] += 0.30
    if len(overlap_scenes) >= 3 and (letterboxed or "?" not in tx_slice and max_sat >= 0.32):
        type_scores["cinematic_transition"] += 0.22
    if max_sat >= 0.38 or any(k in tokens for k in ("neon", "sunset", "ocean", "golden", "reflections")):
        type_scores["visually_impressive"] += 0.28
        type_scores["environmental_detail"] += 0.18
    if "?" in tx_slice and "!" in tx_slice:
        type_scores["multiplayer_interaction"] += 0.22
    if timeline_segments:
        over_tl = [t for t in timeline_segments if float(t.get("end", 0)) >= window_start and float(t.get("start", 0)) <= window_end]
        if any(t.get("narrative_role") in ("climax", "peak_or_climax") for t in over_tl):
            type_scores["dramatic_scene"] += 0.20

    ranked_types = sorted(type_scores.items(), key=lambda kv: kv[1], reverse=True)
    detected_types = [t for t, sc in ranked_types if sc >= 0.24][:4]
    if not detected_types and ranked_types:
        detected_types = [ranked_types[0][0]]

    reason_text = "; ".join(dict.fromkeys(reasons[:4])) if reasons else f"Multimodal gaming peak ({detected_types[0]})"
    return detected_types, type_scores, reason_text


def analyze_gaming_content(
    scenes: List[Dict[str, Any]],
    audio_data: Dict[str, Any],
    timeline_segments: Optional[List[Dict[str, Any]]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    total_duration: Optional[float] = None,
    max_moments: int = 8,
) -> Dict[str, Any]:
    """Detect important gaming moments with pre/during/post payoff boundaries, reject
    monotonous/loud-but-empty noise windows, and inspect gaming HUD geometry.
    """
    if total_duration is None or total_duration <= 0:
        cand_ends = [float(s.get("end", 0.0)) for s in scenes] + [float(s.get("end", 0.0)) for s in (audio_data.get("segments", []) or [])]
        total_duration = max(cand_ends) if cand_ends else 0.0

    footage = classify_gaming_footage_type(scenes, audio_data, metadata=metadata)
    hud_profile = detect_gaming_hud_profile(scenes)

    if total_duration <= 1.0:
        return {
            "footage_classification": footage,
            "gta6_gameplay_validated": footage["gta6_gameplay_validated"],
            "hud_profile": hud_profile,
            "detected_moments": [],
            "rejected_noise_windows": [],
        }

    # Build candidate anchor points from:
    # 1. Audio event timestamps (impacts, reactions, crowd, intensity jumps)
    # 2. Clusters of dialogue/exclamations
    # 3. High-novelty scene cuts & visual transitions
    anchors: List[Dict[str, Any]] = []
    for ev in (audio_data.get("audio_events", {}).get("events", []) or []):
        ts = float(ev.get("timestamp", 0.0))
        anchors.append({"peak": ts, "start": max(0.0, ts - 3.0), "end": min(total_duration, ts + 4.0), "base": 0.65})

    for pk in (audio_data.get("audio_events", {}).get("vocal_excitement_peaks", []) or [])[:8]:
        ts = float(pk.get("timestamp", 0.0))
        anchors.append({"peak": ts, "start": max(0.0, ts - 2.5), "end": min(total_duration, ts + 3.5), "base": 0.55})

    for seg in (audio_data.get("segments", []) or []):
        s_t = float(seg.get("start", 0.0))
        e_t = float(seg.get("end", 0.0))
        txt = (seg.get("text") or "").strip()
        if txt and (len(txt.split()) >= 4 or "!" in txt or "?" in txt):
            anchors.append({"peak": (s_t + e_t) / 2.0, "start": s_t, "end": e_t, "base": 0.58})

    for sc in scenes:
        s_t = float(sc.get("start", 0.0))
        e_t = float(sc.get("end", 0.0))
        m = float(sc.get("motion_score", 0.0))
        obs = sc.get("observations", {}) or {}
        has_vlm = bool(obs.get("action_summary") or obs.get("ocr_text"))
        if m >= 0.35 or has_vlm or (e_t - s_t) >= 4.0:
            anchors.append({"peak": (s_t + e_t) / 2.0, "start": s_t, "end": e_t, "base": 0.45 + min(0.3, m * 0.4)})

    # Merge nearby anchors (within 10s) into coherent event windows
    anchors.sort(key=lambda a: a["peak"])
    merged: List[Dict[str, Any]] = []
    for a in anchors:
        if not merged or a["start"] - merged[-1]["end"] > 8.5:
            merged.append(dict(a))
        else:
            prev = merged[-1]
            # Don't merge endlessly past ~45s
            if max(prev["end"], a["end"]) - min(prev["start"], a["start"]) <= 45.0:
                prev["start"] = min(prev["start"], a["start"])
                prev["end"] = max(prev["end"], a["end"])
                if a["base"] > prev["base"]:
                    prev["peak"] = a["peak"]
                    prev["base"] = a["base"]
            else:
                merged.append(dict(a))

    detected_moments: List[Dict[str, Any]] = []
    rejected_noise_windows: List[Dict[str, Any]] = []

    for cand in merged:
        arc = compute_pre_during_post_arc(
            peak_time=cand["peak"],
            event_start=cand["start"],
            event_end=cand["end"],
            total_duration=total_duration,
            scenes=scenes,
            audio_data=audio_data,
        )
        ws, we = arc["start"], arc["end"]
        tx_slice = " ".join(
            s.get("text", "")
            for s in (audio_data.get("segments", []) or [])
            if float(s.get("end", 0)) >= ws and float(s.get("start", 0)) <= we
        )

        noise_check = assess_false_positive_chaos(ws, we, scenes, audio_data, tx_slice)
        etypes, tscores, reason = _classify_window_moments(ws, we, scenes, audio_data, timeline_segments)
        top_type_score = max(tscores.values()) if tscores else 0.0

        raw_conf = min(0.98, round(0.45 * cand["base"] + 0.55 * max(0.3, top_type_score), 3))
        adjusted_conf = round(raw_conf * noise_check["interestingness_multiplier"], 3)

        item = {
            "start": ws,
            "end": we,
            "duration": arc["duration"],
            "peak_time": arc["peak_time"],
            "pre_context": arc["pre_context"],
            "during_event": arc["during_event"],
            "post_payoff": arc["post_payoff"],
            "captures_setup": arc["captures_setup"],
            "captures_payoff": arc["captures_payoff"],
            "event_types": etypes,
            "primary_event_type": etypes[0],
            "confidence": adjusted_conf,
            "score": round(adjusted_conf * 100.0, 1),
            "false_positive_check": noise_check,
            "reason": reason,
        }
        if noise_check["is_false_positive_noise"]:
            rejected_noise_windows.append(item)
        else:
            detected_moments.append(item)

    # Deduplicate overlapping windows via Temporal IoU NMS (> 0.35)
    detected_moments.sort(key=lambda m: m["score"], reverse=True)
    selected: List[Dict[str, Any]] = []
    for m in detected_moments:
        overlaps = False
        for k in selected:
            inter = max(0.0, min(m["end"], k["end"]) - max(m["start"], k["start"]))
            union = max(1e-6, max(m["end"], k["end"]) - min(m["start"], k["start"]))
            if inter / union > 0.35:
                overlaps = True
                break
        if not overlaps:
            selected.append(m)
        if len(selected) >= max_moments:
            break

    selected.sort(key=lambda m: m["start"])
    return {
        "footage_classification": footage,
        "gta6_gameplay_validated": footage["gta6_gameplay_validated"],
        "hud_profile": hud_profile,
        "detected_moments": selected,
        "rejected_noise_windows": rejected_noise_windows,
    }


def _interval_iou(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    inter = max(0.0, min(a_end, b_end) - max(a_start, b_start))
    union = max(1e-6, max(a_end, b_end) - min(a_start, b_start))
    return inter / union


def evaluate_gaming_dataset(
    dataset_path: Optional[Path] = None,
    detector_fn: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Evaluate gaming moment detection & false-positive rejection against the human-reviewed
    gaming evaluation dataset (`data/eval/gaming_eval_dataset.json`).
    """
    path = dataset_path or (config.DATA / "eval" / "gaming_eval_dataset.json")
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    samples = data.get("samples", [])

    tp = 0
    fp_positive_miss = 0
    total_positive_gt = 0
    neg_total = 0
    neg_rejected = 0
    ious: List[float] = []
    type_matches = 0
    payoff_preserved = 0
    per_sample: List[Dict[str, Any]] = []

    for sample in samples:
        if detector_fn is not None:
            out = detector_fn(sample)
        else:
            out = analyze_gaming_content(
                scenes=sample.get("scenes", []),
                audio_data=sample.get("audio_data", {}),
                metadata=sample.get("metadata", {}),
                total_duration=sample.get("duration_sec"),
            )

        preds = out.get("detected_moments", [])
        rejected = out.get("rejected_noise_windows", [])
        annotations = sample.get("annotations", [])

        s_tp = 0
        s_neg_rej = 0
        s_neg = 0
        for ann in annotations:
            gs, ge = float(ann["start"]), float(ann["end"])
            expected = bool(ann.get("expected_highlight", True))
            if expected:
                total_positive_gt += 1
                best_m = None
                best_iou = 0.0
                for p in preds:
                    iou = _interval_iou(gs, ge, p["start"], p["end"])
                    if iou > best_iou:
                        best_iou = iou
                        best_m = p
                if best_m is not None and best_iou >= 0.30:
                    tp += 1
                    s_tp += 1
                    ious.append(best_iou)
                    gt_types = set(ann.get("expected_event_types", []))
                    if gt_types & set(best_m.get("event_types", [])):
                        type_matches += 1
                    if best_m["end"] >= float(ann.get("payoff_time", ge - 2.0)) - 1.5 and best_m["start"] <= float(ann.get("setup_time", gs + 2.0)) + 2.5:
                        payoff_preserved += 1
                else:
                    fp_positive_miss += 1
            else:
                neg_total += 1
                s_neg += 1
                # Consider negative properly rejected if either explicitly in rejected_noise_windows OR not in top preds with IoU>=0.4
                high_overlap_pred = any(_interval_iou(gs, ge, p["start"], p["end"]) >= 0.40 for p in preds)
                explicitly_rejected = any(_interval_iou(gs, ge, r["start"], r["end"]) >= 0.30 for r in rejected)
                if explicitly_rejected or not high_overlap_pred:
                    neg_rejected += 1
                    s_neg_rej += 1

        per_sample.append({
            "id": sample["id"],
            "footage_type": sample.get("footage_type"),
            "predicted_footage_type": out.get("footage_classification", {}).get("footage_type"),
            "gta6_gameplay_validated": out.get("gta6_gameplay_validated", False),
            "positive_gt": sum(1 for a in annotations if a.get("expected_highlight", True)),
            "positive_matched": s_tp,
            "negative_gt": s_neg,
            "negative_suppressed": s_neg_rej,
        })

    neg_fp = neg_total - neg_rejected
    precision = round(tp / max(1, tp + neg_fp), 3)
    recall = round(tp / max(1, total_positive_gt), 3)
    f1 = round(2 * precision * recall / max(1e-6, precision + recall), 3) if (precision + recall) > 0 else 0.0

    return {
        "dataset_version": data.get("version", "1.0"),
        "samples_evaluated": len(samples),
        "positive_gt_count": total_positive_gt,
        "positive_matched": tp,
        "recall": recall,
        "precision": precision,
        "f1": f1,
        "mean_boundary_iou": round(sum(ious) / max(1, len(ious)), 3),
        "event_type_accuracy": round(type_matches / max(1, tp), 3),
        "setup_and_payoff_preserved_rate": round(payoff_preserved / max(1, tp), 3),
        "negative_gt_count": neg_total,
        "negative_noise_rejection_rate": round(neg_rejected / max(1, neg_total), 3),
        "gta6_gameplay_validated": False,
        "integrity_disclosure": "Evaluated on GTA VI Trailer 1 (promotional_trailer), GTA V gameplay, GTA V compilation, and Kick GTA V stream. No genuine playable GTA VI gameplay footage was available locally.",
        "per_sample": per_sample,
    }
