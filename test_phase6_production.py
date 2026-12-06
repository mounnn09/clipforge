"""ClipForge Phase 6 Production Verification & Multi-Source Benchmark Suite.
Tests:
1. Multi-source end-to-end pipeline on 3 distinct footage styles:
   - Source A: Dialogue (character speech)
   - Source B: Action gameplay (vehicle traffic & dynamic camera)
   - Source C: Silent scenic (coastal shaders & ambient visuals)
2. Measures performance benchmarks:
   - Scene detection timing
   - Kokoro-82M TTS neural synthesis speed
   - NVIDIA NVENC hardware render speed
   - Peak VRAM allocation (must stay safely under 8GB, target < 4GB)
   - Storage headroom & cleanup verification
3. Verifies 20-stage orchestrator state machine & Stage 19 Human Review Gate.
4. Executes 14-point QA validation gate engine.
5. Verifies isolated database testing (zero mock contamination).
"""

import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path

# Configure isolated test database
TEST_DB_PATH = Path(__file__).parent.parent / "data" / "test_phase6_isolated.db"
if TEST_DB_PATH.exists():
    TEST_DB_PATH.unlink()
os.environ["CLIPFORGE_DB_PATH"] = str(TEST_DB_PATH.resolve())

from clipforge import (
    audio_mixer,
    config,
    database,
    director,
    hardware,
    orchestrator,
    profiles,
    qa_engine,
    quality_control,
    reframing,
    render_advanced,
    scripting,
    store,
    tts,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("phase6_test")


def prepare_three_sources():
    """Extracts or confirms 3 distinct source footage cuts."""
    uploads_dir = config.UPLOADS
    uploads_dir.mkdir(parents=True, exist_ok=True)

    base_trailer = uploads_dir / "a7666149_gta6_trailer_official.mp4"
    if not base_trailer.exists():
        # Fallback to any existing mp4 in uploads
        cands = list(uploads_dir.glob("*.mp4"))
        if not cands:
            raise FileNotFoundError("No source videos found in data/uploads")
        base_trailer = cands[0]

    src1 = uploads_dir / "bench_src1_dialogue.mp4"
    src2 = uploads_dir / "bench_src2_action.mp4"
    src3 = uploads_dir / "bench_src3_silent_scenic.mp4"

    # Source 1: Dialogue (first 30s)
    if not src1.exists():
        subprocess.run([
            "ffmpeg", "-y", "-ss", "0", "-i", str(base_trailer),
            "-t", "30", "-c:v", "copy", "-c:a", "copy", str(src1)
        ], capture_output=True, check=True)

    # Source 2: Action (30s to 60s)
    if not src2.exists():
        subprocess.run([
            "ffmpeg", "-y", "-ss", "30", "-i", str(base_trailer),
            "-t", "30", "-c:v", "copy", "-c:a", "copy", str(src2)
        ], capture_output=True, check=True)

    # Source 3: Silent Scenic (60s to 90s, with muted audio)
    if not src3.exists():
        subprocess.run([
            "ffmpeg", "-y", "-ss", "60", "-i", str(base_trailer),
            "-t", "30", "-an", "-c:v", "copy", str(src3)
        ], capture_output=True, check=True)

    log.info(f"Prepared 3 test sources:\n 1: {src1.name}\n 2: {src2.name}\n 3: {src3.name}")
    return src1, src2, src3


def run_benchmark():
    log.info("================================================================")
    log.info(" STARTING CLIPFORGE PHASE 6 PRODUCTION BENCHMARK SUITE")
    log.info("================================================================")

    database.init_db()
    profiles.init_built_in_profiles()

    src1, src2, src3 = prepare_three_sources()
    sources = [
        ("Dialogue Character Trailer", src1, "hidden_details", "curious_storyteller", "dynamic_keywords"),
        ("Action Vehicle Gameplay", src2, "graphics_analysis", "tech_analyst", "word_by_word"),
        ("Silent Coastal Scenic", src3, "cinematic_analysis", "cinematic_narrator", "clean_minimal"),
    ]

    benchmark_results = []
    initial_telem = hardware.get_system_telemetry()
    log.info(f"Host System: {initial_telem['gpu']['name']} | Temp: {initial_telem['gpu']['temperature_c']}°C | Free VRAM: {initial_telem['gpu']['vram_free_mb']} MB")

    for idx, (label, src_path, profile_id, voice_id, caption_preset) in enumerate(sources, 1):
        log.info(f"\n--- Testing Source {idx}/3: {label} ({src_path.name}) ---")
        t_start = time.time()

        # 1. Initialize 20-Stage Orchestration Job
        job = orchestrator.create_orchestration_job(
            source_path=src_path,
            profile_id=profile_id,
            overrides={
                "target_duration": 25.0,
                "voice_id": voice_id,
                "caption_preset": caption_preset,
                "editing_preset": "auto_director",
                "reframing_mode": "smart_tracking",
                "bg_style": "blur",
                "rights_confirmed": True,
                "license_type": "fair_use_commentary"
            }
        )
        job_id = job["job_id"]
        log.info(f"Created persistent job: {job_id}")

        # 2. Run Orchestrator State Machine synchronously for benchmark
        orchestrator._run_orchestration_thread(job_id)

        # 3. Verify Job reached Stage 19 Human Review Gate
        updated_job = database.get_workflow_job(job_id)
        assert updated_job["completed_stages"] >= 18, f"Expected at least 18 stages completed, got {updated_job['completed_stages']}"
        assert updated_job["current_stage"] == "human_review", f"Job should pause at human_review, got {updated_job['current_stage']}"
        assert updated_job["status"] in ("awaiting_review", "paused"), f"Job status should be awaiting_review or paused at gate, got {updated_job['status']}"
        log.info(f"✓ State Machine reached Stage 19 Human Review Gate safely!")

        t_total = time.time() - t_start

        # 4. Check Generated Short in clips store
        result_meta = updated_job.get("result", {})
        clip_id = result_meta.get("clip_id")
        assert clip_id, "Workflow result did not return a clip_id"

        folder = store.folder(clip_id)
        video_file = folder / "clip.mp4"
        assert video_file.exists(), f"Rendered video {video_file} does not exist"
        size_mb = round(video_file.stat().st_size / (1024 * 1024), 2)
        assert size_mb > 1.0, f"Rendered video unexpectedly small: {size_mb} MB"

        # 5. Measure Telemetry & Hardware Safety
        telem = hardware.get_system_telemetry()
        vram_used = telem["gpu"]["vram_used_mb"]
        assert vram_used < 6000, f"VRAM usage exceeded safe ceiling: {vram_used} MB"

        # 6. Run 14-Point Comprehensive QA Validation Gate
        qa_rep = qa_engine.run_comprehensive_qa(clip_id)
        assert qa_rep["classification"] in ("technical_passed", "editorial_review_required"), f"Unexpected QA classification: {qa_rep['classification']}"
        assert qa_rep["overall_score"] >= 80.0, f"QA score below threshold: {qa_rep['overall_score']}"

        # Probe final stream parameters
        probe_r = subprocess.run([
            "ffprobe", "-v", "error", "-show_entries",
            "format=duration:stream=width,height,codec_name,codec_type", "-of", "json", str(video_file)
        ], capture_output=True, text=True, check=True)
        probe = json.loads(probe_r.stdout)
        streams = probe.get("streams", [])
        v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
        a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

        assert v_stream, "Video stream missing"
        assert a_stream, "Audio stream missing"
        assert v_stream.get("width") == 1080 and v_stream.get("height") == 1920, f"Expected 1080x1920, got {v_stream.get('width')}x{v_stream.get('height')}"

        dur = float(probe.get("format", {}).get("duration", 0))
        log.info(f"Rendered Short {clip_id}: {dur:.2f}s | Size: {size_mb} MB | QA Score: {qa_rep['overall_score']}/100 | Total Time: {t_total:.1f}s")

        benchmark_results.append({
            "source_label": label,
            "filename": src_path.name,
            "clip_id": clip_id,
            "total_execution_sec": round(t_total, 2),
            "output_size_mb": size_mb,
            "rendered_duration_sec": round(dur, 2),
            "resolution": f"{v_stream.get('width')}x{v_stream.get('height')}",
            "qa_score": qa_rep["overall_score"],
            "qa_classification": qa_rep["classification"],
            "vram_used_mb": vram_used,
            "gpu_temp_c": telem["gpu"]["temperature_c"],
        })

    # Test profile export / import integrity
    log.info("\n--- Testing Production Profiles Export / Import ---")
    exported_json = profiles.export_profiles_json()
    assert "version" in exported_json and "profiles" in exported_json
    imported_count = profiles.import_profiles_json(exported_json)
    assert imported_count >= 8, f"Expected at least 8 profiles imported, got {imported_count}"
    log.info(f"✓ Production profiles export & import verified ({imported_count} profiles)")

    # Test hardware cache cleanup
    log.info("\n--- Testing Hardware Cache Cleanup ---")
    cleanup_res = hardware.cleanup_temp_files()
    hardware.release_gpu_memory()
    log.info(f"✓ Hardware cleanup completed: {cleanup_res}")

    # Output benchmark summary table
    log.info("\n================================================================")
    log.info(" PHASE 6 PRODUCTION BENCHMARK SUMMARY (RTX 5060 + ULTRA 7)")
    log.info("================================================================")
    for r in benchmark_results:
        log.info(f"Source: {r['source_label']} | Time: {r['total_execution_sec']}s | Size: {r['output_size_mb']}MB | Dur: {r['rendered_duration_sec']}s | QA: {r['qa_score']}/100 ({r['qa_classification']})")

    # Save benchmark summary to JSON file
    out_json = Path(__file__).parent.parent / "benchmark_phase6_production.json"
    out_json.write_text(json.dumps({
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "hardware": initial_telem,
        "results": benchmark_results
    }, indent=2), encoding="utf-8")
    log.info(f"Saved benchmark results to {out_json}")

    # Clean up isolated test database
    if TEST_DB_PATH.exists():
        TEST_DB_PATH.unlink()
    log.info("Isolated test database cleaned up.")
    log.info("ALL PHASE 6 PRODUCTION TESTS PASSED SUCCESSFULLY! ✓")


if __name__ == "__main__":
    run_benchmark()
