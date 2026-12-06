"""Phase 6 Verification Tests: Automatic Professional Video Editing."""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clipforge import audio, audio_mixer, config, director, gaming, reframing, render_advanced, vision


def _ffprobe_video_info(p: Path) -> dict:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "stream=codec_type,width,height,codec_name:format=duration",
        "-of", "json", str(p),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def test_reframing_speedup_and_restraint():
    print("[1/4] Testing fast sequential reframing speedup & restraint guard...")
    vid = ROOT / "data" / "uploads" / "a7666149_gta6_trailer_official.mp4"
    scenes = vision.detect_scenes(vid)
    t0 = time.time()
    plan = director.create_editing_plan(
        vid, 0.0, 20.0, scenes,
        script_data={"category": "gaming"},
        manual_overrides={"aspect_ratio": "9:16", "scene_aware_zoom": True},
    )
    dt = time.time() - t0
    print(f"  create_editing_plan(20s AV1): {dt:.2f}s (Phase 1 baseline was 21.38s), zooms={plan['zoom_instructions']}")
    assert dt < 12.0, f"Reframing plan still too slow: {dt:.2f}s"
    for z in plan["zoom_instructions"]:
        assert 1.0 <= z["zoom_factor"] <= 1.20

    # Verify excessive zoom guard triggers error
    bad_plan = dict(plan)
    bad_plan["zoom_instructions"] = [{"start_rel": 1.0, "end_rel": 4.0, "zoom_factor": 1.85}]
    failed = False
    try:
        director.validate_editing_plan(bad_plan)
    except director.EditingPlanValidationError:
        failed = True
    assert failed is True, "validate_editing_plan failed to reject excessive zoom=1.85"


def test_audio_cleanup_and_silence_plan():
    print("[2/4] Testing FFT noise reduction filter & category-aware silence trimming...")
    af = audio_mixer.build_solo_audio_filter(duration=20.0, noise_reduction=True)
    print(f"  Solo audio chain: {af}")
    assert "highpass=" in af and "afftdn=" in af and "loudnorm=" in af

    segs = [
        {"start": 0.5, "end": 4.0, "text": "Opening statement."},
        {"start": 9.5, "end": 15.0, "text": "Second point after long silent pause."},
    ]
    pod_plan = audio_mixer.build_silence_removal_plan(segs, 0.0, 18.0, category="podcasts", min_dead_gap_sec=1.8)
    cine_plan = audio_mixer.build_silence_removal_plan(segs, 0.0, 18.0, category="cinematic", min_dead_gap_sec=1.8)
    print(f"  Podcast silence trim: {pod_plan}")
    print(f"  Cinematic silence trim: {cine_plan}")
    assert pod_plan["should_trim"] is True and pod_plan["saved_seconds"] >= 3.0
    assert cine_plan["should_trim"] is False


def test_all_4_aspect_ratios_live_render():
    print("[3/4] Rendering real video outputs across 9:16, 16:9, 1:1, and 4:5...")
    vid = ROOT / "data" / "uploads" / "bench_src1_dialogue.mp4"
    aud = audio.transcribe_full(vid)
    scenes = vision.detect_scenes(vid)

    expected_dims = {
        "9:16": (1080, 1920),
        "16:9": (1920, 1080),
        "1:1": (1080, 1080),
        "4:5": (1080, 1350),
    }

    with tempfile.TemporaryDirectory() as td:
        for ar, (ew, eh) in expected_dims.items():
            plan = director.create_editing_plan(
                vid, 5.0, 12.0, scenes,
                script_data={"category": "gaming"},
                manual_overrides={"aspect_ratio": ar, "noise_reduction": True, "scene_aware_zoom": (ar == "9:16")},
            )
            out_p = Path(td) / f"out_{ar.replace(':', 'x')}.mp4"
            t0 = time.time()
            render_advanced.render_short_advanced(vid, plan, out_p, segments=aud["segments"])
            dt = time.time() - t0
            info = _ffprobe_video_info(out_p)
            v_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
            a_stream = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
            print(f"  Aspect {ar}: {v_stream['width']}x{v_stream['height']} rendered in {dt:.2f}s ({out_p.stat().st_size//1024} KB)")
            assert int(v_stream["width"]) == ew and int(v_stream["height"]) == eh
            assert a_stream is not None


def test_hud_aware_gaming_pip_render():
    print("[4/4] Rendering HUD-aware 9:16 gaming clip (minimap + webcam preservation)...")
    vid = ROOT / "data" / "sources" / "01a22ddb-3b40-75b2-ad40-608ee2f2cb09.mp4"
    if not vid.exists():
        vid = ROOT / "data" / "uploads" / "gta5_nocopyright_gameplay_6min.mp4"

    # Extract tiny 5s slice from webcam + gameplay region (~390..395s in Kick VOD)
    with tempfile.TemporaryDirectory() as td:
        slice_p = Path(td) / "kick_hud_5s.mp4"
        subprocess.run([
            config.FFMPEG, "-y", "-v", "error", "-ss", "390", "-t", "5", "-i", str(vid),
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(slice_p)
        ], check=True)
        hud_profile = {
            "has_hud": True,
            "webcam_detected": True,
            "protected_regions": [
                {"role": "minimap", "norm_box": {"x": 0.01, "y": 0.74, "w": 0.16, "h": 0.22}, "priority": "high"},
                {"role": "streamer_webcam", "norm_box": {"x": 0.76, "y": 0.01, "w": 0.23, "h": 0.24}, "priority": "high"},
            ],
        }
        plan = director.create_editing_plan(
            slice_p, 0.0, 5.0, [{"start": 0.0, "end": 5.0, "motion_score": 0.35}],
            script_data={"category": "gaming"},
            manual_overrides={"aspect_ratio": "9:16", "hud_profile": hud_profile, "has_speech": False},
        )
        assert plan["reframing"]["framing_mode"] == "hud_aware"
        out_p = Path(td) / "hud_9x16.mp4"
        render_advanced.render_short_advanced(slice_p, plan, out_p, segments=[])
        info = _ffprobe_video_info(out_p)
        v_st = next(s for s in info["streams"] if s["codec_type"] == "video")
        print(f"  HUD-aware 9:16 output verified: {v_st['width']}x{v_st['height']} ({out_p.stat().st_size//1024} KB)")
        assert int(v_st["width"]) == 1080 and int(v_st["height"]) == 1920


if __name__ == "__main__":
    test_reframing_speedup_and_restraint()
    test_audio_cleanup_and_silence_plan()
    test_all_4_aspect_ratios_live_render()
    test_hud_aware_gaming_pip_render()
    print("\nALL PHASE 6 AUTOMATIC PROFESSIONAL EDITING TESTS PASSED!")
