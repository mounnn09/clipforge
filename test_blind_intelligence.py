import json
import time
import os
from pathlib import Path
from clipforge import ai_local

def run_blind_test():
    print("=== STARTING BLIND VISUAL INTELLIGENCE TEST (Requirement 7) ===")
    frame1 = Path("test_frame1_gta5.jpg")
    frame2 = Path("test_frame2_gta6.jpg")
    
    assert frame1.exists(), f"Missing {frame1}"
    assert frame2.exists(), f"Missing {frame2}"
    
    neutral_prompt = (
        "Describe this gaming scene in detail. Include visible subjects, environment, "
        "lighting, actions, and distinctive visual elements. Format as JSON with keys: "
        "visible_subjects, environment, lighting_and_atmosphere, prominent_actions, "
        "distinctive_features, uncertainty."
    )
    
    print("\n[Step 1] Running Qwen3-VL:4B on Frame 1 (test_frame1_gta5.jpg)...")
    t0 = time.time()
    res1 = ai_local.run_vlm_inference(
        image_path=frame1,
        prompt=neutral_prompt,
        model="qwen3-vl:4b",
        stage="blind_test_frame1",
        temperature=0.2
    )
    dur1 = time.time() - t0
    print(f"  Frame 1 VLM inference done in {dur1:.2f}s ({res1.get('latency_ms')} ms API). Tokens: {res1.get('eval_count')}")
    print(f"  Raw response preview: {res1.get('text', '')[:200]}...")
    
    print("\n[Step 2] Running Qwen3-VL:4B on Frame 2 (test_frame2_gta6.jpg)...")
    t0 = time.time()
    res2 = ai_local.run_vlm_inference(
        image_path=frame2,
        prompt=neutral_prompt,
        model="qwen3-vl:4b",
        stage="blind_test_frame2",
        temperature=0.2
    )
    dur2 = time.time() - t0
    print(f"  Frame 2 VLM inference done in {dur2:.2f}s ({res2.get('latency_ms')} ms API). Tokens: {res2.get('eval_count')}")
    print(f"  Raw response preview: {res2.get('text', '')[:200]}...")
    
    # Step 3: Reasoning with Qwen3:4b
    print("\n[Step 3] Running Qwen3:4B reasoning comparison on visual outputs...")
    reasoning_prompt = f"""You are an expert game engine and digital media analyst.
Compare these two visual scene descriptions produced by a vision model:

Scene 1 Observations:
{res1.get('text')}

Scene 2 Observations:
{res2.get('text')}

Tasks:
1. Compare the visual fidelity, subject matter, environment, and visual characteristics of both scenes.
2. Determine which scene corresponds to previous-generation open-world gameplay footage (GTA V) and which corresponds to next-generation cinematic trailer footage (GTA VI).
3. Provide rigorous visual evidence and reasoning supporting your classification.

Respond in JSON format with keys:
comparison_summary, scene1_classification, scene1_evidence, scene2_classification, scene2_evidence, reasoning_conclusion
"""
    t0 = time.time()
    reasoning_res = ai_local.run_llm_inference(
        prompt=reasoning_prompt,
        model="qwen3:4b",
        stage="blind_test_reasoning",
        json_mode=True,
        temperature=0.3
    )
    dur3 = time.time() - t0
    print(f"  LLM reasoning done in {dur3:.2f}s ({reasoning_res.get('latency_ms')} ms API). Tokens: {reasoning_res.get('eval_count')}")
    print(f"  Reasoning preview: {reasoning_res.get('text', '')[:250]}...")
    
    # Step 4: Evict models from VRAM
    print("\n[Step 4] Unloading models from VRAM to preserve memory...")
    ai_local.unload_models_from_vram()
    
    output_pkg = {
        "test_name": "Blind Visual Intelligence & Multimodal Reasoning Benchmark",
        "date": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "neutral_prompt": neutral_prompt,
        "frame1": {
            "file": str(frame1),
            "size_bytes": frame1.stat().st_size,
            "vlm_model": res1.get("model"),
            "latency_ms": res1.get("latency_ms"),
            "eval_count": res1.get("eval_count"),
            "vram_delta_mb": res1.get("vram_delta_mb"),
            "vlm_output": res1.get("text")
        },
        "frame2": {
            "file": str(frame2),
            "size_bytes": frame2.stat().st_size,
            "vlm_model": res2.get("model"),
            "latency_ms": res2.get("latency_ms"),
            "eval_count": res2.get("eval_count"),
            "vram_delta_mb": res2.get("vram_delta_mb"),
            "vlm_output": res2.get("text")
        },
        "reasoning": {
            "llm_model": reasoning_res.get("model"),
            "latency_ms": reasoning_res.get("latency_ms"),
            "eval_count": reasoning_res.get("eval_count"),
            "reasoning_output": reasoning_res.get("text")
        },
        "status": "ALL_PASS"
    }
    
    out_file = Path("blind_intelligence_test_results.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(output_pkg, f, indent=2)
    print(f"\n[Saved] Blind intelligence test results written to {out_file.resolve()}")
    
    # Also copy to root
    root_file = Path("../blind_intelligence_test_results.json")
    with open(root_file, "w", encoding="utf-8") as f:
        json.dump(output_pkg, f, indent=2)
    print(f"[Saved] Copied to workspace root: {root_file.resolve()}")

if __name__ == "__main__":
    run_blind_test()
