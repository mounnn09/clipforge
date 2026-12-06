"""Unit test: Verify that audience retention scoring produces a realistic, nuanced distribution
across deliberately poor, moderate, and exceptional video examples (resolving the 98/100 clustering).
"""
from clipforge import quality_control


def test_retention_calibration():
    # 1. High Quality Short (Prime candidate)
    plan_exceptional = {
        "duration": 30.0,
        "clip_start": 0.0,
        "clip_end": 30.0,
        "source_video": "source_a.mp4",
        "has_narration": True,
        "hook_overlay": {"text": "LOOK AT THIS LIGHTING", "start_rel": 0.4},
        "reframing": {
            "framing_mode": "smart_tracking",
            "scene_segments": [{"start": 0, "end": 3}, {"start": 3, "end": 7}, {"start": 7, "end": 11},
                               {"start": 11, "end": 15}, {"start": 15, "end": 19}, {"start": 19, "end": 23},
                               {"start": 23, "end": 27}, {"start": 27, "end": 30}],  # ~3.75s per cut
        },
        "zoom_instructions": [{"zoom_factor": 1.08}],
        "annotations": [{"type": "badge"}],
        "audio_adjustments": {"fade_out_sec": 0.4},
    }
    res_exceptional = quality_control.evaluate_audience_retention(plan_exceptional, existing_clips=[])
    score_exceptional = res_exceptional["retention_index"]
    print(f"1. Exceptional Short Score: {score_exceptional}/100 ({res_exceptional['quality_tier']})")
    assert 86.0 <= score_exceptional <= 94.0, f"Expected 86-94, got {score_exceptional}"

    # 2. Moderate Overlap Short (25% overlap)
    existing = [{"id": "other_1", "source_file": "source_b.mp4", "start": 0.0, "end": 15.0}]
    plan_overlap = {
        "duration": 30.0,
        "clip_start": 7.5,  # 7.5s overlap with other_1 (7.5 / 30 = 25% overlap)
        "clip_end": 37.5,
        "source_video": "source_b.mp4",
        "has_narration": True,
        "hook_overlay": {"text": "HIDDEN DETAILS FOUND", "start_rel": 0.5},
        "reframing": {
            "framing_mode": "smart_tracking",
            "scene_segments": [{"start": 7.5, "end": 11}, {"start": 11, "end": 15}, {"start": 15, "end": 20},
                               {"start": 20, "end": 25}, {"start": 25, "end": 30}, {"start": 30, "end": 37.5}],
        },
        "zoom_instructions": [{"zoom_factor": 1.06}],
        "annotations": [],
        "audio_adjustments": {"fade_out_sec": 0.3},
    }
    res_overlap = quality_control.evaluate_audience_retention(plan_overlap, existing_clips=existing)
    score_overlap = res_overlap["retention_index"]
    print(f"2. Moderate Overlap Score: {score_overlap}/100 ({res_overlap['quality_tier']})")
    assert 68.0 <= score_overlap <= 78.0, f"Expected 68-78, got {score_overlap}"
    assert score_overlap < score_exceptional, "Overlap short must score lower than unique short"

    # 3. Delayed Hook Short (Hook at 3.5s)
    plan_delayed = dict(plan_exceptional)
    plan_delayed["hook_overlay"] = {"text": "LATE HOOK", "start_rel": 3.5}
    res_delayed = quality_control.evaluate_audience_retention(plan_delayed, existing_clips=[])
    score_delayed = res_delayed["retention_index"]
    print(f"3. Delayed Hook Score: {score_delayed}/100 ({res_delayed['quality_tier']})")
    assert 76.0 <= score_delayed <= 86.0, f"Expected 76-86, got {score_delayed}"
    assert score_delayed < score_exceptional

    # 4. Stagnant Single-Shot Short (No cuts, no zoom, 30s wide)
    plan_stagnant = {
        "duration": 30.0,
        "clip_start": 0.0,
        "clip_end": 30.0,
        "source_video": "source_c.mp4",
        "has_narration": False,
        "hook_overlay": {},  # No hook
        "reframing": {"framing_mode": "center", "scene_segments": [{"start": 0, "end": 30}]},  # 1 continuous 30s cut
        "zoom_instructions": [],
        "annotations": [],
        "audio_adjustments": {},
    }
    res_stagnant = quality_control.evaluate_audience_retention(plan_stagnant, existing_clips=[])
    score_stagnant = res_stagnant["retention_index"]
    print(f"4. Stagnant Short Score: {score_stagnant}/100 ({res_stagnant['quality_tier']})")
    assert 30.0 <= score_stagnant <= 52.0, f"Expected 30-52, got {score_stagnant}"

    # 5. Excessive Duplication Short (>60% overlap)
    existing_dup = [{"id": "other_dup", "source_file": "source_d.mp4", "start": 0.0, "end": 30.0}]
    plan_dup = dict(plan_exceptional)
    plan_dup["source_video"] = "source_d.mp4"
    plan_dup["clip_start"] = 5.0
    plan_dup["clip_end"] = 35.0  # 25s overlap / 30s = 83% overlap!
    res_dup = quality_control.evaluate_audience_retention(plan_dup, existing_clips=existing_dup)
    score_dup = res_dup["retention_index"]
    print(f"5. Severe Duplication Score: {score_dup}/100 ({res_dup['quality_tier']})")
    assert 55.0 <= score_dup <= 72.0, f"Expected 55-72, got {score_dup}"

    # 6. Terrible Disorienting Short (cuts < 0.8s, dead air, no hook)
    plan_terrible = {
        "duration": 30.0,
        "clip_start": 0.0,
        "clip_end": 30.0,
        "source_video": "source_e.mp4",
        "has_narration": False,
        "hook_overlay": {},
        "reframing": {
            "framing_mode": "center",
            "scene_segments": [{"start": i*0.8, "end": (i+1)*0.8} for i in range(37)],  # rapid cuts
        },
        "zoom_instructions": [],
        "annotations": [],
        "audio_adjustments": {},
    }
    audio_dead_air = {"audio_events": {"silence_periods": [{"start": 0.0, "end": 15.0}]}}  # 50% dead air
    res_terrible = quality_control.evaluate_audience_retention(plan_terrible, audio_data=audio_dead_air, existing_clips=[])
    score_terrible = res_terrible["retention_index"]
    print(f"6. Terrible Short Score: {score_terrible}/100 ({res_terrible['quality_tier']})")
    assert 30.0 <= score_terrible <= 40.0, f"Expected 30-40, got {score_terrible}"

    print("\n>>> RETENTION SCORING CALIBRATION VERIFIED! Natural range: 30.0 - 92.0 <<<")


if __name__ == "__main__":
    test_retention_calibration()
