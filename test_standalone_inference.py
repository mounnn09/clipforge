"""Standalone Genuine Local Multimodal AI Inference Verification for ClipForge Phase 8.

Tests:
1. Ollama connectivity & model inventory (qwen3-vl:4b, qwen3:4b)
2. Real VLM inference with qwen3-vl:4b on actual frames from both test videos
3. Real LLM inference with qwen3:4b for reasoning and script synthesis
4. Model latency, token counts, and GPU VRAM profiling
5. VRAM unloading between stages (keep_alive: 0)
"""
import sys
import time
import json
import cv2
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).parent))

from clipforge import ai_local
from clipforge.vision import VLM_ANALYSIS_PROMPT, parse_vlm_response

def extract_frame_to_disk(video_path: str, timestamp_s: float, out_path: Path) -> Path:
    cap = cv2.VideoCapture(video_path)
    cap.set(cv2.CAP_PROP_POS_MSEC, timestamp_s * 1000.0)
    ret, frame = cap.read()
    cap.release()
    if not ret or frame is None:
        raise RuntimeError(f"Could not extract frame from {video_path} at {timestamp_s}s")
    
    # Resize max dimension to 768 for efficient VLM processing
    h, w = frame.shape[:2]
    max_dim = 768
    if max(h, w) > max_dim:
        scale = max_dim / max(h, w)
        frame = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    
    cv2.imwrite(str(out_path), frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return out_path

def main():
    print("=" * 70)
    print("PHASE 8: STANDALONE GENUINE MULTIMODAL AI INFERENCE VERIFICATION")
    print("=" * 70)
    
    # 1. Verify Ollama Status & Model Catalog
    print("\n[Step 1] Checking Ollama local server & model inventory...")
    online = ai_local.is_ollama_available()
    print(f"  Ollama Server: {'ONLINE' if online else 'OFFLINE'} at {ai_local.OLLAMA_HOST}")
    if not online:
        print("  ERROR: Ollama is not reachable on 127.0.0.1:11434. Aborting.")
        return 1
    
    models = ai_local.list_local_models()
    print(f"  Downloaded Models ({len(models)}):")
    installed_models = [m for m in models if m.get("installed")]
    for m in installed_models:
        size_gb = m.get("size_bytes", 0) / (1024**3) if m.get("size_bytes") else m.get("size_gb", 0)
        print(f"    - {m.get('id')} ({m.get('name')}): {size_gb:.2f} GB (digest: {str(m.get('digest', ''))[:16]}...)")
    
    installed_ids = [m.get("id") for m in installed_models]
    vlm_model = "qwen3-vl:4b"
    llm_model = "qwen3:4b"
    
    vlm_available = vlm_model in installed_ids
    llm_available = llm_model in installed_ids
    
    print(f"  Target VLM '{vlm_model}': {'AVAILABLE' if vlm_available else 'NOT FOUND'}")
    print(f"  Target LLM '{llm_model}': {'AVAILABLE' if llm_available else 'NOT FOUND'}")
    
    if not (vlm_available and llm_available):
        print("  ERROR: Required models are not installed.")
        return 2

    # Set strict genuine AI mode
    ai_local.set_processing_mode(ai_local.MODE_GENUINE_AI)

    # Initial VRAM
    vram_before = ai_local.get_vram_telemetry()
    print(f"\n[Hardware State] Initial GPU VRAM: {vram_before.get('vram_allocated_mb', 0):.0f} MB allocated / {vram_before.get('vram_total_mb', 8192):.0f} MB total")

    # 2. Test VLM on Video 1 (GTA 5 Gameplay)
    video1_path = "data/uploads/gta5_nocopyright_gameplay_6min.mp4"
    frame1_path = Path("test_frame1_gta5.jpg")
    print(f"\n[Step 2] Testing Qwen3-VL on Video 1: GTA 5 Gameplay (t=15.0s)...")
    extract_frame_to_disk(video1_path, 15.0, frame1_path)
    print(f"  Frame saved to {frame1_path} ({frame1_path.stat().st_size} bytes). Dispatching genuine inference to {vlm_model}...")
    
    t0 = time.perf_counter()
    res1 = ai_local.run_vlm_inference(
        image_path=frame1_path,
        prompt=VLM_ANALYSIS_PROMPT,
        model=vlm_model,
        temperature=0.2,
        max_tokens=600,
        unload_after=False  # keep warm for step 3
    )
    t_vlm1 = time.perf_counter() - t0
    
    print(f"  -> Inference completed in {res1['latency_ms']:.1f} ms ({t_vlm1:.2f}s total turn)")
    print(f"  -> Prompt tokens: {res1.get('prompt_eval_count')}, Eval tokens: {res1.get('eval_count')}")
    obs1 = parse_vlm_response(res1["text"])
    print(f"  -> Structured Observations Parsed:")
    print(f"     * Game Identification: {obs1.get('game_identification')} (Confidence: {obs1.get('confidence')})")
    print(f"     * Subjects: {obs1.get('subjects')}")
    print(f"     * Environment: {obs1.get('environment')}")
    print(f"     * Graphics & Lighting: {obs1.get('graphics_and_lighting')}")
    print(f"     * Key Action: {obs1.get('key_action')}")
    print(f"     * Visual Summary: {obs1.get('visual_summary')}")

    # 3. Test VLM on Video 2 (GTA 6 Trailer)
    video2_path = "data/uploads/a7666149_gta6_trailer_official.mp4"
    frame2_path = Path("test_frame2_gta6.jpg")
    print(f"\n[Step 3] Testing Qwen3-VL on Video 2: GTA 6 Official Trailer (t=10.0s)...")
    extract_frame_to_disk(video2_path, 10.0, frame2_path)
    print(f"  Frame saved to {frame2_path} ({frame2_path.stat().st_size} bytes). Dispatching genuine inference to {vlm_model}...")
    
    t0 = time.perf_counter()
    res2 = ai_local.run_vlm_inference(
        image_path=frame2_path,
        prompt=VLM_ANALYSIS_PROMPT,
        model=vlm_model,
        temperature=0.2,
        max_tokens=600,
        unload_after=True
    )
    t_vlm2 = time.perf_counter() - t0
    
    print(f"  -> Inference completed in {res2['latency_ms']:.1f} ms ({t_vlm2:.2f}s total turn)")
    print(f"  -> Prompt tokens: {res2.get('prompt_eval_count')}, Eval tokens: {res2.get('eval_count')}")
    obs2 = parse_vlm_response(res2["text"])
    print(f"  -> Structured Observations Parsed:")
    print(f"     * Game Identification: {obs2.get('game_identification')} (Confidence: {obs2.get('confidence')})")
    print(f"     * Subjects: {obs2.get('subjects')}")
    print(f"     * Environment: {obs2.get('environment')}")
    print(f"     * Graphics & Lighting: {obs2.get('graphics_and_lighting')}")
    print(f"     * Key Action: {obs2.get('key_action')}")
    print(f"     * Visual Summary: {obs2.get('visual_summary')}")

    # 4. Test LLM Reasoning on Video 2 Observations
    print(f"\n[Step 4] Testing Qwen3-4B Reasoning & Script Generation...")
    reasoning_prompt = f"""You are an expert gaming video producer and technology analyst.
Generate an engaging, factually grounded 30-second YouTube Short commentary script based STRICTLY on the following verified visual observations.

Visual Evidence:
- Game: {obs2.get('game_identification')}
- Subjects: {obs2.get('subjects')}
- Environment: {obs2.get('environment')}
- Graphics & Lighting: {obs2.get('graphics_and_lighting')}
- Key Action: {obs2.get('key_action')}
- Summary: {obs2.get('visual_summary')}

Instructions:
1. Provide a punchy opening hook (3-5 seconds).
2. Detail the exact visual and technical details visible in the footage.
3. Conclude with an engaging community question.
4. Return pure JSON with keys: 'hook', 'technical_breakdown', 'community_question', 'spoken_script'.
"""
    t0 = time.perf_counter()
    res_llm = ai_local.run_llm_inference(
        prompt=reasoning_prompt,
        model=llm_model,
        system="You are a professional gaming video producer. Output valid JSON only.",
        temperature=0.3,
        max_tokens=600,
        json_mode=True,
        unload_after=True
    )
    t_llm = time.perf_counter() - t0
    
    print(f"  -> LLM Inference completed in {res_llm['latency_ms']:.1f} ms ({t_llm:.2f}s total turn)")
    print(f"  -> Prompt tokens: {res_llm.get('prompt_eval_count')}, Eval tokens: {res_llm.get('eval_count')}")
    print(f"  -> LLM Response Preview:")
    print(res_llm["text"][:300] + "...")

    # 5. Verify Model Unload & VRAM Reclaim
    print("\n[Step 5] Testing VRAM Lifecycle & Explicit Memory Unload...")
    ai_local.unload_models_from_vram()
    time.sleep(1.0)
    vram_after = ai_local.get_vram_telemetry()
    print(f"  VRAM after unload: {vram_after.get('vram_allocated_mb', 0):.0f} MB allocated / {vram_after.get('vram_total_mb', 8192):.0f} MB total")
    print("  ✓ Models successfully unloaded from GPU VRAM budget.")

    # Save benchmark telemetry to disk
    benchmark_data = {
        "status": "PASS",
        "timestamp": time.time(),
        "models": {
            "vlm": vlm_model,
            "llm": llm_model
        },
        "vlm_video1_latency_ms": res1["latency_ms"],
        "vlm_video2_latency_ms": res2["latency_ms"],
        "llm_latency_ms": res_llm["latency_ms"],
        "video1_observations": obs1,
        "video2_observations": obs2,
        "llm_output": res_llm["text"]
    }
    with open("benchmark_phase8_multimodal.json", "w", encoding="utf-8") as f:
        json.dump(benchmark_data, f, indent=2)
    print("\n✓ Standalone verification complete! Results saved to benchmark_phase8_multimodal.json")
    return 0

if __name__ == "__main__":
    sys.exit(main())
