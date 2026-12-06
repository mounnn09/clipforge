"""Smart Clip Selection Engine (Phase 4).

Supports:
- 10 holistic ranking criteria:
  1. opening_hook
  2. visual_interest
  3. narrative_completeness
  4. emotional_engagement
  5. contextual_relevance
  6. originality
  7. audio_clarity
  8. retention_potential
  9. standalone_comprehensibility
  10. editing_quality
- Dynamic multi-scale clip duration buckets (Micro 10-20s, Standard 20-45s, Story 45-90s).
- Category-adaptive weight profiles from `understanding.CATEGORY_STRATEGIES`.
- Gaming payoff/setup awareness & false-positive suppression via `gaming.py`.
- Temporal IoU + semantic duplicate removal.
- Explicit explainable reasoning and non-virality disclaimer.
"""
import re
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from . import understanding

RANKING_DIMENSIONS: Tuple[str, ...] = (
    "opening_hook",
    "visual_interest",
    "narrative_completeness",
    "emotional_engagement",
    "contextual_relevance",
    "originality",
    "audio_clarity",
    "retention_potential",
    "standalone_comprehensibility",
    "editing_quality",
)

DURATION_BUCKETS: Dict[str, Tuple[float, float]] = {
    "micro": (10.0, 20.0),
    "standard": (20.0, 45.0),
    "story": (45.0, 90.0),
}

DEFAULT_WEIGHTS: Dict[str, float] = {
    "opening_hook": 0.14,
    "visual_interest": 0.12,
    "narrative_completeness": 0.13,
    "emotional_engagement": 0.11,
    "contextual_relevance": 0.10,
    "originality": 0.08,
    "audio_clarity": 0.08,
    "retention_potential": 0.10,
    "standalone_comprehensibility": 0.08,
    "editing_quality": 0.06,
}

# Maps legacy 6-key weight dicts into the canonical 10 criteria for backward compatibility
_LEGACY_KEY_MAP: Dict[str, Tuple[Tuple[str, float], ...]] = {
    "hook_potential": (("opening_hook", 1.0),),
    "visual_interest": (("visual_interest", 1.0),),
    "educational_value": (("contextual_relevance", 0.6), ("standalone_comprehensibility", 0.4)),
    "novelty": (("originality", 1.0),),
    "context_completeness": (("narrative_completeness", 0.7), ("standalone_comprehensibility", 0.3)),
    "technical_quality": (("audio_clarity", 0.5), ("editing_quality", 0.5)),
}

NON_VIRALITY_DISCLAIMER = (
    "Estimated clip selection quality index derived from multimodal signal analysis; "
    "scores reflect structural fit rather than guaranteed virality or future platform performance."
)


def classify_duration_bucket(duration: float) -> str:
    """Assign dynamic duration bucket: micro (10-20s), standard (20-45s), or story (45-90s)."""
    if duration < 20.0:
        return "micro"
    if duration <= 45.0:
        return "standard"
    return "story"


def get_adaptive_weights(
    category: Optional[str] = None,
    weights: Optional[Dict[str, float]] = None,
) -> Dict[str, float]:
    """Resolve normalized 10-dimension ranking weights adapted to video category + user overrides."""
    base = dict(DEFAULT_WEIGHTS)
    if category:
        strat = understanding.get_strategy_for_category(category)
        cat_w = strat.get("ranking_weights") or {}
        if cat_w:
            for k in RANKING_DIMENSIONS:
                if k in cat_w:
                    base[k] = float(cat_w[k])

    if weights is None:
        try:
            from . import feedback
            active_mdl = feedback.get_active_weights(category or "global")
            if active_mdl and isinstance(active_mdl.get("weights"), dict):
                weights = active_mdl["weights"]
        except Exception:
            pass

    if weights:
        # Handle canonical 10-dimension overrides and/or legacy 6-dimension overrides
        override_acc: Dict[str, float] = {}
        for k, v in weights.items():
            val = max(0.0, float(v))
            if k in RANKING_DIMENSIONS:
                override_acc[k] = val
            elif k in _LEGACY_KEY_MAP:
                for target_k, ratio in _LEGACY_KEY_MAP[k]:
                    override_acc[target_k] = override_acc.get(target_k, 0.0) + val * ratio
        for k, v in override_acc.items():
            base[k] = v

    total = sum(max(0.0, v) for v in base.values())
    if total <= 1e-6:
        return dict(DEFAULT_WEIGHTS)
    return {k: round(max(0.0, base.get(k, 0.0)) / total, 4) for k in RANKING_DIMENSIONS}


def calculate_temporal_iou(start1: float, end1: float, start2: float, end2: float) -> float:
    """Calculate temporal Intersection over Union between two time spans."""
    intersection = max(0.0, min(end1, end2) - max(start1, start2))
    union = max(end1, end2) - min(start1, start2)
    return intersection / union if union > 0 else 0.0


def _transcript_tokens(text: str) -> set:
    return set(re.findall(r"\b[a-zA-Z0-9\u0900-\u097F']{2,}\b", (text or "").lower()))


def _semantic_similarity(text_a: str, text_b: str) -> float:
    ta, tb = _transcript_tokens(text_a), _transcript_tokens(text_b)
    if len(ta) < 5 or len(tb) < 5:
        return 0.0
    return len(ta & tb) / max(1, len(ta | tb))


def score_candidate_window(
    start: float,
    end: float,
    scenes: List[Dict[str, Any]],
    audio_data: Dict[str, Any],
    weights: Optional[Dict[str, float]] = None,
    previous_windows: Optional[List[Dict[str, Any]]] = None,
    category: Optional[str] = None,
    gaming_analysis: Optional[Dict[str, Any]] = None,
    timeline_segments: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Score a candidate clip window across all 10 criteria (0 to 100) with category adaptation."""
    w = get_adaptive_weights(category=category, weights=weights)
    strategy = understanding.get_strategy_for_category(category) if category else None

    dur = max(0.5, end - start)
    bucket = classify_duration_bucket(dur)

    matching_scenes = [
        s for s in (scenes or [])
        if not (float(s.get("end", 0)) <= start or float(s.get("start", 0)) >= end)
    ]
    all_segments = audio_data.get("segments", []) or []
    matching_segments = [
        seg for seg in all_segments
        if not (float(seg.get("end", 0)) <= start or float(seg.get("start", 0)) >= end)
    ]
    window_tx = " ".join((seg.get("text") or "").strip() for seg in matching_segments).strip()
    window_tokens = _transcript_tokens(window_tx)

    audio_events_dict = audio_data.get("audio_events", {}) or {}
    events_in_win = [
        e for e in (audio_events_dict.get("events", []) or [])
        if start <= float(e.get("timestamp", -1)) <= end
    ]
    peaks_in_win = [
        p for p in (audio_events_dict.get("vocal_excitement_peaks", []) or [])
        if start <= float(p.get("timestamp", -1)) <= end
    ]
    reactions_in_win = [
        r for r in (audio_data.get("emotion_cues", {}).get("reaction_cues", []) or [])
        if not (float(r.get("end", 0)) <= start or float(r.get("start", 0)) >= end)
    ]

    # Check if a pre-computed gaming false-positive warning applies
    gaming_penalty_mult = 1.0
    gaming_bonus = 0.0
    gaming_matched_moment: Optional[Dict[str, Any]] = None
    gaming_noise_reason = ""
    if gaming_analysis:
        for rej in gaming_analysis.get("rejected_noise_windows", []) or []:
            if calculate_temporal_iou(start, end, rej["start"], rej["end"]) >= 0.40:
                gaming_penalty_mult = float(rej.get("false_positive_check", {}).get("interestingness_multiplier", 0.35))
                gaming_noise_reason = rej.get("false_positive_check", {}).get("reason", "Repetitive/empty gaming noise")
                break
        for gm in gaming_analysis.get("detected_moments", []) or []:
            iou = calculate_temporal_iou(start, end, gm["start"], gm["end"])
            if iou >= 0.45:
                gaming_bonus = max(gaming_bonus, min(18.0, float(gm.get("confidence", 0.5)) * 18.0 * iou))
                if gaming_matched_moment is None:
                    gaming_matched_moment = gm

    # 1. Opening Hook (0-100)
    hook_score = 45.0
    first_events = [e for e in events_in_win if float(e.get("timestamp", -1)) <= start + 3.5]
    if first_events:
        hook_score += min(28.0, 18.0 + 10.0 * len(first_events))
    first_seg = matching_segments[0] if matching_segments else None
    if first_seg and (float(first_seg.get("start", 0)) - start) <= 2.2:
        ft = (first_seg.get("text") or "").lower()
        if "?" in ft or "!" in ft or any(q in ft for q in ("why", "how", "what", "wait", "trust", "secret", "never", "look", "actually")):
            hook_score += 24.0
        else:
            hook_score += 14.0
    elif matching_scenes and float(matching_scenes[0].get("motion_score", 0.0)) >= 0.45:
        hook_score += 16.0
    if matching_scenes and len(matching_scenes) >= 2 and float(matching_scenes[0].get("duration", 10.0)) <= 3.0:
        hook_score += 8.0
    hook_score = min(100.0, hook_score)

    # 2. Visual Interest (0-100)
    visual_vals: List[float] = []
    for s in matching_scenes:
        m = s.get("metrics", {}) or {}
        vs = 46.0
        if m.get("neon_aesthetic") or m.get("golden_hour"):
            vs += 20.0
        vs += min(18.0, float(m.get("detail_complexity", 0.3)) * 24.0)
        vs += min(12.0, float(m.get("contrast", 0.45)) * 14.0)
        vs += min(10.0, float(s.get("motion_score", 0.2)) * 14.0)
        if m.get("face_count", 0) > 0:
            vs += 6.0
        if m.get("ocr_layout", {}).get("region_count", 0) >= 2:
            vs += 5.0
        visual_vals.append(min(100.0, vs))
    vis_score = float(np.mean(visual_vals)) if visual_vals else 55.0

    # 3. Narrative Completeness (0-100)
    narr_score = 72.0
    if matching_segments:
        fs = matching_segments[0]
        ls = matching_segments[-1]
        # Clean start: don't chop into middle of a speaking turn
        starts_mid = float(fs.get("start", 0)) < start - 0.8
        ends_mid = float(ls.get("end", 0)) > end + 0.8
        narr_score += -16.0 if starts_mid else 12.0
        narr_score += -22.0 if ends_mid else 14.0
        if len(matching_segments) >= 2:
            narr_score += 4.0
    if gaming_matched_moment:
        if gaming_matched_moment.get("captures_setup") and gaming_matched_moment.get("captures_payoff"):
            narr_score += 10.0
    elif events_in_win:
        # Payoff check: ensure clip extends >= 2s past final big audio peak/event
        last_ev_t = max(float(e.get("timestamp", 0.0)) for e in events_in_win)
        if end - last_ev_t >= 2.0:
            narr_score += 6.0
        else:
            narr_score -= 10.0
    narr_score = max(15.0, min(100.0, narr_score))

    # 4. Emotional Engagement (0-100)
    emo_score = 45.0
    if reactions_in_win:
        max_r = max(float(r.get("intensity", 0.5)) for r in reactions_in_win)
        emo_score += min(30.0, max_r * 35.0)
    if peaks_in_win:
        emo_score += min(20.0, len(peaks_in_win) * 6.0)
    for ev in events_in_win:
        if ev.get("type") in ("laughter_or_reaction", "applause_or_crowd", "sudden_impact_or_explosion"):
            emo_score += 9.0
    if timeline_segments:
        over_tl = [t for t in timeline_segments if not (float(t.get("end", 0)) <= start or float(t.get("start", 0)) >= end)]
        if over_tl:
            emo_score += min(15.0, max(float(t.get("emotion_score", 0.0)) for t in over_tl) * 18.0)
    if category == "cinematic" and audio_events_dict.get("music_ratio", 0.0) >= 0.35:
        emo_score += 14.0
    emo_score = min(100.0, emo_score)

    # 5. Contextual Relevance (0-100)
    ctx_rel = 58.0
    vlm_rich = sum(
        1 for s in matching_scenes
        if (s.get("observations", {}) or {}).get("action_summary")
        or (s.get("observations", {}) or {}).get("graphics_and_lighting")
        or (s.get("observations", {}) or {}).get("ocr_text")
    )
    ctx_rel += min(20.0, vlm_rich * 8.0)
    if len(window_tokens) >= 12:
        ctx_rel += min(16.0, len(window_tokens) * 0.45)
    ctx_rel = min(100.0, ctx_rel + gaming_bonus)

    # 6. Originality (0-100)
    orig_score = 88.0
    if previous_windows:
        for prev in previous_windows:
            iou = calculate_temporal_iou(start, end, float(prev.get("start", 0)), float(prev.get("end", 0)))
            if iou > 0.05:
                orig_score -= iou * 85.0
            prev_tx = prev.get("transcript_snippet") or prev.get("text") or ""
            sem_sim = _semantic_similarity(window_tx, prev_tx)
            if sem_sim >= 0.60:
                orig_score -= sem_sim * 50.0
    if gaming_matched_moment and any(
        t in ("unusual_mechanics", "discovery_or_surprise", "unexpected_event")
        for t in gaming_matched_moment.get("event_types", [])
    ):
        orig_score += 10.0
    orig_score = max(10.0, min(100.0, orig_score))

    # 7. Audio Clarity (0-100)
    aud_score = 72.0
    bins = [
        b for b in (audio_events_dict.get("timeline_bins", []) or [])
        if start <= float(b.get("t", -1)) <= end
    ]
    if audio_events_dict.get("is_silent") or audio_events_dict.get("audio_profile") == "silent_video":
        # Silent visual/scenic video shouldn't falsely pretend it has speech audio,
        # but clean silence for cinematic visual clip is acceptable (neutral 62).
        aud_score = 68.0 if category in ("cinematic", "gaming") else 52.0
    elif bins:
        dbs = [float(b.get("db", -45.0)) for b in bins]
        mean_db = float(np.mean(dbs))
        db_std = float(np.std(dbs))
        if -26.0 <= mean_db <= -10.0:
            aud_score += 12.0
        elif mean_db < -40.0:
            aud_score -= 18.0
        # Good dynamic contrast indicates speech/music clarity rather than flat static hum
        if db_std >= 2.5:
            aud_score += 10.0
    if matching_segments:
        wpm = (sum(len((s.get("text") or "").split()) for s in matching_segments) / dur) * 60.0
        if 85.0 <= wpm <= 210.0:
            aud_score += 8.0
    aud_score = max(20.0, min(100.0, aud_score))

    # 8. Viewer Retention Potential (0-100)
    ret_score = 52.0
    cut_rate = len(matching_scenes) / dur
    if len(matching_scenes) >= 2 and 0.08 <= cut_rate <= 0.65:
        ret_score += 18.0
    elif len(matching_scenes) == 1 and dur >= 35.0 and not matching_segments:
        # Long static monologue without cuts or speech
        ret_score -= 16.0
    if events_in_win or peaks_in_win:
        # Reward rising or multi-beat engagement across beginning -> end
        ret_score += min(20.0, 8.0 + len(events_in_win) * 4.0)
    if strategy:
        dr = strategy.get("duration_range", {})
        if float(dr.get("min_s", 10.0)) <= dur <= float(dr.get("max_s", 90.0)):
            ret_score += 12.0
        elif dur > float(dr.get("max_s", 90.0)):
            ret_score -= 10.0
    else:
        if 12.0 <= dur <= 60.0:
            ret_score += 10.0
    ret_score = max(15.0, min(100.0, ret_score))

    # 9. Standalone Comprehensibility (0-100)
    stand_score = 72.0
    if matching_segments:
        first_lower = (matching_segments[0].get("text") or "").strip().lower()
        # Dangling opening references lower standalone comprehensibility
        if first_lower.startswith(("and ", "but ", "so ", "because ", "like i said", "as mentioned", "or else")):
            stand_score -= 18.0
        elif len(window_tokens) >= 10:
            stand_score += 16.0
        if "." in window_tx or "?" in window_tx or "!" in window_tx:
            stand_score += 8.0
    elif vlm_rich > 0 or (matching_scenes and len(matching_scenes) >= 2):
        # Self-contained visual sequence
        stand_score += 10.0
    else:
        stand_score -= 12.0
    stand_score = max(20.0, min(100.0, stand_score))

    # 10. Editing Quality (0-100)
    edit_score = 84.0
    if dur < 10.0 or dur > 90.0:
        edit_score -= 35.0
    if matching_scenes:
        avg_con = float(np.mean([float(s.get("metrics", {}).get("contrast", 0.5)) for s in matching_scenes]))
        if avg_con < 0.15:
            edit_score -= 12.0
        else:
            edit_score += 8.0
    edit_score = max(15.0, min(100.0, edit_score))

    dimensions: Dict[str, float] = {
        "opening_hook": round(hook_score, 1),
        "visual_interest": round(vis_score, 1),
        "narrative_completeness": round(narr_score, 1),
        "emotional_engagement": round(emo_score, 1),
        "contextual_relevance": round(ctx_rel, 1),
        "originality": round(orig_score, 1),
        "audio_clarity": round(aud_score, 1),
        "retention_potential": round(ret_score, 1),
        "standalone_comprehensibility": round(stand_score, 1),
        "editing_quality": round(edit_score, 1),
    }

    raw_weighted = sum(w[dim] * dimensions[dim] for dim in RANKING_DIMENSIONS)
    if gaming_penalty_mult < 1.0:
        raw_weighted *= gaming_penalty_mult
    final_score = round(max(5.0, min(100.0, raw_weighted)), 1)

    # Backward-compatible breakdown dict preserving all 10 keys + legacy 6-key aliases
    breakdown = dict(dimensions)
    breakdown.update({
        "educational_value": round(0.6 * dimensions["contextual_relevance"] + 0.4 * dimensions["standalone_comprehensibility"], 1),
        "novelty": dimensions["originality"],
        "hook_potential": dimensions["opening_hook"],
        "context_completeness": dimensions["narrative_completeness"],
        "technical_quality": round(0.5 * dimensions["audio_clarity"] + 0.5 * dimensions["editing_quality"], 1),
    })

    # Human-readable explainable reasons
    reasons: List[str] = []
    if gaming_noise_reason:
        reasons.append(f"Penalized gaming noise: {gaming_noise_reason}")
    if gaming_matched_moment:
        reasons.append(
            f"Gaming highlight ({', '.join(gaming_matched_moment.get('event_types', [])[:2])}): "
            f"{gaming_matched_moment.get('reason', '')}"
        )
    if dimensions["opening_hook"] >= 72.0:
        reasons.append("Strong opening hook in the first 3.5s")
    if dimensions["emotional_engagement"] >= 70.0:
        reasons.append("Noticeable emotional reaction or peak energy")
    if dimensions["narrative_completeness"] >= 82.0:
        reasons.append("Clean setup-to-payoff sentence boundaries without awkward mid-speech cuts")
    if dimensions["visual_interest"] >= 75.0:
        reasons.append("Compelling visual composition and dynamic scene detail")
    if dimensions["standalone_comprehensibility"] >= 82.0:
        reasons.append("Clear standalone meaning for first-time viewers")
    if not reasons:
        reasons.append(f"Balanced {bucket} candidate aligned with {category or 'general'} pacing")

    return {
        "score": final_score,
        "duration_bucket": bucket,
        "category": category or "general",
        "dimensions": dimensions,
        "breakdown": breakdown,
        "weights": w,
        "reasons": reasons,
        "explanation": "; ".join(reasons) + ".",
        "transcript_snippet": window_tx[:350],
        "is_virality_guarantee": False,
        "disclaimer": NON_VIRALITY_DISCLAIMER,
    }


def _dedupe_candidate_spans(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    out: List[Dict[str, Any]] = []
    for c in candidates:
        key = (round(float(c["start"]), 1), round(float(c["end"]), 1))
        if key not in seen and key[1] > key[0]:
            seen.add(key)
            out.append({"start": key[0], "end": key[1], **({k: v for k, v in c.items() if k not in ("start", "end")})})
    return out


def find_optimal_clips(
    scenes: List[Dict[str, Any]],
    audio_data: Dict[str, Any],
    total_duration: float,
    max_clips: int = 3,
    min_duration: float = 10.0,
    max_duration: float = 90.0,
    target_duration: Optional[float] = None,
    min_score: float = 48.0,
    weights: Optional[Dict[str, float]] = None,
    category: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    gaming_analysis: Optional[Dict[str, Any]] = None,
    timeline_segments: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Generate dynamic multi-scale candidates (Micro 10-20s, Standard 20-45s, Story 45-90s),
    apply category-adaptive 10-dimension scoring, deduplicate temporal & semantic duplicates,
    and return ranked clips with explainable reasons.
    """
    if total_duration <= 1.0:
        return []

    if category is None and (scenes or (audio_data.get("transcript") or "")):
        # Lightweight heuristic classification if caller did not run understanding upfront
        cat_res = understanding.classify_video_category(scenes or [], audio_data, metadata=metadata, use_llm=False)
        category = cat_res["category"]

    if category == "gaming" and gaming_analysis is None:
        from . import gaming
        gaming_analysis = gaming.analyze_gaming_content(
            scenes=scenes or [],
            audio_data=audio_data,
            timeline_segments=timeline_segments,
            metadata=metadata,
            total_duration=total_duration,
        )

    eff_min = max(5.0, float(min_duration))
    eff_max = max(eff_min + 2.0, float(max_duration))

    # Multi-scale target lengths covering micro (15s), standard (30s), story (62s) within bounds
    scale_targets = [t for t in (15.0, 28.0, 42.0, 62.0) if eff_min <= t <= eff_max]
    if target_duration is not None and eff_min <= float(target_duration) <= eff_max:
        scale_targets.append(float(target_duration))
    if not scale_targets:
        scale_targets = [(eff_min + eff_max) / 2.0]

    candidates: List[Dict[str, Any]] = []
    segments = audio_data.get("segments", []) or []

    # 1. Inject gaming-intelligent pre/during/post payoff arcs
    if gaming_analysis:
        for gm in gaming_analysis.get("detected_moments", []) or []:
            gd = gm["end"] - gm["start"]
            if eff_min <= gd <= eff_max:
                candidates.append({"start": gm["start"], "end": gm["end"], "source": "gaming_arc"})

    # 2. Scene-aligned multi-scale windows
    for i, s_start in enumerate(scenes or []):
        st = float(s_start["start"])
        sc_len = float(s_start["end"]) - st
        if sc_len > eff_max:
            for tgt in scale_targets:
                step = max(10.0, tgt * 0.75)
                cur_t = st
                while cur_t + eff_min <= float(s_start["end"]):
                    win_end = min(float(s_start["end"]), cur_t + tgt)
                    if eff_min <= (win_end - cur_t) <= eff_max:
                        candidates.append({"start": cur_t, "end": win_end, "source": "scene_subwindow"})
                    cur_t += step
        else:
            for s_end in (scenes or [])[i:]:
                en = float(s_end["end"])
                dur = en - st
                if eff_min <= dur <= eff_max:
                    for seg in segments:
                        if abs(float(seg["end"]) - en) <= 2.0:
                            en = float(seg["end"])
                            break
                    if eff_min <= (en - st) <= eff_max:
                        candidates.append({"start": st, "end": en, "source": "scene_span"})
                elif dur > eff_max:
                    break

    # 3. Dialogue sentence-aligned multi-scale windows (supporting short micro punchlines up to story arcs)
    for i, seg_start in enumerate(segments):
        st = max(0.0, float(seg_start["start"]) - 0.5)
        for seg_end in segments[i:]:
            en = min(total_duration, float(seg_end["end"]) + 0.6)
            dur = en - st
            if eff_min <= dur <= eff_max:
                candidates.append({"start": st, "end": en, "source": "dialogue_span"})
            elif dur > eff_max:
                break

    # 4. Audio-event peak-centered windows across micro & standard scales
    for ev in (audio_data.get("audio_events", {}).get("events", []) or []):
        ts = float(ev.get("timestamp", 0.0))
        for tgt in scale_targets[:2]:
            st = max(0.0, ts - tgt * 0.4)
            en = min(total_duration, st + tgt)
            if eff_min <= (en - st) <= eff_max:
                candidates.append({"start": st, "end": en, "source": "audio_peak"})

    # 5. Fallback grid when footage has minimal cuts and minimal speech
    if not candidates and total_duration >= eff_min:
        tgt = scale_targets[min(1, len(scale_targets) - 1)]
        step = max(tgt * 0.8, (total_duration - tgt) / max(1, max_clips))
        for t in np.arange(0.0, max(0.5, total_duration - eff_min + 0.1), step):
            en = min(total_duration, float(t) + tgt)
            if eff_min <= (en - float(t)) <= eff_max:
                candidates.append({"start": float(t), "end": en, "source": "grid_fallback"})

    candidates = _dedupe_candidate_spans(candidates)

    # Cap massive long-form candidate fan-out cleanly by sub-sampling evenly before scoring if huge
    if len(candidates) > 180:
        stride = max(1, len(candidates) // 180)
        candidates = candidates[::stride]

    scored_candidates: List[Dict[str, Any]] = []
    for c in candidates:
        dur = c["end"] - c["start"]
        if dur < eff_min or dur > eff_max:
            continue
        sc_res = score_candidate_window(
            c["start"], c["end"], scenes or [], audio_data,
            weights=weights, category=category, gaming_analysis=gaming_analysis,
            timeline_segments=timeline_segments,
        )
        c_entry = dict(c)
        c_entry.update(sc_res)
        c_entry["duration"] = round(dur, 2)
        scored_candidates.append(c_entry)

    scored_candidates.sort(key=lambda x: -x["score"])

    # NMS deduplication: reject both temporal overlaps (IoU > 0.15) AND high semantic text clones (> 0.72)
    selected: List[Dict[str, Any]] = []
    for cand in scored_candidates:
        if cand["score"] < min_score and len(selected) > 0:
            continue
        is_dup = False
        for sel in selected:
            if calculate_temporal_iou(cand["start"], cand["end"], sel["start"], sel["end"]) > 0.15:
                is_dup = True
                break
            if _semantic_similarity(cand.get("transcript_snippet", ""), sel.get("transcript_snippet", "")) > 0.72:
                is_dup = True
                break
        if not is_dup:
            final_res = score_candidate_window(
                cand["start"], cand["end"], scenes or [], audio_data,
                weights=weights, previous_windows=selected,
                category=category, gaming_analysis=gaming_analysis,
                timeline_segments=timeline_segments,
            )
            cand.update(final_res)
            selected.append(cand)
            if len(selected) >= max_clips:
                break

    return selected
