"""Phase 8 Verification Tests: Hardware Discovery, Multi-Pass Inference & GPU Optimization."""
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clipforge import hardware, optimizer, vision


def test_runtime_hardware_probe_and_profile():
    print("[1/4] Testing runtime GPU/CPU/RAM/NVENC/NVDEC capability probe...")
    caps = hardware.probe_runtime_capabilities(refresh=True)
    print(f"  Caps: cuda={caps['cuda_available']}, nvenc_h264={caps['nvenc_h264']}, nvdec={caps['nvdec_cuda']}, ct2_types={caps['ct2_cuda_compute_types']}, gpu={caps['gpu'].get('name')}")
    assert caps["cpu_logical_cores"] >= 4
    assert caps["ram_total_gb"] >= 16.0
    assert caps["cuda_available"] is True
    assert caps["nvenc_h264"] is True
    assert caps["nvdec_cuda"] is True

    # Profile scales sampling fps down as video gets longer
    p_short = hardware.select_inference_profile(60.0)
    p_long = hardware.select_inference_profile(1200.0)
    print(f"  Short profile fps={p_short['scene_sample_fps']} ctype={p_short['whisper_compute_type']} | Long profile fps={p_long['scene_sample_fps']}")
    assert p_short["scene_sample_fps"] > p_long["scene_sample_fps"]


def test_long_video_gpu_scene_decode_speedup():
    print("[2/4] Measuring NVDEC/FFmpeg scene detection on 408s GTA V gameplay vs Phase 1 baseline (35.24s)...")
    vid = ROOT / "data" / "uploads" / "gta5_nocopyright_gameplay_6min.mp4"
    t0 = time.time()
    scenes = vision.detect_scenes(vid, sample_fps=1.5)
    dt = time.time() - t0
    print(f"  408s 720p60 detect_scenes: {len(scenes)} scenes in {dt:.2f}s (Phase 1 OpenCV baseline was 35.24s)")
    assert len(scenes) >= 5
    assert dt < 22.0, f"Long video scene detection did not achieve expected speedup: {dt:.2f}s"


def test_three_pass_selective_vlm_pipeline():
    print("[3/4] Running 3-Pass selective pipeline (Pass 1 parallel -> Pass 2 selective VLM -> Pass 3 NVENC render)...")
    vid = ROOT / "data" / "uploads" / "a7666149_gta6_trailer_official.mp4"
    res = optimizer.run_three_pass_analysis(
        vid,
        metadata={"title": "GTA VI Official Trailer 1"},
        max_clips=2,
        aspect_ratio="9:16",
        use_vlm_pass2=True,
        max_pass2_vlm_scenes=2,
        unload_after=True,
    )
    tel = res["telemetry"]
    print(f"  Telemetry: {tel}")
    assert tel["total_scenes_detected"] >= 10
    assert tel["vlm_scenes_inspected"] <= 2
    assert tel["vlm_scenes_skipped_by_selectivity"] >= 8
    assert len(res["selected_clips"]) >= 1

    with tempfile.TemporaryDirectory() as td:
        render_res = optimizer.render_top_clip_pass3(res, Path(td), clip_index=0, aspect_ratio="9:16")
        out_p = Path(render_res["output_path"])
        print(f"  Pass 3 render: {out_p.name} ({out_p.stat().st_size//1024} KB) in {render_res['pass3_render_s']}s")
        assert out_p.exists() and out_p.stat().st_size > 100000


def test_long_av_parallel_pass1_timing():
    print("[4/4] Measuring Pass-1 parallel speed (scenes + Whisper) on 30s AV1 clip...")
    vid = ROOT / "data" / "uploads" / "bench_src1_dialogue.mp4"
    res = optimizer.run_three_pass_analysis(
        vid,
        metadata={"title": "Benchmark Dialogue 30s"},
        max_clips=1,
        use_vlm_pass2=False,
    )
    tel = res["telemetry"]
    print(f"  30s AV1 Pass 1 parallel time={tel['pass1_global_parallel_s']}s (sequential baseline Whisper(8.2s)+OpenCV(29.15s) was ~37s+)")
    assert tel["pass1_global_parallel_s"] < 12.0


if __name__ == "__main__":
    test_runtime_hardware_probe_and_profile()
    test_long_video_gpu_scene_decode_speedup()
    test_three_pass_selective_vlm_pipeline()
    test_long_av_parallel_pass1_timing()
    print("\nALL PHASE 8 PERFORMANCE & GPU OPTIMIZATION TESTS PASSED!")
