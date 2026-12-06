"""Phase 2 Verification Tests:
1. Faster-Whisper CUDA DLL discovery + verified execution (no silent cublas64_12 crash!)
2. Spectral audio event detection & emotion/reaction cues
3. OCR Pass-1 text-region detection (chyron, corner HUD, slide layout)
4. FFmpeg-accelerated scene detection speedup check vs Phase 1 baseline
5. 10-category classifier across synthetic & real multimodal profiles
6. End-to-end analyze_multimodal_content on real video assets (dialogue, silent scenic, gaming/stream)
"""
import os
import sys
import time
import tempfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clipforge import ai_local, audio, ocr, understanding, vision


def test_whisper_fix_and_audio_events():
    print("[1/5] Testing Faster-Whisper CUDA/CPU fix & audio events...")
    vid = ROOT / "data" / "uploads" / "bench_src1_dialogue.mp4"
    assert vid.exists(), f"Missing {vid}"

    t0 = time.time()
    a_res = audio.transcribe_full(vid)
    dt = time.time() - t0
    print(f"  transcribe_full: {dt:.2f}s | device={a_res.get('whisper_device')} | has_speech={a_res['has_speech']} | lang={a_res.get('detected_language')} | text='{a_res['transcript'][:90]}'")
    assert a_res["has_speech"] is True, f"Whisper still failed: {a_res.get('error')}"
    assert len(a_res["segments"]) >= 1
    assert "error" not in a_res

    # Test silent video handling
    silent_vid = ROOT / "data" / "uploads" / "bench_src3_silent_scenic.mp4"
    a_sil = audio.transcribe_full(silent_vid)
    assert a_sil["has_speech"] is False
    assert a_sil["audio_events"]["is_silent"] is True

    # Test synthetic spectral events (low-freq impact + speech-band burst)
    sr = audio.SR
    sig = np.zeros(sr * 6, dtype=np.float32)
    t = np.linspace(0, 1.0, sr, endpoint=False)
    # 2.5s-3.5s: low frequency explosion/impact
    sig[int(2.5 * sr):int(3.5 * sr)] = 0.6 * np.sin(2 * np.pi * 80 * t) + 0.2 * np.random.randn(sr).astype(np.float32)
    ev = audio.analyze_audio_events(sig, 6.0)
    assert ev["has_audio"] is True
    assert len(ev["events"]) >= 1, f"Expected spectral impact event, got {ev}"
    print(f"  Spectral audio event detection OK: {[e['type'] for e in ev['events']]}")


def test_ocr_text_region_detector():
    print("[2/5] Testing OCR Pass-1 text-region detector...")
    # Create synthetic frame with lower-third chyron and corner HUD
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame[:] = (35, 35, 40)
    cv2.rectangle(frame, (80, 560), (900, 650), (240, 240, 240), -1)
    cv2.putText(frame, "BREAKING NEWS: LIVE MARKET UPDATE", (100, 620), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (10, 10, 10), 3)
    cv2.putText(frame, "HP 100  SCORE 42", (40, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)

    res = ocr.detect_text_regions(frame)
    print(f"  OCR regions={res['region_count']} density={res['text_density']} chyron={res['has_chyron']} hud={res['has_hud_corners']}")
    assert res["region_count"] >= 2
    assert res["text_density"] > 0.005
    assert res["has_chyron"] is True
    assert res["has_hud_corners"] is True


def test_scene_detection_speedup():
    print("[3/5] Testing FFmpeg-accelerated scene detection speedup...")
    vid = ROOT / "data" / "uploads" / "bench_src1_dialogue.mp4"
    t0 = time.time()
    scenes = vision.detect_scenes(vid)
    dt = time.time() - t0
    print(f"  30s AV1 detect_scenes: {len(scenes)} scenes in {dt:.2f}s (Phase 1 baseline was 29.15s)")
    assert len(scenes) >= 3
    assert dt < 12.0, f"Scene detection too slow: {dt:.2f}s"


def test_all_10_category_classifications():
    print("[4/5] Testing 10-category video classifier...")
    base_audio = {
        "transcript": "",
        "segments": [],
        "dialogue_context": {"speech_duration_ratio": 0.6},
        "audio_events": {"events": [], "music_ratio": 0.1},
    }

    cases = [
        ("gaming", [{"duration": 20, "motion_score": 0.4, "metrics": {"face_count": 0, "face_area_ratio": 0.0, "ocr_layout": {"has_hud_corners": True}}, "observations": {"visual_style": "gameplay", "game_identification": "Grand Theft Auto V"}}], "insane gta gameplay mission chase", {"title": "GTA V Free Roam"}),
        ("podcasts", [{"duration": 30, "motion_score": 0.05, "metrics": {"face_count": 2, "face_area_ratio": 0.10, "ocr_layout": {}}, "observations": {"visual_style": "studio_podcast"}}], "welcome back to the podcast episode with our guest today", {"title": "Episode 42 Podcast"}),
        ("interviews", [{"duration": 15, "motion_score": 0.08, "metrics": {"face_count": 2, "face_area_ratio": 0.08, "ocr_layout": {}}, "observations": {"visual_style": "interview"}}], "tell me about your early life? what was the hardest question you answered?", {"title": "Exclusive Interview Q&A"}),
        ("educational", [{"duration": 25, "motion_score": 0.05, "metrics": {"face_count": 1, "face_area_ratio": 0.03, "ocr_layout": {"has_slide_layout": True}}, "observations": {"visual_style": "educational_slides"}}], "in this tutorial step by step we explain how the algorithm works because", {"title": "Python Algorithms Explained"}),
        ("vlogs", [{"duration": 10, "motion_score": 0.35, "metrics": {"face_count": 1, "face_area_ratio": 0.05, "ocr_layout": {}}, "observations": {"visual_style": "vlog"}}], "morning routine day in the life travel vlog walking outside", {"title": "Tokyo Travel Vlog"}),
        ("sports", [{"duration": 8, "motion_score": 0.55, "metrics": {"face_count": 0, "face_area_ratio": 0.0, "ocr_layout": {"has_hud_corners": True}}, "observations": {"visual_style": "sports_broadcast"}}], "what a goal in the championship stadium match!", {"title": "Champions League Highlights"}),
        ("entertainment", [{"duration": 8, "motion_score": 0.25, "metrics": {"face_count": 1, "face_area_ratio": 0.06, "ocr_layout": {}}, "observations": {"visual_style": "stage_entertainment"}}], "comedy standup hilarious prank laugh reaction", {"title": "Comedy Reaction Show"}),
        ("business", [{"duration": 25, "motion_score": 0.05, "metrics": {"face_count": 1, "face_area_ratio": 0.06, "ocr_layout": {}}, "observations": {"visual_style": "talking_head"}}], "startup revenue growth profit finance ceo valuation marketing strategy", {"title": "SaaS Founder Growth Lessons"}),
        ("cinematic", [{"duration": 3.0, "motion_score": 0.30, "metrics": {"face_count": 0, "face_area_ratio": 0.0, "is_letterboxed": True, "ocr_layout": {}}, "observations": {"visual_style": "cinematic_film"}}], "", {"title": "Alpine Sunrise 4K Film"}),
        ("news_and_commentary", [{"duration": 15, "motion_score": 0.08, "metrics": {"face_count": 1, "face_area_ratio": 0.05, "ocr_layout": {"has_chyron": True}}, "observations": {"visual_style": "news_broadcast"}}], "breaking news report update announced economy headline commentary", {"title": "Evening News Report"}),
    ]

    for expected_cat, scs, tx, meta in cases:
        aud = dict(base_audio)
        aud["transcript"] = tx
        if expected_cat == "cinematic":
            aud["dialogue_context"] = {"speech_duration_ratio": 0.0}
            aud["audio_events"] = {"events": [], "music_ratio": 0.75}
        res = understanding.classify_video_category(scs, aud, metadata=meta, use_llm=False)
        print(f"  Expected={expected_cat:20s} -> Got={res['category']:20s} (conf={res['confidence']})")
        assert res["category"] == expected_cat, f"Expected {expected_cat}, got {res['category']} ({res['scores']})"
        assert res["strategy"]["category"] == expected_cat


def test_multimodal_end_to_end():
    print("[5/5] Testing end-to-end multimodal analysis on real assets...")
    # Test in genuine_ai if Ollama available, and verify non-GTA classification on Kick stream slice!
    prev = ai_local.get_processing_mode()
    try:
        # 1. GTA 6 trailer clip (dialogue + cinematic trailer)
        vid_trailer = ROOT / "data" / "uploads" / "bench_src1_dialogue.mp4"
        res1 = understanding.analyze_multimodal_content(
            vid_trailer,
            ai_mode=ai_local.MODE_GENUINE_AI if ai_local.is_ollama_available() else ai_local.MODE_BASIC_HEURISTIC,
            metadata={"title": "GTA 6 Official Trailer 1"},
            max_vlm_samples=2,
            unload_after=True,
        )
        print(f"  Trailer -> cat={res1['category']} (sec={res1['secondary_category']}, conf={res1['category_confidence']}), timeline_segs={len(res1['timeline_segments'])}, lang={res1['detected_language']}")
        assert res1["category"] in ("gaming", "cinematic")
        assert len(res1["timeline_segments"]) >= 3

        # 2. Check genuine non-GTA Kick Just Chatting stream slice (extract 30s around 285s where speech exists)
        kick_src = ROOT / "data" / "sources" / "01a22ddb-3b40-75b2-ad40-608ee2f2cb09.mp4"
        if kick_src.exists():
            import subprocess
            tmp_kick = ROOT / "data" / "tts_cache" / "_test_kick_30s.mp4"
            subprocess.run([
                "ffmpeg", "-y", "-v", "error", "-ss", "285", "-t", "30",
                "-i", str(kick_src), "-c", "copy", str(tmp_kick)
            ], check=True)
            res2 = understanding.analyze_multimodal_content(
                tmp_kick,
                ai_mode=ai_local.MODE_GENUINE_AI if ai_local.is_ollama_available() else ai_local.MODE_BASIC_HEURISTIC,
                metadata={"title": "My first stream.", "categories": ["Just Chatting"], "uploader": "akshbhayani"},
                max_vlm_samples=2,
                unload_after=True,
            )
            tmp_kick.unlink(missing_ok=True)
            print(f"  Kick Stream -> cat={res2['category']} (conf={res2['category_confidence']}), evidence={res2['category_evidence']}")
            assert res2["category"] in ("vlogs", "entertainment", "podcasts", "interviews", "gaming")
            # Crucial check: must NOT classify as cinematic GTA 6 trailer!
            assert res2["category"] != "cinematic", f"Misclassified Kick Just Chatting stream as cinematic: {res2}"
    finally:
        ai_local.set_processing_mode(prev)


if __name__ == "__main__":
    test_whisper_fix_and_audio_events()
    test_ocr_text_region_detector()
    test_scene_detection_speedup()
    test_all_10_category_classifications()
    test_multimodal_end_to_end()
    print("\nALL PHASE 2 VERIFICATION TESTS PASSED!")
