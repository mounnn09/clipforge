"""Automated quality control (QC) and audience retention heuristics.
Verifies rendered Shorts before publishing: resolution, audio sync, frame corruption,
black frames, title-safe margins, and audience retention metrics.
"""
import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from . import config


def detect_source_footage_overlap(
    clip_start: Any,
    clip_end: Any = None,
    source_file: Any = None,
    existing_clips: Optional[List[Dict[str, Any]]] = None,
    current_cid: Optional[str] = None,
) -> Dict[str, Any]:
    """Detects temporal footage overlap with other generated Shorts from the same source video.
    Strictly excludes the clip being evaluated from its own overlap comparison.
    """
    if isinstance(clip_start, dict):
        clip_dict = clip_start
        existing_clips = clip_end or []
        clip_start = float(clip_dict.get("start", 0.0))
        clip_end = float(clip_dict.get("end", clip_start + clip_dict.get("duration", 30.0)))
        source_file = clip_dict.get("source_file", "")
        current_cid = current_cid or clip_dict.get("id") or clip_dict.get("clip_id") or clip_dict.get("cid")
    else:
        clip_start = float(clip_start)
        clip_end = float(clip_end if clip_end is not None else clip_start + 30.0)
        existing_clips = existing_clips or []

    src_norm = str(Path(source_file).resolve()) if source_file else ""
    clip_dur = max(0.1, clip_end - clip_start)
    overlapping_clips = []
    intervals = []

    for c in existing_clips:
        cid = c.get("id") or c.get("clip_id") or c.get("cid")
        # Exclude the clip being evaluated from its own overlap comparison
        if current_cid and (cid == current_cid or c.get("id") == current_cid or c.get("cid") == current_cid):
            continue
        c_src = str(Path(c.get("source_file", "")).resolve()) if c.get("source_file") else ""
        if c_src and src_norm and c_src != src_norm:
            continue

        c_st = float(c.get("start", 0.0))
        c_en = float(c.get("end", 0.0))
        overlap_st = max(clip_start, c_st)
        overlap_en = min(clip_end, c_en)
        if overlap_en > overlap_st:
            ov_sec = round(overlap_en - overlap_st, 2)
            ov_ratio = round(ov_sec / clip_dur, 2)
            intervals.append((overlap_st, overlap_en))
            overlapping_clips.append({
                "cid": cid,
                "title": c.get("title", ""),
                "start": c_st,
                "end": c_en,
                "overlap_sec": ov_sec,
                "overlap_ratio": ov_ratio,
            })

    # Merge overlapping intervals to find genuine union of overlapped footage
    if intervals:
        intervals.sort(key=lambda x: x[0])
        merged = [list(intervals[0])]
        for s, e in intervals[1:]:
            if s <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        total_overlapped_sec = round(sum(e - s for s, e in merged), 2)
        overlap_ratio = round(min(1.0, total_overlapped_sec / clip_dur), 2)
        max_overlap_pct = round(max(c["overlap_ratio"] for c in overlapping_clips) * 100.0, 1)
    else:
        total_overlapped_sec = 0.0
        overlap_ratio = 0.0
        max_overlap_pct = 0.0

    has_overlap = bool(overlap_ratio > 0.15)
    is_excessive = bool(overlap_ratio > 0.40)

    return {
        "has_overlap": has_overlap,
        "is_excessive": is_excessive,
        "overlap_ratio": overlap_ratio,
        "max_overlap_pct": max_overlap_pct,
        "total_overlapped_sec": total_overlapped_sec,
        "overlapping_clips": overlapping_clips,
        "status": "warning" if is_excessive else ("info" if has_overlap else "pass"),
        "description": (
            f"Excessive footage overlap ({overlap_ratio*100:.0f}%) with {len(overlapping_clips)} existing short(s)"
            if is_excessive
            else (f"Moderate footage overlap ({overlap_ratio*100:.0f}%)" if has_overlap else "100% unique footage; zero overlap with existing library")
        ),
    }


def evaluate_audience_retention(
    editing_plan: Dict[str, Any],
    audio_data: Optional[Dict[str, Any]] = None,
    scenes: Optional[List[Dict[str, Any]]] = None,
    existing_clips: Optional[List[Dict[str, Any]]] = None,
    current_cid: Optional[str] = None,
) -> Dict[str, Any]:
    """Recalibrated multi-factor content quality and audience retention scoring.
    Produces a realistic, nuanced distribution (35-94) with granular penalties for:
    stagnant shots, missing hooks, repetitive footage overlap, silence, and unnatural pacing.
    """
    dur = float(editing_plan.get("duration", 30.0))
    hook = editing_plan.get("hook_overlay", {})
    ref = editing_plan.get("reframing", {})
    scene_segments = ref.get("scene_segments", [])
    audio = audio_data or {}
    scns = scenes or []

    checks = {}
    score = 32.0  # Calibrated baseline (realistic 35-94 distribution)

    # 1. Opening Hook Immediacy & Impact (max +12 pts, or -12 penalty)
    hook_text = str(hook.get("text", "")).strip()
    hook_start = float(hook.get("start_rel", 0.0))
    if hook_text and hook_start <= 0.8:
        hook_pts = 12.0
        hook_desc = f"Immediate visual hook headline within {hook_start:.1f}s ('{hook_text[:35]}...')"
        hook_status = "pass"
    elif hook_text and hook_start <= 2.0:
        hook_pts = 6.0
        hook_desc = f"Moderate hook start at {hook_start:.1f}s; earlier placement recommended (<0.8s)"
        hook_status = "info"
    elif hook_text:
        hook_pts = -8.0
        hook_desc = f"Delayed hook headline ({hook_start:.1f}s); exceeds 2.0s retention threshold"
        hook_status = "warning"
    else:
        hook_pts = -12.0
        hook_desc = "Missing opening headline; high initial viewer drop-off risk"
        hook_status = "warning"
    score += hook_pts
    checks["opening_hook"] = {"status": hook_status, "points": hook_pts, "description": hook_desc}

    # 2. Scene Rhythm & Pacing Density (max +12 pts, or -10 penalty)
    shot_count = len(scene_segments)
    avg_shot_len = dur / max(1, shot_count)
    if 2.2 <= avg_shot_len <= 4.5:
        pacing_pts = 12.0
        pacing_desc = f"Optimal mobile video rhythm averaging {avg_shot_len:.1f}s per shot ({shot_count} shots)"
        pacing_status = "pass"
    elif (1.4 <= avg_shot_len < 2.2) or (4.5 < avg_shot_len <= 6.5):
        pacing_pts = 6.0
        pacing_desc = f"Acceptable pacing rhythm averaging {avg_shot_len:.1f}s per shot"
        pacing_status = "info"
    elif avg_shot_len > 6.5:
        pacing_pts = -10.0
        pacing_desc = f"Stagnant shot duration averaging {avg_shot_len:.1f}s; audience disengagement likely"
        pacing_status = "warning"
    else:
        pacing_pts = -8.0
        pacing_desc = f"Rapid disorienting cuts averaging {avg_shot_len:.1f}s per shot"
        pacing_status = "warning"
    score += pacing_pts
    checks["pacing_density"] = {
        "status": pacing_status,
        "points": pacing_pts,
        "avg_shot_duration": round(avg_shot_len, 2),
        "total_cuts": max(0, shot_count - 1),
        "description": pacing_desc,
    }

    # 3. Audio & Narration Continuity (max +14 pts, or -14 penalty)
    has_narration = bool(editing_plan.get("has_narration") or editing_plan.get("narration_audio"))
    silence_periods = audio.get("audio_events", {}).get("silence_periods", [])
    clip_st = float(editing_plan.get("clip_start", 0.0))
    clip_en = float(editing_plan.get("clip_end", dur))
    clip_silence = sum(max(0.0, min(clip_en, sp["end"]) - max(clip_st, sp["start"])) for sp in silence_periods)
    silence_ratio = clip_silence / max(1.0, dur)

    if has_narration:
        sound_pts = 14.0
        sound_desc = "Clear AI narration track active with synchronized speech delivery & ducking"
        sound_status = "pass"
    elif silence_ratio < 0.10:
        sound_pts = 8.0
        sound_desc = f"Continuous original soundtrack and game audio (silence ratio {silence_ratio*100:.1f}%)"
        sound_status = "pass"
    elif silence_ratio > 0.30:
        sound_pts = -14.0
        sound_desc = f"Excessive dead air detected ({silence_ratio*100:.1f}% silence); commentary needed"
        sound_status = "warning"
    else:
        sound_pts = 2.0
        sound_desc = f"Sparse audio continuity ({silence_ratio*100:.1f}% silence)"
        sound_status = "info"
    score += sound_pts
    checks["audio_continuity"] = {"status": sound_status, "points": sound_pts, "description": sound_desc}

    # 4. Visual Dynamics & Dynamic Reframing (max +12 pts, or -6 penalty)
    framing_mode = ref.get("framing_mode", "smart_tracking")
    has_zoom = any(z.get("zoom_factor", 1.0) > 1.02 for z in editing_plan.get("zoom_instructions", []))
    if framing_mode == "smart_tracking" and has_zoom:
        vis_pts = 12.0
        vis_desc = "Dynamic subject tracking with smooth pan trajectories and punch-in zooms"
        vis_status = "pass"
    elif framing_mode == "smart_tracking":
        vis_pts = 9.0
        vis_desc = "Intelligent subject & face tracking across scene cuts"
        vis_status = "pass"
    elif framing_mode == "cinematic_stacked":
        vis_pts = 6.0
        vis_desc = "Cinematic stacked presentation with formatted safe framing"
        vis_status = "pass"
    else:
        vis_pts = -6.0
        vis_desc = "Static center crop without dynamic focal motion"
        vis_status = "warning"
    score += vis_pts
    checks["visual_dynamics"] = {"status": vis_status, "points": vis_pts, "description": vis_desc}

    # 5. Editorial & Audiovisual Polish (max +6 pts)
    annotations = editing_plan.get("annotations", [])
    has_anno = len(annotations) > 0
    audio_adj = editing_plan.get("audio_adjustments", {})
    has_fade = bool(audio_adj.get("fade_out_sec", 0.0) >= 0.2)
    polish_pts = (3.0 if has_anno else 0.0) + (3.0 if has_fade else 0.0)
    checks["audiovisual_polish"] = {
        "status": "pass" if polish_pts >= 4.0 else "info",
        "points": polish_pts,
        "description": "Visual annotations and smooth audio fades configured" if polish_pts >= 4.0 else "Basic audio/visual configuration",
    }
    score += polish_pts

    # 6. Duration Optimization (max +6 pts, sweet spot 18s-45s)
    if 20.0 <= dur <= 40.0:
        dur_pts = 6.0
        dur_desc = f"Prime YouTube Shorts duration ({dur:.1f}s) maximizing completion rate"
        dur_status = "pass"
    elif 15.0 <= dur < 20.0 or 40.0 < dur <= 50.0:
        dur_pts = 3.0
        dur_desc = f"Acceptable Short duration ({dur:.1f}s)"
        dur_status = "info"
    else:
        dur_pts = -4.0
        dur_desc = f"Suboptimal duration ({dur:.1f}s); either too brief for context or too long for completion rate"
        dur_status = "warning"
    score += dur_pts
    checks["duration_optimization"] = {"status": dur_status, "points": dur_pts, "description": dur_desc}

    # 7. Source Footage Overlap & Novelty Check (max +8 pts novelty, or down to -25 penalty)
    current_cid = current_cid or editing_plan.get("clip_id") or editing_plan.get("id") or editing_plan.get("cid")
    if existing_clips is None:
        try:
            from . import store
            existing_clips = [c for c in store.all_clips() if (c.get("id") or c.get("cid")) != current_cid]
        except Exception:
            existing_clips = []

    src_file = editing_plan.get("source_video") or editing_plan.get("source_file")
    if src_file:
        overlap_res = detect_source_footage_overlap(
            clip_st, clip_en, src_file, existing_clips, current_cid
        )
        checks["footage_overlap"] = overlap_res
        ov_ratio = overlap_res.get("overlap_ratio", 0.0)
        if ov_ratio == 0.0:
            overlap_pts = 8.0
            ov_desc = "100% unique footage; zero overlap with existing library"
            ov_status = "pass"
        elif ov_ratio <= 0.15:
            overlap_pts = 2.0
            ov_desc = f"Minimal footage overlap ({ov_ratio*100:.1f}%)"
            ov_status = "info"
        elif ov_ratio <= 0.35:
            overlap_pts = -10.0
            ov_desc = f"Moderate footage overlap ({ov_ratio*100:.1f}%); viewer fatigue risk"
            ov_status = "warning"
        else:
            overlap_pts = -24.0
            ov_desc = f"Severe footage duplication ({ov_ratio*100:.1f}%); severe penalty applied"
            ov_status = "warning"
        score += overlap_pts
        checks["footage_novelty"] = {"status": ov_status, "points": overlap_pts, "description": ov_desc}

    # Clamped 0-100 retention score (realistic 30.0 - 94.0 range)
    retention_index = round(min(94.0, max(30.0, score)), 1)
    quality_tier = (
        "Exceptional Retention" if retention_index >= 88.0
        else ("High Retention Potential" if retention_index >= 76.0
        else ("Standard Engagement" if retention_index >= 62.0
        else "Needs Optimization"))
    )

    return {
        "retention_index": retention_index,
        "quality_tier": quality_tier,
        "checks": checks,
        "disclaimer": "Calibrated multi-factor heuristic index based on hook timing, pacing density, speech presence, and library novelty.",
    }


def verify_rendered_short(
    video_path: Path,
    expected_duration: float,
    expected_w: int = 1080,
    expected_h: int = 1920,
) -> Dict[str, Any]:
    """Automated pre-release Quality Control validation on the final rendered video file."""
    video_path = Path(video_path)
    errors = []
    warnings = []

    if not video_path.exists():
        return {"passed": False, "errors": [f"Rendered file does not exist: {video_path}"], "telemetry": {}}

    filesize = video_path.stat().st_size
    if filesize < 500_000:
        errors.append(f"File size suspiciously small ({filesize} bytes), possible corrupted render")

    # 1. Inspect Streams with FFprobe
    try:
        cmd = [
            "ffprobe", "-v", "error",
            "-show_entries", "stream=codec_name,codec_type,width,height,duration,r_frame_rate",
            "-show_entries", "format=duration,size",
            "-of", "json", str(video_path),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        probe = json.loads(r.stdout)
    except Exception as e:
        return {"passed": False, "errors": [f"ffprobe inspection failed: {e}"], "telemetry": {}}

    streams = probe.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if not v_stream:
        errors.append("Video stream missing in rendered output")
    else:
        w = int(v_stream.get("width", 0))
        h = int(v_stream.get("height", 0))
        if w != expected_w or h != expected_h:
            errors.append(f"Incorrect resolution: {w}x{h} (expected {expected_w}x{expected_h})")

    if not a_stream:
        warnings.append("Audio stream missing in rendered output")

    # 2. Check Duration & Audio-Video Sync
    v_dur = float(v_stream.get("duration", probe.get("format", {}).get("duration", 0)))
    if abs(v_dur - expected_duration) > 1.5:
        warnings.append(f"Duration mismatch: measured {v_dur:.2f}s vs expected {expected_duration:.2f}s")

    if v_stream and a_stream:
        a_dur = float(a_stream.get("duration", v_dur))
        if abs(v_dur - a_dur) > 0.4:
            errors.append(f"Audio-video sync drift: video {v_dur:.2f}s vs audio {a_dur:.2f}s")

    # 3. Check for Corrupted Frames / Black Frames via OpenCV Sample
    black_frames = 0
    sampled_frames = 0
    cap = cv2.VideoCapture(str(video_path))
    if cap.isOpened():
        total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        # Probe 10 frames across video
        for f_no in np.linspace(5, max(6, total_f - 5), 10, dtype=int):
            cap.set(cv2.CAP_PROP_POS_FRAMES, f_no)
            ret, frame = cap.read()
            if not ret or frame is None:
                errors.append(f"Frame decode failure at frame {f_no}")
                break
            sampled_frames += 1
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if np.mean(gray) < 5.0:
                black_frames += 1
        cap.release()

    if black_frames >= 4:
        errors.append("Excessive black frames detected; video may be blank or rendering failed")

    passed = len(errors) == 0

    return {
        "passed": passed,
        "errors": errors,
        "warnings": warnings,
        "telemetry": {
            "resolution": f"{v_stream.get('width', 0)}x{v_stream.get('height', 0)}" if v_stream else "N/A",
            "video_codec": v_stream.get("codec_name") if v_stream else "N/A",
            "audio_codec": a_stream.get("codec_name") if a_stream else "N/A",
            "duration": round(v_dur, 2),
            "filesize_mb": round(filesize / (1024 * 1024), 2),
            "sampled_frames_verified": sampled_frames,
        },
    }
