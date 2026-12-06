"""3-Pass Hardware-Optimized Inference & Rendering Orchestrator (Phase 8).

Pass 1 (Low-Cost Global Video Analysis — Parallel Audio + Scene/OCR):
  Runs FFmpeg hardware/downscaled scene segmentation concurrently with PCM extraction,
  spectral audio event analysis, and CUDA FP16/INT8_FP16 Faster-Whisper transcription.
  Rapidly identifies top promising candidate intervals without wasting VLM calls on filler frames.

Pass 2 (Selective Deep Multimodal Understanding):
  Extracts keyframes and invokes Qwen3-VL + Qwen3 semantic analysis ONLY on scenes
  overlapping the Pass-1 candidate windows (plus category-adaptive gaming/subtitle prep).

Pass 3 (High-Quality Editing & NVDEC/NVENC Rendering):
  Applies sequential multi-aspect reframing, context-aware subtitles, noise reduction,
  and NVENC hardware encoding inside `hardware.GPULockContext`.
"""
import concurrent.futures
import logging
import time
import tracemalloc
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import ai_local, audio, config, director, gaming, hardware, ranking, render_advanced, understanding, vision

log = logging.getLogger("clipforge.optimizer")


def run_three_pass_analysis(
    video_path: Path,
    audio_path: Optional[Path] = None,
    language: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    max_clips: int = 3,
    aspect_ratio: str = "9:16",
    use_vlm_pass2: bool = True,
    max_pass2_vlm_scenes: Optional[int] = None,
    unload_after: bool = True,
) -> Dict[str, Any]:
    """Execute Pass 1 (parallel global ASR + scenes) -> Pass 2 (selective candidate VLM & re-ranking)."""
    video_path = Path(video_path)
    aud_source = Path(audio_path) if audio_path else video_path
    probe = vision.probe_video_stream(video_path)
    total_dur = float(probe.get("duration") or 0.0)
    profile = hardware.select_inference_profile(total_dur)

    # Lightweight 480p proxy for Pass-1 visual scanning on long high-res sources; Pass-3 retains original quality
    analysis_video = video_path
    proxy_used = False
    if total_dur > 120.0 and int(probe.get("height") or 0) > 540:
        analysis_video, proxy_used = vision.create_analysis_proxy(video_path, max_height=480, target_fps=15, use_nvenc=bool(profile.get("nvenc_available")), only_if_cached=True)

    # Track peak RAM + VRAM deltas cleanly across passes
    tracemalloc.start()
    vram_start = hardware.get_gpu_telemetry().get("vram_used_mb", 0)
    t_all = time.time()

    # =========================================================================
    # PASS 1: Parallel Low-Cost Global Analysis (Scenes + Whisper ASR + Events)
    # =========================================================================
    t_p1 = time.time()
    sample_fps = float(profile.get("scene_sample_fps", 2.0))

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fut_scenes = pool.submit(vision.detect_scenes, analysis_video, sample_fps=sample_fps)
        fut_audio = pool.submit(audio.transcribe_full, aud_source, language=language)
        scenes = fut_scenes.result()
        audio_res = fut_audio.result()

    if total_dur <= 0 and scenes:
        total_dur = float(scenes[-1].get("end", 0.0))

    # Fast Pass-1 category estimate & candidate windows
    cat_p1 = understanding.classify_video_category(scenes, audio_res, metadata=metadata, use_llm=False)
    candidates_p1 = ranking.find_optimal_clips(
        scenes=scenes,
        audio_data=audio_res,
        total_duration=total_dur,
        max_clips=max(max_clips * 2, 4),
        category=cat_p1["category"],
        metadata=metadata,
    )
    pass1_s = round(time.time() - t_p1, 3)

    # =========================================================================
    # PASS 2: Selective Deep Inspection on Promising Candidate Segments Only
    # =========================================================================
    t_p2 = time.time()
    budget = int(max_pass2_vlm_scenes if max_pass2_vlm_scenes is not None else profile.get("vlm_candidate_budget", 4))

    # Select ONLY scenes overlapping Pass-1 candidate intervals for costly VLM inspection
    cand_indices: List[int] = []
    for idx, sc in enumerate(scenes):
        st, en = float(sc["start"]), float(sc["end"])
        if any(not (c["end"] <= st or c["start"] >= en) for c in candidates_p1[: max_clips * 2]):
            cand_indices.append(idx)

    if not cand_indices and scenes:
        cand_indices = list(range(min(len(scenes), max(1, budget))))

    # Enrich candidate subset lazily
    prev_mode = ai_local.get_processing_mode()
    vlm_scenes_inspected = 0
    try:
        effective_mode = (
            ai_local.MODE_GENUINE_AI
            if (use_vlm_pass2 and ai_local.is_ollama_available())
            else ai_local.MODE_BASIC_HEURISTIC
        )
        ai_local.set_processing_mode(effective_mode)

        # Subsample evenly across candidate scenes up to VRAM budget
        if len(cand_indices) > budget and budget > 0:
            import numpy as np
            pick = np.linspace(0, len(cand_indices) - 1, budget, dtype=int)
            vlm_target_indices = {cand_indices[i] for i in pick}
        else:
            vlm_target_indices = set(cand_indices)

        work_dir = config.DATA / "vision_cache" / f"{video_path.stem}_3pass"
        target_scenes = [scenes[i] for i in sorted(vlm_target_indices)]
        if target_scenes:
            enriched_subset = vision.analyze_scenes_enriched(
                video_path,
                target_scenes,
                work_dir=work_dir,
                max_vlm_samples=len(target_scenes) if effective_mode == ai_local.MODE_GENUINE_AI else 0,
            )
            for idx_pos, orig_idx in enumerate(sorted(vlm_target_indices)):
                scenes[orig_idx] = enriched_subset[idx_pos]
            vlm_scenes_inspected = len(target_scenes) if effective_mode == ai_local.MODE_GENUINE_AI else 0
    finally:
        ai_local.set_processing_mode(prev_mode)

    cat_final = understanding.classify_video_category(
        scenes=scenes,
        audio_data=audio_res,
        metadata=metadata,
        use_llm=(use_vlm_pass2 and ai_local.is_ollama_available()),
    )
    category = cat_final["category"]
    gaming_analysis = None
    if category == "gaming":
        gaming_analysis = gaming.analyze_gaming_content(
            scenes=scenes,
            audio_data=audio_res,
            metadata=metadata,
            total_duration=total_dur,
        )

    final_clips = ranking.find_optimal_clips(
        scenes=scenes,
        audio_data=audio_res,
        total_duration=total_dur,
        max_clips=max_clips,
        category=category,
        metadata=metadata,
        gaming_analysis=gaming_analysis,
    )

    if unload_after:
        ai_local.unload_models_from_vram()
        hardware.release_gpu_memory()

    pass2_s = round(time.time() - t_p2, 3)
    _, peak_ram_traced = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    vram_peak = max(vram_start, hardware.get_gpu_telemetry().get("vram_used_mb", 0))

    return {
        "video_file": str(video_path),
        "duration": total_dur,
        "hardware_profile": profile,
        "category": category,
        "category_confidence": cat_final["confidence"],
        "strategy": cat_final["strategy"],
        "scenes": scenes,
        "audio_analysis": audio_res,
        "gaming_analysis": gaming_analysis,
        "selected_clips": final_clips,
        "aspect_ratio": aspect_ratio,
        "telemetry": {
            "pass1_global_parallel_s": pass1_s,
            "pass2_selective_deep_s": pass2_s,
            "total_analysis_s": round(time.time() - t_all, 3),
            "total_scenes_detected": len(scenes),
            "vlm_scenes_inspected": vlm_scenes_inspected,
            "vlm_scenes_skipped_by_selectivity": max(0, len(scenes) - vlm_scenes_inspected),
            "traced_peak_ram_mb": round(peak_ram_traced / (1024 * 1024), 2),
            "vram_peak_mb": vram_peak,
        },
    }


def render_top_clip_pass3(
    analysis_result: Dict[str, Any],
    out_dir: Path,
    clip_index: int = 0,
    aspect_ratio: Optional[str] = None,
    profanity_filter: bool = False,
) -> Dict[str, Any]:
    """Pass 3: High-quality sequential reframing + NVDEC/NVENC rendering under GPULockContext."""
    clips = analysis_result.get("selected_clips") or []
    if not clips:
        raise ValueError("No selected clips available from Pass 1-2 analysis.")
    clip = clips[min(clip_index, len(clips) - 1)]
    src = Path(analysis_result["video_file"])
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ar = aspect_ratio or analysis_result.get("aspect_ratio", "9:16")

    t_p3 = time.time()
    hud_profile = (analysis_result.get("gaming_analysis") or {}).get("hud_profile")
    with hardware.GPULockContext():
        plan = director.create_editing_plan(
            src,
            clip["start"],
            clip["end"],
            analysis_result["scenes"],
            script_data={"category": analysis_result["category"], "hud_profile": hud_profile},
            manual_overrides={
                "aspect_ratio": ar,
                "category": analysis_result["category"],
                "hud_profile": hud_profile,
                "profanity_filter": profanity_filter,
                "has_speech": analysis_result["audio_analysis"].get("has_speech"),
            },
        )
        out_mp4 = out_dir / f"{src.stem}_clip{clip_index + 1}_{ar.replace(':', 'x')}.mp4"
        render_advanced.render_short_advanced(
            src,
            plan,
            out_mp4,
            segments=analysis_result["audio_analysis"].get("segments", []),
        )
    pass3_s = round(time.time() - t_p3, 3)

    return {
        "output_path": str(out_mp4),
        "clip": clip,
        "editing_plan": plan,
        "pass3_render_s": pass3_s,
    }
