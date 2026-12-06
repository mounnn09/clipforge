"""Multimodal Content Understanding Engine (Phase 2).

Combines 8 intelligence signals into a unified temporal representation:
1. Visual understanding (scene metrics + VLM scene observations)
2. Audio event detection (spectral energy, impacts, laughter/reactions, crowd, music vs speech)
3. Speech recognition (Whisper multilingual ASR, WPM, language detection)
4. Scene segmentation (shot cuts aligned with speech/event boundaries)
5. OCR (CV text-region layout + VLM on-screen text/HUD/chyron/slide extraction)
6. Emotion & reaction detection (vocal spikes, reaction lexicons EN+HI, visual expression cues)
7. Temporal context understanding (narrative phase & cross-segment topic continuity)
8. Semantic importance detection (multi-modal saliency + optional LLM semantic synthesis)

Automatically classifies videos into 10 categories with category-specific clipping strategies:
- gaming
- podcasts
- interviews
- educational
- vlogs
- sports
- entertainment
- business
- cinematic
- news_and_commentary
"""
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import ai_local, audio, vision

log = logging.getLogger("clipforge.understanding")

CATEGORIES = [
    "gaming",
    "podcasts",
    "interviews",
    "educational",
    "vlogs",
    "sports",
    "entertainment",
    "business",
    "cinematic",
    "news_and_commentary",
]

CATEGORY_STRATEGIES: Dict[str, Dict[str, Any]] = {
    "gaming": {
        "category": "gaming",
        "display_name": "Gaming",
        "duration_range": {"min_s": 12.0, "target_s": 28.0, "max_s": 55.0},
        "preferred_bucket": "standard",
        "subtitle_preset": "gaming",
        "editing_preset": "fast_paced",
        "reframing_strategy": "hud_aware_gaming",
        "audio_strategy": "preserve_original_with_optional_commentary",
        "boundary_rule": "buildup_to_payoff",
        "allow_silence_subtitles": False,
        "description": "Prioritizes unexpected moments, funny/chaotic interactions, mechanical skill, dramatic sequences, and reaction payoffs while protecting HUD/minimap.",
        "ranking_weights": {
            "opening_hook": 0.14, "visual_interest": 0.14, "narrative_completeness": 0.12,
            "emotional_engagement": 0.14, "contextual_relevance": 0.12, "originality": 0.08,
            "audio_clarity": 0.06, "retention_potential": 0.08, "standalone_comprehensibility": 0.06,
            "editing_quality": 0.06,
        },
    },
    "podcasts": {
        "category": "podcasts",
        "display_name": "Podcasts",
        "duration_range": {"min_s": 25.0, "target_s": 45.0, "max_s": 90.0},
        "preferred_bucket": "story",
        "subtitle_preset": "podcasts",
        "editing_preset": "minimal_professional",
        "reframing_strategy": "face_tracking",
        "audio_strategy": "preserve_original_speech",
        "boundary_rule": "complete_argument_or_anecdote",
        "allow_silence_subtitles": False,
        "description": "Selects complete self-contained insights, debates, or funny stories with clear speaker framing and zero mid-sentence cuts.",
        "ranking_weights": {
            "opening_hook": 0.12, "visual_interest": 0.06, "narrative_completeness": 0.16,
            "emotional_engagement": 0.11, "contextual_relevance": 0.12, "originality": 0.10,
            "audio_clarity": 0.12, "retention_potential": 0.08, "standalone_comprehensibility": 0.09,
            "editing_quality": 0.04,
        },
    },
    "interviews": {
        "category": "interviews",
        "display_name": "Interviews",
        "duration_range": {"min_s": 20.0, "target_s": 40.0, "max_s": 85.0},
        "preferred_bucket": "standard",
        "subtitle_preset": "podcasts",
        "editing_preset": "minimal_professional",
        "reframing_strategy": "face_tracking",
        "audio_strategy": "preserve_original_speech",
        "boundary_rule": "qa_pair_complete",
        "allow_silence_subtitles": False,
        "description": "Preserves question-and-answer arcs, candid admissions, and emotional speaker reactions.",
        "ranking_weights": {
            "opening_hook": 0.12, "visual_interest": 0.07, "narrative_completeness": 0.16,
            "emotional_engagement": 0.12, "contextual_relevance": 0.11, "originality": 0.10,
            "audio_clarity": 0.11, "retention_potential": 0.08, "standalone_comprehensibility": 0.09,
            "editing_quality": 0.04,
        },
    },
    "educational": {
        "category": "educational",
        "display_name": "Educational Content",
        "duration_range": {"min_s": 20.0, "target_s": 42.0, "max_s": 90.0},
        "preferred_bucket": "standard",
        "subtitle_preset": "educational",
        "editing_preset": "graphics_analysis",
        "reframing_strategy": "slide_and_speaker_aware",
        "audio_strategy": "preserve_original_speech",
        "boundary_rule": "concept_explanation_complete",
        "allow_silence_subtitles": False,
        "description": "Isolates self-contained explanations, key takeaways, visual demonstrations, and slide/code walkthroughs.",
        "ranking_weights": {
            "opening_hook": 0.11, "visual_interest": 0.09, "narrative_completeness": 0.16,
            "emotional_engagement": 0.05, "contextual_relevance": 0.13, "originality": 0.09,
            "audio_clarity": 0.12, "retention_potential": 0.08, "standalone_comprehensibility": 0.12,
            "editing_quality": 0.05,
        },
    },
    "vlogs": {
        "category": "vlogs",
        "display_name": "Vlogs",
        "duration_range": {"min_s": 15.0, "target_s": 32.0, "max_s": 60.0},
        "preferred_bucket": "standard",
        "subtitle_preset": "high_energy",
        "editing_preset": "auto_director",
        "reframing_strategy": "face_tracking",
        "audio_strategy": "preserve_original_speech",
        "boundary_rule": "scene_and_reaction_arc",
        "allow_silence_subtitles": False,
        "description": "Focuses on authentic moments, surprises, travel/environmental reveals, and high-energy presenter reactions.",
        "ranking_weights": {
            "opening_hook": 0.13, "visual_interest": 0.13, "narrative_completeness": 0.12,
            "emotional_engagement": 0.14, "contextual_relevance": 0.10, "originality": 0.09,
            "audio_clarity": 0.08, "retention_potential": 0.09, "standalone_comprehensibility": 0.07,
            "editing_quality": 0.05,
        },
    },
    "sports": {
        "category": "sports",
        "display_name": "Sports",
        "duration_range": {"min_s": 10.0, "target_s": 22.0, "max_s": 45.0},
        "preferred_bucket": "micro",
        "subtitle_preset": "high_energy",
        "editing_preset": "fast_paced",
        "reframing_strategy": "motion_tracking",
        "audio_strategy": "preserve_original_with_crowd_mix",
        "boundary_rule": "play_setup_to_celebration",
        "allow_silence_subtitles": False,
        "description": "Captures play setup, peak athletic action, crowd roar/commentary spike, and replay payoff without cutting before celebration.",
        "ranking_weights": {
            "opening_hook": 0.13, "visual_interest": 0.15, "narrative_completeness": 0.13,
            "emotional_engagement": 0.14, "contextual_relevance": 0.11, "originality": 0.07,
            "audio_clarity": 0.06, "retention_potential": 0.09, "standalone_comprehensibility": 0.06,
            "editing_quality": 0.06,
        },
    },
    "entertainment": {
        "category": "entertainment",
        "display_name": "Entertainment",
        "duration_range": {"min_s": 12.0, "target_s": 28.0, "max_s": 55.0},
        "preferred_bucket": "standard",
        "subtitle_preset": "high_energy",
        "editing_preset": "fast_paced",
        "reframing_strategy": "face_tracking",
        "audio_strategy": "preserve_original_speech",
        "boundary_rule": "setup_to_punchline",
        "allow_silence_subtitles": False,
        "description": "Highlights comedic setups, punchlines, crowd reactions, and lively Just Chatting / variety moments.",
        "ranking_weights": {
            "opening_hook": 0.15, "visual_interest": 0.11, "narrative_completeness": 0.12,
            "emotional_engagement": 0.16, "contextual_relevance": 0.09, "originality": 0.09,
            "audio_clarity": 0.08, "retention_potential": 0.09, "standalone_comprehensibility": 0.06,
            "editing_quality": 0.05,
        },
    },
    "business": {
        "category": "business",
        "display_name": "Business",
        "duration_range": {"min_s": 20.0, "target_s": 40.0, "max_s": 75.0},
        "preferred_bucket": "standard",
        "subtitle_preset": "minimal_professional",
        "editing_preset": "minimal_professional",
        "reframing_strategy": "face_tracking",
        "audio_strategy": "preserve_original_speech",
        "boundary_rule": "thesis_evidence_takeaway",
        "allow_silence_subtitles": False,
        "description": "Extracts actionable frameworks, market insights, founder lessons, and crisp data-backed claims.",
        "ranking_weights": {
            "opening_hook": 0.13, "visual_interest": 0.06, "narrative_completeness": 0.15,
            "emotional_engagement": 0.07, "contextual_relevance": 0.13, "originality": 0.11,
            "audio_clarity": 0.13, "retention_potential": 0.08, "standalone_comprehensibility": 0.10,
            "editing_quality": 0.04,
        },
    },
    "cinematic": {
        "category": "cinematic",
        "display_name": "Cinematic Videos",
        "duration_range": {"min_s": 15.0, "target_s": 30.0, "max_s": 55.0},
        "preferred_bucket": "standard",
        "subtitle_preset": "cinematic",
        "editing_preset": "cinematic_breakdown",
        "reframing_strategy": "cinematic_preserve_composition",
        "audio_strategy": "preserve_original_or_subtle_narration",
        "boundary_rule": "shot_and_music_cadence",
        "allow_silence_subtitles": False,
        "description": "Preserves visual rhythm, widescreen composition, lighting transitions, and dramatic musical swells.",
        "ranking_weights": {
            "opening_hook": 0.12, "visual_interest": 0.19, "narrative_completeness": 0.11,
            "emotional_engagement": 0.12, "contextual_relevance": 0.09, "originality": 0.09,
            "audio_clarity": 0.07, "retention_potential": 0.08, "standalone_comprehensibility": 0.05,
            "editing_quality": 0.08,
        },
    },
    "news_and_commentary": {
        "category": "news_and_commentary",
        "display_name": "News and Commentary",
        "duration_range": {"min_s": 18.0, "target_s": 38.0, "max_s": 70.0},
        "preferred_bucket": "standard",
        "subtitle_preset": "minimal_professional",
        "editing_preset": "gaming_documentary",
        "reframing_strategy": "chyron_and_anchor_aware",
        "audio_strategy": "preserve_original_speech",
        "boundary_rule": "claim_and_analysis_complete",
        "allow_silence_subtitles": False,
        "description": "Focuses on key announcements, verified headlines, analyst commentary, and clear standalone context.",
        "ranking_weights": {
            "opening_hook": 0.13, "visual_interest": 0.07, "narrative_completeness": 0.15,
            "emotional_engagement": 0.08, "contextual_relevance": 0.14, "originality": 0.08,
            "audio_clarity": 0.12, "retention_potential": 0.07, "standalone_comprehensibility": 0.11,
            "editing_quality": 0.05,
        },
    },
}


def get_strategy_for_category(category: str) -> Dict[str, Any]:
    return CATEGORY_STRATEGIES.get(category, CATEGORY_STRATEGIES["entertainment"])


def _tokenize(text: str) -> set:
    return set(re.findall(r"\b[a-zA-Z0-9\u0900-\u097F]{2,}\b", (text or "").lower()))


def _has_any_phrase(text: str, tokens: set, phrases: tuple) -> bool:
    for p in phrases:
        if " " in p or "&" in p:
            if re.search(r"(?<!\w)" + re.escape(p) + r"(?!\w)", text):
                return True
        elif p in tokens:
            return True
    return False


def classify_video_category(
    scenes: List[Dict[str, Any]],
    audio_data: Dict[str, Any],
    metadata: Optional[Dict[str, Any]] = None,
    use_llm: bool = True,
    llm_model: str = "qwen3:4b",
) -> Dict[str, Any]:
    """Automatically classify video into one of the 10 target categories using multimodal signals
    (visual styles, OCR text/HUD/chyrons/slides, audio profile, transcript topics, and optional LLM refinement).
    """
    meta = metadata or {}
    meta_text = f"{meta.get('title', '')} {meta.get('channel', '')} {meta.get('uploader', '')} {' '.join(meta.get('categories', []) or [])}".lower()
    transcript = (audio_data.get("transcript") or "").lower()
    audio_events = audio_data.get("audio_events", {})
    speech_ratio = audio_data.get("dialogue_context", {}).get("speech_duration_ratio", 0.0)
    music_ratio = audio_events.get("music_ratio", 0.0)
    event_types = [e.get("type") for e in audio_events.get("events", [])]

    # Collect visual signals across scenes
    n_sc = max(1, len(scenes))
    face_scenes = sum(1 for s in scenes if s.get("metrics", {}).get("face_count", 0) > 0)
    large_face_scenes = sum(1 for s in scenes if s.get("metrics", {}).get("face_area_ratio", 0.0) >= 0.035)
    hud_corner_scenes = sum(1 for s in scenes if s.get("metrics", {}).get("ocr_layout", {}).get("has_hud_corners"))
    chyron_scenes = sum(1 for s in scenes if s.get("metrics", {}).get("ocr_layout", {}).get("has_chyron"))
    slide_scenes = sum(1 for s in scenes if s.get("metrics", {}).get("ocr_layout", {}).get("has_slide_layout"))
    letterbox_scenes = sum(1 for s in scenes if s.get("metrics", {}).get("is_letterboxed"))
    avg_motion = sum(s.get("motion_score", 0.1) for s in scenes) / n_sc
    avg_scene_dur = sum(s.get("duration", 5.0) for s in scenes) / n_sc

    vlm_styles: List[str] = []
    ocr_texts: List[str] = []
    detected_games: List[str] = []
    vlm_text_blob_parts: List[str] = []

    for s in scenes:
        obs = s.get("observations", {})
        if obs.get("visual_style"):
            vlm_styles.append(obs["visual_style"])
        ocr_texts.extend(obs.get("ocr_text", []) or [])
        g = str(obs.get("game_identification") or "none").strip()
        if g and g.lower() not in ("none", "unknown / unverified", "n/a"):
            detected_games.append(g)
        for k in ("environmental_details", "character_animations", "graphics_and_lighting", "action_summary"):
            val = obs.get(k)
            if isinstance(val, list):
                vlm_text_blob_parts.extend(str(x) for x in val)
            elif isinstance(val, str) and val:
                vlm_text_blob_parts.append(val)

    all_text = f"{meta_text} {transcript} {' '.join(ocr_texts).lower()} {' '.join(vlm_text_blob_parts).lower()}"
    all_tokens = _tokenize(all_text)

    scores: Dict[str, float] = {cat: 0.05 for cat in CATEGORIES}
    evidence: Dict[str, List[str]] = {cat: [] for cat in CATEGORIES}

    # 1. Gaming cues
    if detected_games:
        scores["gaming"] += 0.45
        evidence["gaming"].append(f"VLM identified video game: {', '.join(set(detected_games))}")
    if any(vs in ("gameplay", "webcam_and_gameplay") for vs in vlm_styles):
        scores["gaming"] += 0.35
        evidence["gaming"].append("VLM visual_style indicates gameplay capture")
    if hud_corner_scenes / n_sc >= 0.30:
        scores["gaming"] += 0.15
        evidence["gaming"].append("Corner HUD layout detected across scenes")
    if _has_any_phrase(all_text, all_tokens, ("gta", "gameplay", "walkthrough", "gaming", "xbox", "ps5", "pc game", "fps", "minecraft", "fortnite", "valorant", "rockstar", "streamer", "waypoint", "minimap", "los santos", "mission", "ammu-nation")):
        scores["gaming"] += 0.25
        evidence["gaming"].append("Gaming terminology in title/transcript/OCR")
    if "sudden_impact_or_explosion" in event_types:
        scores["gaming"] += 0.08

    # 2. Podcasts
    if any(vs == "studio_podcast" for vs in vlm_styles):
        scores["podcasts"] += 0.45
        evidence["podcasts"].append("Studio podcast visual framing detected")
    if _has_any_phrase(all_text, all_tokens, ("podcast", "episode", "spotify", "apple podcasts", "mic", "microphone", "headphones", "host")):
        scores["podcasts"] += 0.28
        evidence["podcasts"].append("Podcast studio/audio keywords detected")
    if speech_ratio >= 0.55 and large_face_scenes / n_sc >= 0.35 and avg_motion < 0.25:
        scores["podcasts"] += 0.20
        evidence["podcasts"].append("Sustained studio speech with steady face framing")

    # 3. Interviews
    if any(vs == "interview" for vs in vlm_styles):
        scores["interviews"] += 0.45
        evidence["interviews"].append("Multi-person interview framing detected")
    if _has_any_phrase(all_text, all_tokens, ("interview", "q&a", "question", "tell me about", "asked", "guest")):
        scores["interviews"] += 0.28
        evidence["interviews"].append("Interview/Q&A conversational markers")
    if speech_ratio >= 0.50 and face_scenes / n_sc >= 0.40 and "?" in transcript:
        scores["interviews"] += 0.18

    # 4. Educational
    if any(vs == "educational_slides" for vs in vlm_styles) or (slide_scenes / n_sc >= 0.25 and not detected_games):
        scores["educational"] += 0.42
        evidence["educational"].append("Presentation slides/diagrams detected")
    if _has_any_phrase(all_text, all_tokens, ("tutorial", "how to", "explained", "lesson", "lecture", "course", "science", "physics", "coding", "algorithm", "step by step", "whiteboard")):
        scores["educational"] += 0.30
        evidence["educational"].append("Educational terminology detected")

    # 5. Vlogs
    if any(vs == "vlog" for vs in vlm_styles):
        scores["vlogs"] += 0.40
        evidence["vlogs"].append("Handheld vlog aesthetic detected")
    if _has_any_phrase(all_text, all_tokens, ("vlog", "day in the life", "travel", "my day", "morning routine", "just chatting", "stream")):
        scores["vlogs"] += 0.25
        evidence["vlogs"].append("Vlog/personal stream keywords")
    if face_scenes / n_sc >= 0.35 and avg_motion >= 0.22 and speech_ratio >= 0.25 and not detected_games:
        scores["vlogs"] += 0.18

    # 6. Sports
    if any(vs == "sports_broadcast" for vs in vlm_styles):
        scores["sports"] += 0.48
        evidence["sports"].append("Sports broadcast framing detected")
    if _has_any_phrase(all_text, all_tokens, ("goal", "match", "tournament", "stadium", "score", "championship", "league", "athlete", "cricket", "football", "basketball", "f1", "racing")):
        scores["sports"] += 0.30
        evidence["sports"].append("Sports terms or scorebug cues detected")
    if "applause_or_crowd" in event_types and avg_motion > 0.25:
        scores["sports"] += 0.15

    # 7. Entertainment
    if any(vs == "stage_entertainment" for vs in vlm_styles):
        scores["entertainment"] += 0.38
        evidence["entertainment"].append("Stage/variety entertainment framing detected")
    if _has_any_phrase(all_text, all_tokens, ("comedy", "funny", "reaction", "prank", "challenge", "wtf", "meme", "laugh", "standup", "music video", "just chatting")):
        scores["entertainment"] += 0.26
        evidence["entertainment"].append("Entertainment/comedy/reaction cues")
    if "laughter_or_reaction" in event_types:
        scores["entertainment"] += 0.15
        evidence["entertainment"].append("Audio laughter/reaction spikes detected")

    # 8. Business
    if _has_any_phrase(all_text, all_tokens, ("startup", "revenue", "profit", "business", "marketing", "entrepreneur", "ceo", "investing", "finance", "saas", "valuation", "growth")):
        scores["business"] += 0.38
        evidence["business"].append("Business/finance terminology detected")
    if (slide_scenes > 0 or large_face_scenes > 0) and speech_ratio >= 0.45:
        scores["business"] += 0.10

    # 9. Cinematic
    if any(vs == "cinematic_film" for vs in vlm_styles):
        scores["cinematic"] += 0.42
        evidence["cinematic"].append("Cinematic visual style identified")
    if letterbox_scenes / n_sc >= 0.35:
        scores["cinematic"] += 0.25
        evidence["cinematic"].append("Widescreen cinematic letterboxing detected")
    if _has_any_phrase(all_text, all_tokens, ("trailer",)) and not detected_games:
        scores["cinematic"] += 0.22
    if avg_scene_dur < 4.5 and music_ratio >= 0.30 and speech_ratio < 0.35:
        scores["cinematic"] += 0.22
        evidence["cinematic"].append("Cinematic montage pacing with score/ambient bed")
    # Note: A cinematic game trailer (like GTA 6 Trailer 1) has both gaming and cinematic cues!
    if _has_any_phrase(meta_text, _tokenize(meta_text), ("trailer",)) and detected_games:
        scores["cinematic"] += 0.22
        evidence["cinematic"].append("Promotional game trailer combines gaming and cinematic elements")

    # 10. News & Commentary
    if any(vs == "news_broadcast" for vs in vlm_styles) or chyron_scenes / n_sc >= 0.30:
        scores["news_and_commentary"] += 0.42
        evidence["news_and_commentary"].append("News chyron/lower-third headline layout detected")
    if _has_any_phrase(all_text, all_tokens, ("breaking", "news", "report", "update", "commentary", "analysis", "politics", "economy", "headline", "announced")):
        scores["news_and_commentary"] += 0.28
        evidence["news_and_commentary"].append("News/commentary vocabulary detected")

    # Optional LLM semantic refinement in Genuine AI Mode
    llm_category = None
    if use_llm and ai_local.get_processing_mode() == ai_local.MODE_GENUINE_AI and ai_local.is_ollama_available():
        try:
            prompt = (
                f"Classify this video into ONE primary category from: {', '.join(CATEGORIES)}.\n"
                f"Title/Meta: {meta.get('title', 'unknown')}\n"
                f"Visual styles seen: {vlm_styles[:5]}\n"
                f"Detected games: {detected_games[:3]}\n"
                f"OCR snippets: {ocr_texts[:6]}\n"
                f"Transcript snippet: {audio_data.get('transcript', '')[:500]}\n"
                f"Return ONLY JSON: {{\"category\": \"<one_of_10>\", \"confidence\": 0.0, \"reason\": \"short sentence\"}}"
            )
            res = ai_local.run_llm_inference(
                prompt=prompt, model=llm_model, temperature=0.1, max_tokens=200,
                stage="category_classification", json_mode=True,
            )
            parsed = json.loads(res.get("text", "{}"))
            cand_cat = str(parsed.get("category", "")).strip().lower()
            if cand_cat in CATEGORIES:
                llm_category = cand_cat
                scores[cand_cat] += 0.30
                if parsed.get("reason"):
                    evidence[cand_cat].append(f"LLM semantic assessment: {parsed['reason']}")
        except Exception as ex:
            log.debug(f"LLM category refinement skipped: {ex}")

    ranked_cats = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    primary_cat, top_raw = ranked_cats[0]
    secondary_cat, sec_raw = ranked_cats[1]

    total_score = sum(scores.values()) or 1.0
    confidence = round(min(0.96, max(0.35, top_raw / max(0.6, total_score * 0.45))), 2)

    return {
        "category": primary_cat,
        "confidence": confidence,
        "secondary_category": secondary_cat,
        "llm_suggested_category": llm_category,
        "scores": {k: round(v, 3) for k, v in ranked_cats},
        "evidence": evidence[primary_cat] or ["Multimodal signal distribution"],
        "strategy": get_strategy_for_category(primary_cat),
    }


def analyze_multimodal_content(
    video_path: Path,
    progress_callback=None,
    language: Optional[str] = None,
    ai_mode: Optional[str] = None,
    vlm_model: Optional[str] = None,
    llm_model: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    max_vlm_samples: int = 5,
    unload_after: bool = True,
) -> Dict[str, Any]:
    """Run full Phase 2 multimodal understanding pipeline on a video:
    - Single PCM audio extraction -> spectral audio events + Whisper ASR + emotion/reaction cues
    - FFmpeg-accelerated scene detection -> frame metrics + face count + OCR layout + VLM analysis
    - Unified timeline fusion with temporal context (narrative role, topic continuity) and semantic importance
    - 10-category classification + clipping strategy selection
    """
    video_path = Path(video_path)
    if not video_path.exists():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    prev_mode = ai_local.get_processing_mode()
    if ai_mode in (ai_local.MODE_GENUINE_AI, ai_local.MODE_BASIC_HEURISTIC):
        ai_local.set_processing_mode(ai_mode)

    try:
        if progress_callback:
            progress_callback("Extracting audio & detecting visual scenes...", 10)

        samples = audio.extract_pcm_audio(video_path)
        audio_res = audio.transcribe_full(
            video_path,
            model_name="base.en",
            language=language,
            audio_samples=samples,
        )

        vision_res = vision.analyze_video_vision(
            video_path,
            progress_callback=progress_callback,
            vlm_model=vlm_model,
            max_vlm_samples=max_vlm_samples,
        )

        scenes = vision_res.get("scenes", [])
        segments = audio_res.get("segments", [])
        audio_events = audio_res.get("audio_events", {})
        reaction_cues = audio_res.get("emotion_cues", {}).get("reaction_cues", [])

        # Build unified multimodal timeline segments
        timeline_segments: List[Dict[str, Any]] = []
        prev_tokens: set = set()
        for idx, sc in enumerate(scenes):
            st, en = float(sc["start"]), float(sc["end"])
            dur = max(0.1, en - st)
            overlapping_segs = [s for s in segments if not (s["end"] <= st or s["start"] >= en)]
            seg_text = " ".join(s["text"] for s in overlapping_segs).strip()
            cur_tokens = _tokenize(seg_text)

            # Temporal topic continuity with preceding segment
            if prev_tokens and cur_tokens:
                overlap = len(prev_tokens & cur_tokens)
                union = len(prev_tokens | cur_tokens)
                topic_continuity = round(overlap / max(1, union), 3)
            else:
                topic_continuity = 0.0
            prev_tokens = cur_tokens or prev_tokens

            sc_events = [e for e in audio_events.get("events", []) if st <= e["timestamp"] <= en]
            sc_reactions = [r for r in reaction_cues if not (r["end"] <= st or r["start"] >= en)]
            emotion_score = max([r["intensity"] for r in sc_reactions], default=0.0)
            if sc.get("observations", {}).get("emotion_cues"):
                emo_words = " ".join(sc["observations"]["emotion_cues"]).lower()
                if any(w in emo_words for w in ("laugh", "shock", "excit", "dramat", "tense", "surpris")):
                    emotion_score = max(emotion_score, 0.7)

            # Determine temporal narrative role
            if idx == 0:
                arc_role = "opening_setup"
            elif emotion_score >= 0.65 or len(sc_events) >= 2 or sc.get("peak_motion_score", 0.0) >= 0.6:
                arc_role = "peak_or_climax"
            elif sc_reactions and not sc_events:
                arc_role = "reaction_payoff"
            elif len(seg_text.split()) >= 12:
                arc_role = "narrative_exposition"
            else:
                arc_role = "transition_or_broll"

            # Semantic importance score (0.0 to 1.0)
            info_density = min(1.0, len(cur_tokens) / 25.0)
            visual_salience = min(1.0, sc.get("motion_score", 0.1) * 0.6 + sc.get("metrics", {}).get("detail_complexity", 0.3) * 0.4)
            ocr_signal = 0.15 if sc.get("observations", {}).get("ocr_text") or sc.get("metrics", {}).get("ocr_layout", {}).get("region_count", 0) >= 2 else 0.0
            event_signal = min(1.0, len(sc_events) * 0.35)
            semantic_importance = round(
                min(1.0, 0.25 * info_density + 0.25 * emotion_score + 0.25 * visual_salience + 0.15 * event_signal + ocr_signal),
                3,
            )

            timeline_segments.append({
                "scene_idx": sc.get("scene_idx", idx + 1),
                "start": st,
                "end": en,
                "duration": round(dur, 2),
                "transcript": seg_text,
                "audio_events": sc_events,
                "motion_score": sc.get("motion_score", 0.1),
                "face_count": sc.get("metrics", {}).get("face_count", 0),
                "ocr_text": sc.get("observations", {}).get("ocr_text", []),
                "ocr_layout": sc.get("metrics", {}).get("ocr_layout", {}),
                "visual_summary": sc.get("observations", {}).get("action_summary", ""),
                "emotion_score": round(emotion_score, 2),
                "topic_continuity_prev": topic_continuity,
                "narrative_role": arc_role,
                "semantic_importance": semantic_importance,
            })

        cat_res = classify_video_category(
            scenes=scenes,
            audio_data=audio_res,
            metadata=metadata,
            use_llm=(ai_local.get_processing_mode() == ai_local.MODE_GENUINE_AI),
            llm_model=llm_model or "qwen3:4b",
        )

        gaming_analysis = None
        if cat_res["category"] == "gaming":
            from . import gaming
            gaming_analysis = gaming.analyze_gaming_content(
                scenes=scenes,
                audio_data=audio_res,
                timeline_segments=timeline_segments,
                metadata=metadata,
                total_duration=vision_res.get("duration", 0.0),
            )

        if unload_after:
            ai_local.unload_models_from_vram()

        return {
            "video_file": str(video_path),
            "duration": vision_res.get("duration", 0.0),
            "category": cat_res["category"],
            "category_confidence": cat_res["confidence"],
            "secondary_category": cat_res["secondary_category"],
            "category_scores": cat_res["scores"],
            "category_evidence": cat_res["evidence"],
            "strategy": cat_res["strategy"],
            "timeline_segments": timeline_segments,
            "gaming_analysis": gaming_analysis,
            "vision_analysis": vision_res,
            "audio_analysis": audio_res,
            "detected_language": audio_res.get("detected_language"),
            "emotion_summary": audio_res.get("emotion_cues", {}),
        }
    finally:
        ai_local.set_processing_mode(prev_mode)
