"""Phase 4 Verification Tests: Smart Clip Selection Engine."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clipforge import audio, ranking, vision


def test_10_criteria_and_non_virality():
    print("[1/5] Testing all 10 ranking criteria & non-virality disclaimer...")
    scenes = [
        {"start": 0.0, "end": 4.0, "motion_score": 0.65, "metrics": {"contrast": 0.6, "detail_complexity": 0.5, "neon_aesthetic": True}, "observations": {"action_summary": "Neon opening cut"}},
        {"start": 4.0, "end": 18.0, "motion_score": 0.30, "metrics": {"contrast": 0.55, "detail_complexity": 0.4}, "observations": {"action_summary": "Dialogue showcase"}},
    ]
    aud = {
        "transcript": "Why did this scene change everything? Because every detail reacts dynamically.",
        "segments": [
            {"start": 0.4, "end": 5.5, "text": "Why did this scene change everything?"},
            {"start": 6.0, "end": 16.5, "text": "Because every reflection and street detail reacts dynamically to lighting."},
        ],
        "audio_events": {
            "events": [{"timestamp": 1.2, "type": "audio_intensity_jump", "delta_db": 10.5}],
            "vocal_excitement_peaks": [{"timestamp": 2.0, "excitement": 0.7}],
            "timeline_bins": [{"t": 2.0, "db": -16.0}, {"t": 10.0, "db": -22.0}],
        },
        "emotion_cues": {"reaction_cues": [{"start": 1.0, "end": 3.0, "type": "surprise", "intensity": 0.8}]},
    }
    res = ranking.score_candidate_window(0.0, 18.0, scenes, aud, category="gaming")
    print(f"  Score={res['score']} bucket={res['duration_bucket']} dims={list(res['dimensions'].keys())}")
    assert set(res["dimensions"].keys()) == set(ranking.RANKING_DIMENSIONS)
    assert len(res["dimensions"]) == 10
    assert res["duration_bucket"] == "micro"
    assert res["is_virality_guarantee"] is False
    assert "not a guaranteed" in res["disclaimer"].lower() or "rather than guaranteed virality" in res["disclaimer"].lower()
    assert len(res["explanation"]) > 15


def test_dynamic_duration_buckets():
    print("[2/5] Testing dynamic duration buckets (micro 10-20s, standard 20-45s, story 45-90s)...")
    # Build 120s video containing a crisp 14s micro punchline, a 30s standard bit, and a 55s deep story arc
    scenes = [
        {"start": 0.0, "end": 14.0, "motion_score": 0.7, "metrics": {"contrast": 0.6}},
        {"start": 14.0, "end": 22.0, "motion_score": 0.1, "metrics": {"contrast": 0.4}},
        {"start": 25.0, "end": 55.0, "motion_score": 0.4, "metrics": {"contrast": 0.6}},
        {"start": 62.0, "end": 117.0, "motion_score": 0.35, "metrics": {"contrast": 0.6}},
    ]
    aud = {
        "segments": [
            {"start": 0.5, "end": 4.0, "text": "Wait what just exploded on that bridge?!"},
            {"start": 5.0, "end": 13.0, "text": "Oh my god the truck launched right into orbit!"},
            {"start": 26.0, "end": 38.0, "text": "Let me break down the three principles of reliable distributed queues."},
            {"start": 39.0, "end": 53.0, "text": "First, persist every state transition on disk so restarts never lose work."},
            {"start": 63.0, "end": 90.0, "text": "Back when we launched our first product, everything crashed during peak load and we had to rebuild the storage layer overnight."},
            {"start": 91.0, "end": 115.0, "text": "Here is the complete postmortem showing how idempotent retries saved the entire platform."},
        ],
        "audio_events": {
            "events": [{"timestamp": 2.0, "type": "sudden_impact_or_explosion", "delta_db": 15.0}],
            "timeline_bins": [{"t": t, "db": -18.0 if t % 4 else -24.0} for t in range(0, 120, 4)],
        },
    }
    clips = ranking.find_optimal_clips(scenes, aud, total_duration=120.0, max_clips=4, category="educational", min_score=35.0)
    buckets = {c["duration_bucket"] for c in clips}
    durs = [c["duration"] for c in clips]
    print(f"  Selected durations={durs} buckets={buckets}")
    assert len(clips) >= 2
    assert len(buckets) >= 2, f"Forced identical clip durations instead of dynamic buckets: {durs}"


def test_category_adaptive_scoring():
    print("[3/5] Testing category-adaptive weight sensitivity...")
    w_gaming = ranking.get_adaptive_weights("gaming")
    w_podcast = ranking.get_adaptive_weights("podcasts")
    print(f"  Gaming vis={w_gaming['visual_interest']} narr={w_gaming['narrative_completeness']}")
    print(f"  Podcast vis={w_podcast['visual_interest']} narr={w_podcast['narrative_completeness']} audio={w_podcast['audio_clarity']}")
    assert w_gaming["visual_interest"] > w_podcast["visual_interest"]
    assert w_podcast["narrative_completeness"] > w_gaming["visual_interest"]
    assert abs(sum(w_gaming.values()) - 1.0) < 0.02
    assert abs(sum(w_podcast.values()) - 1.0) < 0.02


def test_duplicate_and_overlap_removal():
    print("[4/5] Testing temporal & semantic duplicate removal...")
    scenes = [{"start": float(i * 15), "end": float((i + 1) * 15), "motion_score": 0.5} for i in range(4)]
    # Segments 0..15s and 30..45s are near-identical looped repeats!
    repeated = "This exact repeated hook script talks about testing duplicate semantic phrase filtering across clips today."
    aud = {
        "segments": [
            {"start": 1.0, "end": 14.0, "text": repeated},
            {"start": 16.0, "end": 29.0, "text": "Meanwhile an unrelated secondary discussion covers audio normalization and GPU encoding benchmarks."},
            {"start": 31.0, "end": 44.0, "text": repeated},
        ],
        "audio_events": {"events": [], "timeline_bins": []},
    }
    clips = ranking.find_optimal_clips(scenes, aud, total_duration=60.0, max_clips=3, min_duration=10.0, max_duration=20.0, min_score=30.0)
    print(f"  Clips after temporal+semantic dedup: {[(c['start'], c['end']) for c in clips]}")
    for i in range(len(clips)):
        for j in range(i + 1, len(clips)):
            iou = ranking.calculate_temporal_iou(clips[i]["start"], clips[i]["end"], clips[j]["start"], clips[j]["end"])
            assert iou <= 0.15, f"Overlapping duplicate clips returned: {iou}"
            sim = ranking._semantic_similarity(clips[i]["transcript_snippet"], clips[j]["transcript_snippet"])
            assert sim <= 0.72, f"Semantic duplicate clips returned: sim={sim}"


def test_real_video_ranking():
    print("[5/5] Running Phase 4 ranking on real dialogue & gaming footage...")
    vid = ROOT / "data" / "uploads" / "a7666149_gta6_trailer_official.mp4"
    aud = audio.transcribe_full(vid)
    scenes = vision.detect_scenes(vid)
    clips = ranking.find_optimal_clips(scenes, aud, total_duration=90.0, max_clips=3, category="gaming")
    for idx, c in enumerate(clips, 1):
        print(f"  Clip {idx}: {c['start']}..{c['end']}s ({c['duration']}s, {c['duration_bucket']}) score={c['score']} | {c['explanation']}")
        assert 10.0 <= c["duration"] <= 90.0
        assert c["is_virality_guarantee"] is False
    assert len(clips) >= 1


if __name__ == "__main__":
    test_10_criteria_and_non_virality()
    test_dynamic_duration_buckets()
    test_category_adaptive_scoring()
    test_duplicate_and_overlap_removal()
    test_real_video_ranking()
    print("\nALL PHASE 4 SMART CLIP SELECTION TESTS PASSED!")
