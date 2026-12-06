"""Vision intelligence engine: FFmpeg-accelerated adaptive frame sampling,
scene cut detection, lighting/composition analysis, face & OCR layout cues,
optical flow motion intensity, and general-purpose VLM scene understanding.
"""
import json
import logging
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from . import ai_local, config, ocr

log = logging.getLogger("clipforge.vision")

_FACE_CASCADE = None


def _get_face_cascade():
    global _FACE_CASCADE
    if _FACE_CASCADE is None:
        try:
            path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
            _FACE_CASCADE = cv2.CascadeClassifier(path)
        except Exception:
            _FACE_CASCADE = False
    return _FACE_CASCADE if _FACE_CASCADE is not False else None


def _ensure_vision_dir(video_path: Path) -> Path:
    out = config.DATA / "vision_cache" / video_path.stem
    out.mkdir(parents=True, exist_ok=True)
    return out


def probe_video_stream(video_path: Path) -> Dict[str, Any]:
    """Retrieve duration, fps, resolution, and codec via ffprobe."""
    try:
        r = subprocess.run([
            "ffprobe", "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "format=duration:stream=codec_name,width,height,r_frame_rate",
            "-of", "json", str(video_path),
        ], capture_output=True, text=True, timeout=10)
        d = json.loads(r.stdout) if r.stdout else {}
        v = (d.get("streams") or [{}])[0]
        dur = float(d.get("format", {}).get("duration", 0.0) or 0.0)
        rate_str = str(v.get("r_frame_rate", "30/1"))
        if "/" in rate_str:
            num, den = rate_str.split("/", 1)
            fps = float(num) / max(1.0, float(den))
        else:
            fps = float(rate_str or 30.0)
        return {
            "duration": dur,
            "fps": fps,
            "width": int(v.get("width", 1920) or 1920),
            "height": int(v.get("height", 1080) or 1080),
            "codec": str(v.get("codec_name", "")),
        }
    except Exception:
        return {"duration": 0.0, "fps": 30.0, "width": 1920, "height": 1080, "codec": ""}


def _iter_downscaled_frames_ffmpeg(
    video_path: Path,
    probe_fps: float,
    width: int = 320,
    height: int = 180,
    use_cuda: bool = False,
    cancel_check=None,
    skip_nonkey: bool = False,
):
    """Stream downscaled BGR24 frames one frame at a time via FFmpeg pipe with <1 MB RAM footprint."""
    pre_in = ["-skip_frame", "nokey"] if skip_nonkey else []
    if use_cuda:
        cmd = [
            config.FFMPEG, "-v", "error",
            *pre_in,
            "-hwaccel", "cuda", "-hwaccel_output_format", "cuda",
            "-i", str(video_path),
            "-vf", f"fps={probe_fps},scale_cuda={width}:{height}:format=nv12,hwdownload,format=nv12,format=bgr24",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-",
        ]
    else:
        cmd = [
            config.FFMPEG, "-v", "error",
            *pre_in,
            "-i", str(video_path),
            "-vf", f"fps={probe_fps},scale={width}:{height}",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-",
        ]
    frame_bytes = width * height * 3
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=max(frame_bytes * 4, 262144))
        assert proc.stdout is not None
        while True:
            if cancel_check and cancel_check():
                proc.kill()
                break
            chunk = proc.stdout.read(frame_bytes)
            if not chunk or len(chunk) < frame_bytes:
                break
            yield np.frombuffer(chunk, dtype=np.uint8).reshape((height, width, 3))
    finally:
        if proc is not None:
            try:
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=3)
            except Exception:
                pass


def create_analysis_proxy(
    video_path: Path,
    max_height: int = 480,
    target_fps: int = 15,
    use_nvenc: bool = True,
    only_if_cached: bool = False,
) -> Tuple[Path, bool]:
    """Create or retrieve a cached lightweight 360p/480p analysis proxy without altering original."""
    video_path = Path(video_path)
    info = probe_video_stream(video_path)
    if int(info.get("height") or 0) <= max_height:
        return video_path, False

    proxy_dir = config.DATA / "vision_cache" / "_proxies"
    proxy_dir.mkdir(parents=True, exist_ok=True)
    proxy_path = proxy_dir / f"{video_path.stem}_{max_height}p_proxy.mp4"
    if proxy_path.exists() and proxy_path.stat().st_size > 10_000 and proxy_path.stat().st_mtime >= video_path.stat().st_mtime:
        return proxy_path, True
    if only_if_cached:
        return video_path, False

    scale_expr = f"fps={target_fps},scale=-2:{max_height}"
    attempts = []
    if use_nvenc:
        attempts.append([
            config.FFMPEG, "-y", "-v", "error",
            "-hwaccel", "cuda", "-hwaccel_output_format", "cuda", "-i", str(video_path),
            "-vf", f"fps={target_fps},scale_cuda=-2:{max_height}",
            "-an", "-c:v", "h264_nvenc", "-preset", "p1", "-cq", "30", str(proxy_path),
        ])
        attempts.append([
            config.FFMPEG, "-y", "-v", "error", "-hwaccel", "cuda", "-i", str(video_path),
            "-vf", scale_expr, "-an", "-c:v", "h264_nvenc", "-preset", "p1", "-cq", "30", str(proxy_path),
        ])
    attempts.append([
        config.FFMPEG, "-y", "-v", "error", "-i", str(video_path),
        "-vf", scale_expr, "-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", str(proxy_path),
    ])
    for cmd in attempts:
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=300)
            if r.returncode == 0 and proxy_path.exists() and proxy_path.stat().st_size > 10_000:
                return proxy_path, True
        except Exception:
            proxy_path.unlink(missing_ok=True)
    return video_path, False


def detect_scenes(
    video_path: Path,
    threshold: float = 0.35,
    min_scene_sec: float = 1.0,
    max_frames_to_probe: Optional[int] = None,
    sample_fps: Optional[float] = None,
    heartbeat_cb=None,
    cancel_check=None,
) -> List[Dict[str, Any]]:
    """Detect scene cuts, transitions, and per-scene motion intensity with bounded streaming RAM (<5 MB even on 8h videos)."""
    video_path = Path(video_path)
    info = probe_video_stream(video_path)
    duration = info["duration"]
    fps = info["fps"] or 30.0
    codec = info["codec"].lower()

    if sample_fps is not None and sample_fps > 0:
        probe_fps = float(sample_fps)
        skip_nonkey = bool(duration > 1800 and probe_fps <= 0.5)
    elif duration > 1800:
        probe_fps = 0.25
        skip_nonkey = True
    elif duration > 300:
        probe_fps = 1.0
        skip_nonkey = False
    elif duration > 60:
        probe_fps = 2.0
        skip_nonkey = False
    else:
        probe_fps = 3.0
        skip_nonkey = False

    # For long H264/HEVC/VP9/AV1 streams, CUDA scale_cuda avoids redundant CPU decode/re-encode
    use_cuda = bool(duration > 90 and codec in ("h264", "hevc", "vp9", "av1"))

    if max_frames_to_probe is None:
        scenes: List[Dict[str, Any]] = []
        prev_hist = None
        prev_gray = None
        scene_start_sec = 0.0
        motion_accum: List[float] = []
        total_sampled = 0
        last_hb = 0.0

        def _process_stream(cuda_flag: bool, nokey_flag: bool) -> int:
            nonlocal prev_hist, prev_gray, scene_start_sec, motion_accum, total_sampled, last_hb
            idx = -1
            prev_scene_end = 0.0
            for idx, small in enumerate(_iter_downscaled_frames_ffmpeg(
                video_path, probe_fps, 320, 180, use_cuda=cuda_flag, cancel_check=cancel_check, skip_nonkey=nokey_flag
            )):
                total_sampled = idx + 1
                cur_sec = round(idx / probe_fps, 2)
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
                hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
                cv2.normalize(hist, hist, 0, 1, cv2.NORM_MINMAX)

                is_cut = False
                diff_score = 0.0
                if prev_hist is not None and prev_gray is not None:
                    corr = cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL)
                    diff_score = 1.0 - max(0.0, corr)
                    frame_diff = float(np.mean(np.abs(gray.astype(np.float32) - prev_gray.astype(np.float32)))) / 255.0
                    motion_accum.append(frame_diff)
                    if (diff_score > threshold or frame_diff > 0.40) and (cur_sec - scene_start_sec >= min_scene_sec):
                        is_cut = True

                if is_cut and cur_sec > scene_start_sec:
                    avg_motion = round(min(1.0, float(np.mean(motion_accum)) * 4.0), 3) if motion_accum else 0.1
                    peak_motion = round(min(1.0, float(np.max(motion_accum)) * 3.0), 3) if motion_accum else 0.1
                    mid_sec = round((scene_start_sec + cur_sec) / 2.0, 2)
                    scenes.append({
                        "scene_idx": len(scenes) + 1,
                        "start": scene_start_sec,
                        "end": cur_sec,
                        "duration": round(cur_sec - scene_start_sec, 2),
                        "keyframe_frame": int(mid_sec * fps),
                        "keyframe_sec": mid_sec,
                        "cut_diff_score": round(diff_score, 3),
                        "motion_score": avg_motion,
                        "peak_motion_score": peak_motion,
                    })
                    scene_start_sec = cur_sec
                    prev_scene_end = cur_sec
                    motion_accum = []

                prev_hist = hist
                prev_gray = gray
                if heartbeat_cb and (idx % 5 == 0):
                    import time as _t
                    if _t.time() - last_hb >= 3.0:
                        last_hb = _t.time()
                        heartbeat_cb(cur_sec, duration)
            return idx + 1 if idx >= 0 else 0

        streamed = _process_stream(use_cuda, skip_nonkey)
        if streamed == 0 and use_cuda:
            scenes.clear()
            prev_hist = None
            prev_gray = None
            scene_start_sec = 0.0
            motion_accum = []
            streamed = _process_stream(False, skip_nonkey)
        if streamed == 0 and skip_nonkey:
            scenes.clear()
            prev_hist = None
            prev_gray = None
            scene_start_sec = 0.0
            motion_accum = []
            streamed = _process_stream(False, False)

        if streamed > 0:
            if duration <= 0:
                duration = streamed / probe_fps
            final_end = round(duration, 2)
            if final_end > scene_start_sec:
                avg_motion = round(min(1.0, float(np.mean(motion_accum)) * 4.0), 3) if motion_accum else 0.1
                peak_motion = round(min(1.0, float(np.max(motion_accum)) * 3.0), 3) if motion_accum else 0.1
                mid_sec = round((scene_start_sec + final_end) / 2.0, 2)
                scenes.append({
                    "scene_idx": len(scenes) + 1,
                    "start": scene_start_sec,
                    "end": final_end,
                    "duration": round(final_end - scene_start_sec, 2),
                    "keyframe_frame": int(mid_sec * fps),
                    "keyframe_sec": mid_sec,
                    "cut_diff_score": 0.0,
                    "motion_score": avg_motion,
                    "peak_motion_score": peak_motion,
                })
            if not scenes and duration > 0:
                scenes.append({
                    "scene_idx": 1,
                    "start": 0.0,
                    "end": round(duration, 2),
                    "duration": round(duration, 2),
                    "keyframe_frame": int((duration * fps) // 2),
                    "keyframe_sec": round(duration / 2.0, 2),
                    "cut_diff_score": 0.0,
                    "motion_score": 0.1,
                    "peak_motion_score": 0.1,
                })
            return scenes

    # Fallback: OpenCV VideoCapture
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = total_frames / fps if total_frames > 0 else 0.0

    min_scene_frames = int(fps * min_scene_sec)
    scenes = []
    prev_hist = None
    prev_gray = None
    scene_start_frame = 0
    scene_start_sec = 0.0
    frame_idx = 0
    motion_accum = []
    sample_step = max(2, int(fps / probe_fps))
    limit_frames = max_frames_to_probe if max_frames_to_probe is not None else total_frames

    while cap.isOpened() and frame_idx < total_frames and frame_idx < limit_frames:
        if frame_idx % sample_step != 0:
            if not cap.grab():
                break
            frame_idx += 1
            continue
        ret, frame = cap.read()
        if not ret:
            break

        small = cv2.resize(frame, (320, 180))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
        cv2.normalize(hist, hist, 0, 1, cv2.NORM_MINMAX)

        is_cut = False
        diff_score = 0.0
        if prev_hist is not None and prev_gray is not None:
            corr = cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL)
            diff_score = 1.0 - max(0.0, corr)
            frame_diff = float(np.mean(np.abs(gray.astype(np.float32) - prev_gray.astype(np.float32)))) / 255.0
            motion_accum.append(frame_diff)
            if (diff_score > threshold or frame_diff > 0.40) and (frame_idx - scene_start_frame >= min_scene_frames):
                is_cut = True

        if is_cut or frame_idx >= total_frames - sample_step:
            scene_end_sec = round(frame_idx / fps, 2)
            avg_motion = round(min(1.0, float(np.mean(motion_accum)) * 4.0), 3) if motion_accum else 0.1
            peak_motion = round(min(1.0, float(np.max(motion_accum)) * 3.0), 3) if motion_accum else 0.1
            scenes.append({
                "scene_idx": len(scenes) + 1,
                "start": scene_start_sec,
                "end": scene_end_sec,
                "duration": round(scene_end_sec - scene_start_sec, 2),
                "keyframe_frame": int((scene_start_frame + frame_idx) // 2),
                "keyframe_sec": round(((scene_start_sec + scene_end_sec) / 2), 2),
                "cut_diff_score": round(diff_score, 3),
                "motion_score": avg_motion,
                "peak_motion_score": peak_motion,
            })
            scene_start_frame = frame_idx
            scene_start_sec = scene_end_sec
            motion_accum = []

        prev_hist = hist
        prev_gray = gray
        frame_idx += 1

    cap.release()
    if not scenes and duration > 0:
        scenes.append({
            "scene_idx": 1,
            "start": 0.0,
            "end": round(duration, 2),
            "duration": round(duration, 2),
            "keyframe_frame": int(total_frames // 2),
            "keyframe_sec": round(duration / 2, 2),
            "cut_diff_score": 0.0,
            "motion_score": 0.1,
            "peak_motion_score": 0.1,
        })
    return scenes


def analyze_frame_metrics(frame_bgr: np.ndarray) -> Dict[str, Any]:
    """Extract visual descriptors: lighting, color palette, texture complexity, face presence, and OCR layout."""
    h, w, _ = frame_bgr.shape
    hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)

    mean_val = float(np.mean(gray))
    std_val = float(np.std(gray))
    brightness = mean_val / 255.0
    contrast = std_val / 128.0

    sat_mean = float(np.mean(hsv[:, :, 1])) / 255.0
    hue_channel = hsv[:, :, 0]

    pink_mask = (hue_channel >= 140) & (hue_channel <= 170)
    cyan_mask = (hue_channel >= 85) & (hue_channel <= 130)
    golden_mask = (hue_channel >= 10) & (hue_channel <= 28)

    pink_pct = float(np.count_nonzero(pink_mask)) / max(1, h * w)
    cyan_pct = float(np.count_nonzero(cyan_mask)) / max(1, h * w)
    golden_pct = float(np.count_nonzero(golden_mask)) / max(1, h * w)

    lighting_style = "natural_balanced"
    if brightness < 0.35 and (pink_pct > 0.05 or cyan_pct > 0.08):
        lighting_style = "high_contrast_neon"
    elif golden_pct > 0.15 and brightness > 0.4:
        lighting_style = "warm_golden_hour"
    elif brightness < 0.28:
        lighting_style = "low_light_cinematic"
    elif sat_mean > 0.45:
        lighting_style = "vibrant_daylight"

    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    detail_score = min(1.0, lap_var / 500.0)

    top_strip = np.mean(gray[: max(1, int(h * 0.05)), :])
    bot_strip = np.mean(gray[min(h - 1, int(h * 0.95)):, :])
    is_letterboxed = bool(top_strip < 15 and bot_strip < 15)

    # Face detection on downscaled frame
    face_count = 0
    face_area_ratio = 0.0
    cascade = _get_face_cascade()
    if cascade is not None:
        sw = 480
        sh = max(60, int(h * (sw / max(1, w))))
        small_g = cv2.resize(gray, (sw, sh), interpolation=cv2.INTER_AREA)
        faces = cascade.detectMultiScale(small_g, scaleFactor=1.15, minNeighbors=4, minSize=(22, 22))
        face_count = len(faces)
        if face_count > 0:
            face_area_ratio = round(
                min(1.0, sum(fw * fh for (_, _, fw, fh) in faces) / max(1.0, float(sw * sh))),
                4,
            )

    # Fast Pass-1 OCR text-region cues
    ocr_layout = ocr.detect_text_regions(frame_bgr)

    return {
        "brightness": round(brightness, 3),
        "contrast": round(contrast, 3),
        "saturation": round(sat_mean, 3),
        "lighting_style": lighting_style,
        "detail_complexity": round(detail_score, 3),
        "is_letterboxed": is_letterboxed,
        "neon_aesthetic": bool(pink_pct + cyan_pct > 0.12),
        "golden_hour": bool(golden_pct > 0.15),
        "face_count": face_count,
        "face_area_ratio": face_area_ratio,
        "ocr_layout": ocr_layout,
    }


def classify_footage_type(scenes: List[Dict[str, Any]], total_duration: float) -> Dict[str, Any]:
    """Classify general shot pacing and framing style from visual scene metrics."""
    if not scenes:
        return {
            "type": "unclassified",
            "confidence": 0.5,
            "evidence": ["Insufficient scene data"],
        }

    scene_count = len(scenes)
    avg_scene_duration = total_duration / max(1, scene_count)
    evidence = []

    face_scenes = sum(1 for s in scenes if s.get("metrics", {}).get("face_count", 0) > 0)
    large_face_scenes = sum(1 for s in scenes if s.get("metrics", {}).get("face_area_ratio", 0.0) >= 0.04)
    slide_scenes = sum(1 for s in scenes if s.get("metrics", {}).get("ocr_layout", {}).get("has_slide_layout"))
    hud_scenes = sum(1 for s in scenes if s.get("metrics", {}).get("ocr_layout", {}).get("has_hud_corners"))
    letterbox_count = sum(1 for s in scenes if s.get("metrics", {}).get("is_letterboxed"))

    if slide_scenes >= max(1, int(scene_count * 0.3)):
        evidence.append(f"Presentation/slide text layout in {slide_scenes}/{scene_count} scenes")
        return {"type": "presentation_or_lecture", "confidence": 0.80, "evidence": evidence}

    if large_face_scenes >= max(1, int(scene_count * 0.45)):
        evidence.append(f"Prominent human speaker/face framing in {large_face_scenes}/{scene_count} scenes")
        return {"type": "talking_head_or_conversation", "confidence": 0.80, "evidence": evidence}

    if hud_scenes >= max(1, int(scene_count * 0.35)) and avg_scene_duration > 10.0:
        evidence.append(f"Corner HUD overlays and continuous takes (avg {avg_scene_duration:.1f}s/shot)")
        return {"type": "gameplay_capture", "confidence": 0.78, "evidence": evidence}

    if letterbox_count > (scene_count * 0.4) or avg_scene_duration < 4.5:
        evidence.append(f"Dynamic cut pacing (avg {avg_scene_duration:.1f}s/shot)")
        if letterbox_count > (scene_count * 0.4):
            evidence.append("Widescreen cinematic letterboxing detected")
        return {"type": "cinematic_or_edited_montage", "confidence": 0.75, "evidence": evidence}

    evidence.append(f"Continuous multi-scene video (avg {avg_scene_duration:.1f}s/shot, faces={face_scenes})")
    return {"type": "continuous_capture", "confidence": 0.70, "evidence": evidence}


VLM_ANALYSIS_PROMPT = """Analyze this video frame objectively. Return ONLY a valid, complete JSON object matching this schema:
{
  "subjects": ["visible people, speakers, players, characters, vehicles, or main objects"],
  "environment": ["setting (e.g., podcast studio, office, bedroom webcam, urban street, game world, stadium, lecture hall), time of day, lighting"],
  "visual_style": "one of: gameplay | webcam_and_gameplay | studio_podcast | interview | educational_slides | vlog | sports_broadcast | news_broadcast | cinematic_film | stage_entertainment",
  "ocr_text": ["any clearly legible on-screen text, headlines, chyrons, HUD labels, scores, or slide titles"],
  "emotion_cues": ["visible facial expressions or scene mood, e.g., laughing, excited, shocked, focused, calm, dramatic"],
  "graphics": ["camera framing, lighting quality, visual effects, or UI overlay observations"],
  "game_identification": "exact video game name ONLY if clearly a video game, otherwise 'none'",
  "action_summary": "1 concise, strictly factual sentence describing what is happening in the frame"
}
Constraints:
- Base everything strictly on observable visual evidence. Never invent events or assume a specific game unless visibly confirmed."""


def parse_vlm_response(raw_text: str) -> Optional[Dict[str, Any]]:
    """Parse and validate structured JSON output from Qwen3-VL."""
    if not raw_text or not raw_text.strip():
        return None
    raw_clean = raw_text.strip()
    if "```json" in raw_clean:
        raw_clean = raw_clean.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in raw_clean:
        raw_clean = raw_clean.split("```", 1)[1].split("```", 1)[0].strip()

    start = raw_clean.find("{")
    end = raw_clean.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None

    try:
        data = json.loads(raw_clean[start:end + 1])
        if not isinstance(data, dict):
            return None

        def _as_list(val: Any) -> List[str]:
            if isinstance(val, str):
                return [val.strip()] if val.strip() else []
            if isinstance(val, list):
                out = [str(x).strip() for x in val if str(x).strip()]
                return out
            return []

        clean_sub = _as_list(data.get("subjects") or data.get("visible_subjects"))
        clean_env = _as_list(data.get("environment"))
        clean_gfx = _as_list(data.get("graphics_and_lighting") or data.get("graphics"))
        clean_ocr = _as_list(data.get("ocr_text"))
        clean_emo = _as_list(data.get("emotion_cues"))
        visual_style = str(data.get("visual_style") or "").strip().lower()
        action = str(data.get("action_summary") or data.get("key_action") or data.get("visual_summary") or "").strip()
        game_id = str(data.get("game_identification") or "none").strip()

        if any(("{" in s or "}" in s) for s in clean_sub + clean_env + clean_gfx):
            return None
        if "{" in action or "}" in action:
            return None

        if not clean_sub and not clean_env and not clean_gfx and not action:
            return None

        return {
            "visible_subjects": clean_sub,
            "subjects": clean_sub,
            "environment": clean_env,
            "graphics": clean_gfx,
            "graphics_and_lighting": clean_gfx,
            "visual_style": visual_style,
            "ocr_text": clean_ocr,
            "emotion_cues": clean_emo,
            "game_identification": game_id,
            "action_summary": action,
            "key_action": action,
            "visual_summary": action,
            "raw_text": raw_text,
        }
    except Exception:
        return None


def _extract_keyframe_fast(video_path: Path, sec: float, out_path: Path, cap=None):
    """Extract a single frame rapidly via FFmpeg fast `-ss` input seek (~40ms even on 2h AV1) with OpenCV fallback."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        r = subprocess.run(
            [
                config.FFMPEG, "-y", "-v", "error",
                "-ss", f"{max(0.0, float(sec)):.3f}",
                "-i", str(video_path),
                "-frames:v", "1", "-q:v", "3", str(out_path),
            ],
            capture_output=True,
            timeout=10,
        )
        if r.returncode == 0 and out_path.exists() and out_path.stat().st_size > 200:
            frame = cv2.imread(str(out_path))
            if frame is not None:
                return frame
    except Exception:
        pass
    if cap is not None and cap.isOpened():
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, float(sec)) * 1000.0)
        ret, frame = cap.read()
        if ret and frame is not None:
            cv2.imwrite(str(out_path), frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            return frame
    return None


def analyze_video_vision(
    video_path: Path,
    progress_callback=None,
    vlm_model: Optional[str] = None,
    scenes: Optional[List[Dict[str, Any]]] = None,
    max_vlm_samples: int = 5,
    use_proxy: bool = True,
    heartbeat_cb=None,
    cancel_check=None,
) -> Dict[str, Any]:
    """Perform end-to-end vision analysis: scene cuts, lighting, face presence, OCR cues, and VLM semantics.
    Automatically uses a lightweight 480p proxy for long (>120s) high-res files so VLM/CV scans stay fast
    while preserving original-quality `video_path` metadata for final clip rendering.
    """
    video_path = Path(video_path)
    vision_dir = _ensure_vision_dir(video_path)

    src_info = probe_video_stream(video_path)
    analysis_path = video_path
    used_proxy = False
    if use_proxy and float(src_info.get("duration") or 0.0) > 120.0 and int(src_info.get("height") or 0) > 540:
        analysis_path, used_proxy = create_analysis_proxy(video_path, max_height=480, target_fps=15, only_if_cached=True)

    if not scenes:
        if progress_callback:
            progress_callback("Detecting video scene cuts and shot boundaries...", 10)
        scenes = detect_scenes(analysis_path, heartbeat_cb=heartbeat_cb, cancel_check=cancel_check)

    cap = cv2.VideoCapture(str(analysis_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = (total_frames / fps if total_frames > 0 else 0.0) or float(src_info.get("duration") or 0.0)

    sample_targets: List[Dict[str, Any]] = []
    for sc in scenes:
        sample_targets.append({
            "sec": sc["keyframe_sec"],
            "scene_idx": sc["scene_idx"],
            "is_primary": True,
            "scene_ref": sc,
        })
        sc_dur = sc["end"] - sc["start"]
        if sc_dur > 35.0:
            sub_step = 60.0
            cur_sec = sc["start"] + sub_step
            sub_count = 1
            while cur_sec < sc["end"] - 5.0:
                sample_targets.append({
                    "sec": round(cur_sec, 2),
                    "scene_idx": sc["scene_idx"],
                    "is_primary": False,
                    "sub_idx": sub_count,
                    "scene_ref": sc,
                })
                cur_sec += sub_step
                sub_count += 1

    # Cap total keyframe extractions on massive VODs to keep Pass-1 fast (still preserves uniform coverage)
    if len(sample_targets) > 28:
        step = len(sample_targets) / 28.0
        sample_targets = [sample_targets[int(i * step)] for i in range(28)]

    proc_mode = ai_local.get_processing_mode()
    total_samples = len(sample_targets)

    frame_cache: Dict[int, np.ndarray] = {}
    metrics_cache: Dict[int, Dict[str, Any]] = {}
    interest_scores: Dict[int, float] = {}

    for idx, target in enumerate(sample_targets, 1):
        if cancel_check and cancel_check():
            break
        kf_sec = target["sec"]
        kf_filename = f"sample_{idx:03d}_{int(kf_sec)}s.jpg"
        kf_path = vision_dir / kf_filename
        frame = _extract_keyframe_fast(analysis_path, kf_sec, kf_path, cap=cap)
        if frame is None:
            continue
        if heartbeat_cb:
            heartbeat_cb(duration, duration)
        target["kf_path"] = str(kf_path)
        metrics = analyze_frame_metrics(frame)
        metrics_cache[idx] = metrics
        frame_cache[idx] = frame

        sc = target["scene_ref"]
        score = 40.0
        score += min(20.0, metrics.get("detail_complexity", 0.3) * 25.0)
        score += min(15.0, metrics.get("contrast", 0.5) * 15.0)
        score += min(15.0, sc.get("motion_score", 0.1) * 25.0)
        score += min(15.0, sc.get("cut_diff_score", 0.0) * 30.0)
        if metrics.get("face_count", 0) > 0:
            score += 12.0
        if metrics.get("ocr_layout", {}).get("region_count", 0) >= 2:
            score += 10.0
        interest_scores[idx] = score

    cap.release()

    # Select top diverse samples across timeline for Pass-2 VLM inference
    vlm_target_indices = set()
    if proc_mode == ai_local.MODE_GENUINE_AI and interest_scores and ai_local.is_ollama_available():
        max_vlm = min(max_vlm_samples, len(sample_targets))
        # Ensure opening sample + highest-interest samples across timeline
        if 1 in interest_scores:
            vlm_target_indices.add(1)
        sorted_indices = sorted(interest_scores.keys(), key=lambda k: interest_scores[k], reverse=True)
        for k in sorted_indices:
            if len(vlm_target_indices) >= max_vlm:
                break
            vlm_target_indices.add(k)

    for idx, target in enumerate(sample_targets, 1):
        if idx not in frame_cache:
            continue
        sc = target["scene_ref"]
        kf_sec = target["sec"]
        kf_path = Path(target["kf_path"])
        frame = frame_cache[idx]
        metrics = metrics_cache[idx]

        if progress_callback:
            pct = 50 + int(50 * (idx / max(1, total_samples)))
            progress_callback(f"Analyzing visual frame {idx}/{total_samples} at {kf_sec}s ({proc_mode})...", pct)

        if target["is_primary"]:
            sc["keyframe_path"] = str(kf_path)

        obs = None
        if proc_mode == ai_local.MODE_GENUINE_AI and idx in vlm_target_indices:
            model_to_use = vlm_model or "qwen3-vl:4b"
            try:
                vlm_res = ai_local.run_vlm_inference(
                    image_path=kf_path,
                    prompt=VLM_ANALYSIS_PROMPT,
                    model=model_to_use,
                    stage="vision_analysis",
                    max_tokens=1400,
                    max_dim=576,
                )
                parsed_obs = parse_vlm_response(vlm_res.get("text", ""))
                if parsed_obs:
                    obs = {
                        "environmental_details": parsed_obs["environment"] or ["Observed environmental setting."],
                        "graphics_and_lighting": parsed_obs["graphics"] or ["Standard scene illumination and visual composition."],
                        "character_animations": parsed_obs["visible_subjects"] or ["Primary scene subjects."],
                        "vehicle_physics": [f"Observable action: {parsed_obs['action_summary']}"] if parsed_obs["action_summary"] else [],
                        "easter_eggs": [f"Detected text: {', '.join(parsed_obs['ocr_text'][:5])}"] if parsed_obs["ocr_text"] else [],
                        "cinematic_moments": [f"Visual sequence analyzed at {kf_sec:.1f}s"],
                        "educational_opportunities": [parsed_obs["action_summary"]] if parsed_obs["action_summary"] else [],
                        "visual_style": parsed_obs["visual_style"],
                        "ocr_text": parsed_obs["ocr_text"],
                        "emotion_cues": parsed_obs["emotion_cues"],
                        "action_summary": parsed_obs["action_summary"],
                        "confidence_level": 0.92,
                        "game_identification": parsed_obs["game_identification"],
                        "vlm_model": vlm_res.get("model"),
                        "vlm_latency_ms": vlm_res.get("latency_ms"),
                        "vlm_status": "success",
                        "mode": proc_mode,
                    }
            except Exception as e:
                log.warning(f"VLM inference fallback at {kf_sec:.1f}s: {e}")

        if obs is None:
            obs = _build_scene_observations(sc, metrics, frame)
            obs["mode"] = proc_mode

        if target["is_primary"]:
            sc["metrics"] = metrics
            sc["observations"] = obs
        else:
            sc.setdefault("sub_observations", []).append({
                "sec": kf_sec,
                "keyframe_path": str(kf_path),
                "metrics": metrics,
                "observations": obs,
            })

    classification = classify_footage_type(scenes, duration)

    result = {
        "video_file": str(video_path),
        "analysis_file": str(analysis_path),
        "analysis_proxy_used": used_proxy,
        "source_resolution": f"{src_info.get('width', 0)}x{src_info.get('height', 0)}",
        "duration": round(duration, 2),
        "total_scenes": len(scenes),
        "classification": classification,
        "scenes": scenes,
        "vision_cache_dir": str(vision_dir),
    }

    manifest_path = vision_dir / "vision_analysis.json"
    manifest_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def analyze_scenes_enriched(
    video_path: Path,
    scenes: List[Dict[str, Any]],
    work_dir: Optional[Path] = None,
    vlm_model: Optional[str] = None,
    max_vlm_samples: int = 4,
) -> List[Dict[str, Any]]:
    """Pass-2 selective deep analysis helper: extracts metrics, OCR layout, and optional Qwen3-VL
    visual observations ONLY for the passed subset of scenes without re-running scene detection.
    """
    if not scenes:
        return []
    video_path = Path(video_path)
    out_dir = Path(work_dir) if work_dir else (config.DATA / "vision_cache" / video_path.stem)
    out_dir.mkdir(parents=True, exist_ok=True)
    proc_mode = ai_local.get_processing_mode()
    can_vlm = (proc_mode == ai_local.MODE_GENUINE_AI and max_vlm_samples > 0 and ai_local.is_ollama_available())

    cap = cv2.VideoCapture(str(video_path))
    enriched: List[Dict[str, Any]] = []
    vlm_used = 0
    try:
        for idx, sc in enumerate(scenes, 1):
            sc_copy = dict(sc)
            kf_sec = float(sc_copy.get("keyframe_sec") or ((float(sc_copy["start"]) + float(sc_copy["end"])) / 2.0))
            kf_path = out_dir / f"sel_{idx:03d}_{int(kf_sec)}s.jpg"
            frame = _extract_keyframe_fast(video_path, kf_sec, kf_path, cap=cap)

            if frame is not None:
                sc_copy["keyframe_path"] = str(kf_path)
                metrics = analyze_frame_metrics(frame)
                obs = None
                if can_vlm and vlm_used < max_vlm_samples:
                    vlm_used += 1
                    try:
                        vlm_res = ai_local.run_vlm_inference(
                            image_path=kf_path,
                            prompt=VLM_ANALYSIS_PROMPT,
                            model=vlm_model or "qwen3-vl:4b",
                            stage="vision_pass2",
                            max_tokens=1400,
                            max_dim=576,
                        )
                        parsed_obs = parse_vlm_response(vlm_res.get("text", ""))
                        if parsed_obs:
                            obs = {
                                "environmental_details": parsed_obs["environment"] or ["Observed environmental setting."],
                                "graphics_and_lighting": parsed_obs["graphics"] or ["Standard scene illumination."],
                                "character_animations": parsed_obs["visible_subjects"] or ["Primary scene subjects."],
                                "vehicle_physics": [f"Observable action: {parsed_obs['action_summary']}"] if parsed_obs["action_summary"] else [],
                                "easter_eggs": [f"Detected text: {', '.join(parsed_obs['ocr_text'][:5])}"] if parsed_obs["ocr_text"] else [],
                                "visual_style": parsed_obs["visual_style"],
                                "ocr_text": parsed_obs["ocr_text"],
                                "emotion_cues": parsed_obs["emotion_cues"],
                                "action_summary": parsed_obs["action_summary"],
                                "confidence_level": 0.92,
                                "game_identification": parsed_obs["game_identification"],
                                "vlm_model": vlm_res.get("model"),
                                "vlm_status": "success",
                                "mode": proc_mode,
                            }
                    except Exception as ex:
                        log.warning(f"Pass-2 VLM skipped at {kf_sec:.1f}s: {ex}")
                if obs is None:
                    obs = _build_scene_observations(sc_copy, metrics, frame)
                    obs["mode"] = proc_mode
                sc_copy["metrics"] = metrics
                sc_copy["observations"] = obs
            enriched.append(sc_copy)
    finally:
        cap.release()
    return enriched


def get_clip_window_visual_evidence(
    video_path: Path,
    clip_start: float,
    clip_end: float,
    scenes: Optional[List[Dict[str, Any]]] = None,
    vlm_model: Optional[str] = None,
) -> Dict[str, Any]:
    """Ensure a selected clip window has verified visual evidence from within its bounds."""
    mid_sec = round((clip_start + clip_end) / 2.0, 2)
    best_obs = None
    best_dist = 999999.0

    if scenes:
        for sc in scenes:
            kf_sec = sc.get("keyframe_sec", sc.get("start", 0.0))
            if clip_start <= kf_sec <= clip_end:
                dist = abs(kf_sec - mid_sec)
                if dist < best_dist and sc.get("observations"):
                    best_dist = dist
                    best_obs = sc["observations"]
            for sub in sc.get("sub_observations", []):
                sub_sec = sub.get("sec", 0.0)
                if clip_start <= sub_sec <= clip_end:
                    dist = abs(sub_sec - mid_sec)
                    if dist < best_dist and sub.get("observations"):
                        best_dist = dist
                        best_obs = sub["observations"]

    if best_obs and best_dist <= 15.0:
        return best_obs

    video_path = Path(video_path)
    vision_dir = _ensure_vision_dir(video_path)
    kf_path = vision_dir / f"clip_window_{int(clip_start)}_{int(clip_end)}s.jpg"

    frame = _extract_keyframe_fast(video_path, mid_sec, kf_path)

    if frame is not None:
        metrics = analyze_frame_metrics(frame)
        proc_mode = ai_local.get_processing_mode()
        if proc_mode == ai_local.MODE_GENUINE_AI and ai_local.is_ollama_available():
            model = vlm_model or "qwen3-vl:4b"
            try:
                vlm_res = ai_local.run_vlm_inference(
                    image_path=kf_path,
                    prompt=VLM_ANALYSIS_PROMPT,
                    model=model,
                    stage="clip_window_vision",
                    max_tokens=1400,
                )
                parsed = parse_vlm_response(vlm_res.get("text", ""))
                if parsed:
                    return {
                        "environmental_details": parsed["environment"],
                        "graphics_and_lighting": parsed["graphics"],
                        "character_animations": parsed["visible_subjects"],
                        "vehicle_physics": [f"Observable action: {parsed['action_summary']}"] if parsed["action_summary"] else [],
                        "easter_eggs": [f"Detected text: {', '.join(parsed['ocr_text'][:5])}"] if parsed["ocr_text"] else [],
                        "visual_style": parsed["visual_style"],
                        "ocr_text": parsed["ocr_text"],
                        "emotion_cues": parsed["emotion_cues"],
                        "game_identification": parsed["game_identification"],
                        "action_summary": parsed["action_summary"],
                        "keyframe_path": str(kf_path),
                        "keyframe_sec": mid_sec,
                        "mode": proc_mode,
                    }
            except Exception as ex:
                log.warning(f"Clip window VLM skipped: {ex}")
        return _build_scene_observations({"duration": clip_end - clip_start}, metrics, frame)

    if scenes:
        return scenes[0].get("observations", {})
    return {}


def _build_scene_observations(scene: Dict[str, Any], metrics: Dict[str, Any], frame: np.ndarray) -> Dict[str, Any]:
    """Assemble neutral, factual computer-vision observations derived from frame metrics."""
    style = metrics.get("lighting_style", "natural_balanced")
    detail = metrics.get("detail_complexity", 0.3)
    neon = metrics.get("neon_aesthetic", False)
    golden = metrics.get("golden_hour", False)
    dur = scene.get("duration", 2.0)
    face_count = metrics.get("face_count", 0)
    ocr_layout = metrics.get("ocr_layout", {})

    env = []
    graphics = []
    subjects = []
    motion_notes = []
    text_notes = []
    cinematic = []

    if style == "high_contrast_neon" or neon:
        env.append("High-contrast night or indoor neon lighting with prominent cyan/magenta highlights.")
        graphics.append("Strong emissive color contrast and specular highlights.")
    elif style == "warm_golden_hour" or golden:
        env.append("Warm golden-hour or amber lighting across the frame.")
        graphics.append("Warm directional illumination and atmospheric tonal range.")
    elif style == "low_light_cinematic":
        env.append("Low-light indoor or evening scene composition.")
        graphics.append("Shadow-rich contrast profile.")
    elif style == "vibrant_daylight":
        env.append("Bright, high-saturation daytime or well-lit environment.")
        graphics.append("High color vibrancy and clear daylight exposure.")
    else:
        env.append("Balanced ambient lighting and clear subject visibility.")
        graphics.append("Standard tonal contrast and framing.")

    if face_count > 0:
        subjects.append(f"{face_count} human face(s) detected in frame.")
    else:
        subjects.append("Wide environmental or action composition without close-up frontal faces.")

    h_f, w_f = frame.shape[:2]
    try:
        lower_third = frame[int(h_f * 0.65):, :]
        gray_lt = cv2.cvtColor(lower_third, cv2.COLOR_BGR2GRAY)
        edges_lt = cv2.Canny(gray_lt, 40, 120)
        edge_density = float(np.count_nonzero(edges_lt)) / max(1, edges_lt.size)
    except Exception:
        edge_density = 0.05

    if scene.get("motion_score", 0.0) > 0.35 or edge_density > 0.08:
        motion_notes.append("Active foreground or camera motion detected.")
    else:
        motion_notes.append("Steady camera framing and stable visual composition.")

    if ocr_layout.get("has_slide_layout"):
        text_notes.append("Presentation slide or dense structured text layout detected.")
    elif ocr_layout.get("has_chyron"):
        text_notes.append("Lower-third headline or overlay banner detected.")
    elif ocr_layout.get("has_hud_corners"):
        text_notes.append("Corner HUD or broadcast scorebug indicators detected.")

    if dur < 2.5:
        cinematic.append(f"Fast editorial cut ({dur:.1f}s).")
    elif dur > 6.0:
        cinematic.append(f"Extended continuous take ({dur:.1f}s).")
    else:
        cinematic.append(f"Medium-length shot ({dur:.1f}s).")

    return {
        "environmental_details": env,
        "graphics_and_lighting": graphics,
        "character_animations": subjects,
        "vehicle_physics": motion_notes,
        "easter_eggs": text_notes,
        "cinematic_moments": cinematic,
        "educational_opportunities": [],
        "ocr_text": [],
        "emotion_cues": [],
        "game_identification": "none",
        "action_summary": f"{subjects[0]} {motion_notes[0]}",
        "confidence_level": round(0.70 + 0.15 * min(1.0, detail), 2),
    }


detect_scenes_opencv = detect_scenes
