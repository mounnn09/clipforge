"""Advanced GPU video rendering engine with NVENC acceleration,
smart reframing filtergraphs, opening hook headlines, technical overlays,
and professional audio normalization (EBU R128).
"""
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import audio_mixer, captions, config, reframing, subtitles

_NVENC_AVAILABLE: Optional[bool] = None


def check_nvenc() -> bool:
    """Check if NVIDIA NVENC hardware acceleration is operational."""
    global _NVENC_AVAILABLE
    if _NVENC_AVAILABLE is not None:
        return _NVENC_AVAILABLE
    try:
        r = subprocess.run(
            [
                config.FFMPEG, "-y", "-v", "error",
                "-f", "lavfi", "-i", "nullsrc=s=1280x720:d=0.1",
                "-c:v", "h264_nvenc", "-f", "null", "-",
            ],
            capture_output=True,
            timeout=5,
        )
        _NVENC_AVAILABLE = (r.returncode == 0)
    except Exception:
        _NVENC_AVAILABLE = False
    return _NVENC_AVAILABLE


def generate_advanced_ass(
    editing_plan: Dict[str, Any],
    segments: List[Dict[str, Any]],
    out_path: Path,
) -> Dict[str, Any]:
    """Generate context-aware ASS subtitle file using Phase 5 `subtitles.generate_context_aware_subtitles`."""
    notes: List[Dict[str, Any]] = []
    hook = editing_plan.get("hook_overlay") or {}
    if hook.get("text"):
        notes.append({
            "text": hook["text"],
            "start_rel": hook.get("start_rel", 0.2),
            "end_rel": hook.get("end_rel", 3.2),
        })
    for anno in (editing_plan.get("annotations") or []):
        if anno.get("text"):
            notes.append(anno)

    aspect_ratio = str(editing_plan.get("aspect_ratio") or "9:16")
    out_w = int(editing_plan.get("output_width") or 1080)
    out_h = int(editing_plan.get("output_height") or 1920)
    category = str(editing_plan.get("category") or "gaming")
    preset_id = editing_plan.get("subtitle_preset") or editing_plan.get("caption_preset") or category
    include_editorial = bool(editing_plan.get("include_editorial_text", False))

    return subtitles.generate_context_aware_subtitles(
        segments=segments or [],
        out_path=Path(out_path),
        category=category,
        preset_id=preset_id,
        clip_start=float(editing_plan.get("clip_start", 0.0)),
        clip_end=float(editing_plan.get("clip_end", editing_plan.get("clip_start", 0.0) + editing_plan.get("duration", 30.0))),
        aspect_ratio=aspect_ratio,
        output_w=out_w,
        output_h=out_h,
        profanity_filter=bool(editing_plan.get("profanity_filter", False)),
        has_speech=editing_plan.get("has_speech"),
        hud_profile=editing_plan.get("hud_profile"),
        style_overrides=editing_plan.get("subtitle_style"),
        editorial_notes=notes,
        include_editorial_text=include_editorial,
        subtitle_mode=str(editing_plan.get("subtitle_mode") or "off"),
    )


def render_short_advanced(
    source_path: Path,
    editing_plan: Dict[str, Any],
    out_path: Path,
    segments: Optional[List[Dict[str, Any]]] = None,
    codec: str = "h264",
    bitrate: str = "12M",
    fps: int = 30,
    progress_callback=None,
) -> Path:
    """Render a 1080x1920 Short using NVENC with reframing filtergraph, ASS overlays, and audio loudnorm."""
    source_path = Path(source_path)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    clip_start = editing_plan["clip_start"]
    clip_end = editing_plan["clip_end"]
    duration = editing_plan["duration"]

    # 1. Generate ASS Subtitle File
    ass_path = out_path.with_suffix(".ass")
    narration_audio = editing_plan.get("narration_audio")
    has_narration = bool(narration_audio and Path(narration_audio).exists())

    if has_narration and editing_plan.get("narration_words"):
        captions.generate_karaoke_ass(
            word_timings=editing_plan["narration_words"],
            out_path=ass_path,
            preset_id=editing_plan.get("caption_preset", "bold_gaming"),
            hook_overlay=editing_plan.get("hook_overlay"),
            annotations=editing_plan.get("annotations"),
            total_duration=duration,
            source_dialogue=segments or [],
        )
    else:
        generate_advanced_ass(editing_plan, segments or [], ass_path)

    # 2. Build Video Filtergraph (Multi-Aspect + HUD PiP + Smooth Zoom + Transitions + Context-Aware ASS)
    out_w = int(editing_plan.get("output_width") or 1080)
    out_h = int(editing_plan.get("output_height") or 1920)
    trans_dur = float(editing_plan.get("transition_duration", 0.0)) if editing_plan.get("transition_type") == "smooth_fade" else 0.0

    reframe_filter = reframing.build_ffmpeg_filter(
        editing_plan["reframing"],
        output_w=out_w,
        output_h=out_h,
        zoom_instructions=editing_plan.get("zoom_instructions"),
        fade_in_sec=trans_dur,
        fade_out_sec=trans_dur,
        clip_duration=duration,
    )

    # Subtitle overlay + subtle transformative color/contrast polish (helps copyright/Content-ID safety)
    escaped_ass = str(ass_path).replace("\\", "/").replace(":", "\\:")
    sub_filter = f"ass='{escaped_ass}'"
    vf_chain = f"{reframe_filter},eq=contrast=1.04:saturation=1.06:brightness=0.01,{sub_filter}"

    # 3. Audio & Encoder Parameters
    audio_adj = editing_plan.get("audio_adjustments", {})
    target_lufs = float(audio_adj.get("target_lufs", -14.0))
    fade_in = float(audio_adj.get("fade_in_sec", 0.15))
    fade_out = float(audio_adj.get("fade_out_sec", 0.30))
    noise_reduction = bool(audio_adj.get("noise_reduction", True))
    src_has_audio = audio_mixer.has_audio_stream(source_path)

    # Dynamic bitrate scaling across aspect tiers
    px_area = out_w * out_h
    eff_bitrate = bitrate
    if px_area <= 1080 * 1080 and bitrate == "12M":
        eff_bitrate = "8M"

    use_nvenc = check_nvenc()
    if use_nvenc:
        vcodec = "hevc_nvenc" if codec == "h265" else "h264_nvenc"
        enc_args = [
            "-c:v", vcodec,
            "-preset", "p4",
            "-b:v", eff_bitrate,
            "-maxrate", "16M",
            "-bufsize", "24M",
            "-rc", "vbr",
            "-cq", "22",
        ]
    else:
        vcodec = "libx265" if codec == "h265" else "libx264"
        enc_args = [
            "-c:v", vcodec,
            "-preset", "veryfast",
            "-crf", "20",
        ]

    # 4. Build FFmpeg Command (NVDEC attempt -> CPU decode+NVENC fallback -> CPU x264 fallback)
    def _build_cmd(use_hwaccel_decode: bool, video_enc_args: List[str]) -> List[str]:
        base = [config.FFMPEG, "-y", "-v", "error"]
        if use_hwaccel_decode:
            base.extend(["-hwaccel", "cuda"])
        if clip_start > 3.0:
            pre_ss = round(clip_start - 3.0, 3)
            post_ss = round(clip_start - pre_ss, 3)
            base.extend(["-ss", f"{pre_ss:.3f}", "-i", str(source_path), "-ss", f"{post_ss:.3f}", "-t", f"{duration:.3f}"])
        else:
            base.extend(["-i", str(source_path), "-ss", f"{clip_start:.3f}", "-t", f"{duration:.3f}"])

        if has_narration:
            ducking_ratio = float(editing_plan.get("ducking_ratio", 8.0))
            source_vol = float(editing_plan.get("source_vol", 0.25))
            narration_vol = float(editing_plan.get("narration_vol", 1.30))
            mute_source = bool(editing_plan.get("mute_source", False) or editing_plan.get("mute_source_audio", False))
            narration_first = bool(editing_plan.get("narration_first", False) or editing_plan.get("audio_mode") == "narration_first")
            filter_complex = (
                f"[0:v]{vf_chain}[vout];"
                f"{audio_mixer.build_audio_ducking_filtergraph(has_source_audio=src_has_audio, ducking_ratio=ducking_ratio, narration_vol=narration_vol, source_vol=source_vol, target_lufs=target_lufs, duration=duration, mute_source=mute_source, narration_first=narration_first)}"
            )
            return [
                *base,
                "-i", str(narration_audio),
                "-filter_complex", filter_complex,
                "-map", "[vout]",
                "-map", "[aout]",
                *video_enc_args,
                "-r", str(fps), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                "-movflags", "+faststart", str(out_path),
            ]
        else:
            if not src_has_audio:
                return [
                    *base,
                    "-vf", vf_chain,
                    "-an",
                    *video_enc_args,
                    "-r", str(fps), "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", str(out_path),
                ]
            af_chain = audio_mixer.build_solo_audio_filter(
                target_lufs=target_lufs,
                fade_in=fade_in,
                fade_out=fade_out,
                duration=duration,
                noise_reduction=noise_reduction,
            )
            return [
                *base,
                "-vf", vf_chain,
                "-af", af_chain,
                *video_enc_args,
                "-r", str(fps), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                "-movflags", "+faststart", str(out_path),
            ]

    t0 = time.time()
    attempts = []
    if use_nvenc:
        attempts.append((True, enc_args))   # NVDEC + NVENC fastest path
        attempts.append((False, enc_args))  # CPU decode + NVENC
    attempts.append((False, ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22"]))

    last_err = ""
    for hw_dec, e_args in attempts:
        res = subprocess.run(_build_cmd(hw_dec, e_args), capture_output=True, text=True)
        if res.returncode == 0:
            last_err = ""
            break
        last_err = res.stderr
    if last_err:
        raise RuntimeError(f"FFmpeg render failed: {last_err}")

    render_dur = time.time() - t0

    # 5. Extract frame thumbnail
    thumb_path = out_path.with_suffix(".jpg")
    subprocess.run([
        config.FFMPEG, "-y", "-v", "error",
        "-ss", str(duration * 0.35),
        "-i", str(out_path),
        "-frames:v", "1",
        "-vf", "scale=360:-2",
        str(thumb_path),
    ])

    return out_path

