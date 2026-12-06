"""Phase 3 Verification Tests: Advanced Gaming Content Understanding."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clipforge import audio, gaming, understanding, vision


def test_12_gaming_moment_types():
    print("[1/6] Testing all 12 gaming moment types...")
    # Craft grounded test snippets exercising each of the 12 moment types
    cases = [
        ("unexpected_event", "No way! An explosion out of nowhere!", [{"timestamp": 5.0, "type": "sudden_impact_or_explosion", "delta_db": 14.0}], 0.6, {}),
        ("funny_interaction", "Haha what the hell, setting that tiger free was hilarious", [{"timestamp": 5.0, "type": "laughter_or_reaction", "delta_db": 10.0}], 0.3, {}),
        ("dramatic_scene", "Commander, please stop your car! We are surrounded by police.", [], 0.5, {}),
        ("cinematic_transition", "Rockstar Games presents Vice City skyline aerial reveal", [], 0.3, {"is_letterboxed": True, "saturation": 0.4}),
        ("high_speed_driving", "Full throttle supercar highway drift chase at high speed", [], 0.85, {}),
        ("environmental_detail", "Vice City ocean beach neon lighting and palm trees", [], 0.2, {"saturation": 0.45}),
        ("player_reaction", "Oh yes! I love it, let's go chat clip it!", [{"timestamp": 5.0, "type": "laughter_or_reaction", "delta_db": 9.0}], 0.4, {"face_count": 1}),
        ("story_revelation", "Do you know why you're here? Bad luck I guess. Trust.", [], 0.25, {}),
        ("unusual_mechanics", "The fact that you can actually hijack a 747 glitch physics logic", [], 0.5, {}),
        ("visually_impressive", "Stunning golden sunset skyline reflections over ocean aerial shot", [], 0.3, {"saturation": 0.48}),
        ("discovery_or_surprise", "I actually discovered a hidden easter egg behind the airport!", [], 0.3, {}),
        ("multiplayer_interaction", "Wait who won? Hey crew how would we go about this mission? Let's go!", [], 0.4, {}),
    ]

    for expected_type, text, events, motion, extra_m in cases:
        scenes = [{
            "start": 0.0, "end": 12.0, "motion_score": motion, "peak_motion_score": motion,
            "metrics": extra_m,
            "observations": {"action_summary": text},
        }]
        aud = {
            "transcript": text,
            "segments": [{"start": 2.0, "end": 8.0, "text": text}],
            "audio_events": {
                "events": events,
                "vocal_excitement_peaks": [{"timestamp": 5.0, "excitement": 0.72}] if extra_m.get("face_count") else [],
                "timeline_bins": [],
            },
        }
        types, _, reason = gaming._classify_window_moments(0.0, 12.0, scenes, aud)
        print(f"  expected={expected_type:24s} -> detected={types}")
        assert expected_type in types, f"Missing {expected_type} in {types} ({reason})"


def test_false_positive_rejection():
    print("[2/6] Testing rejection of repetitive driving & uniform loud noise & menus...")
    # Case A: Repetitive high-speed driving (motion=0.75, zero speech, zero impacts)
    scenes_drv = [{"start": 10.0, "end": 42.0, "motion_score": 0.75, "peak_motion_score": 0.85, "observations": {}}]
    aud_drv = {"segments": [], "audio_events": {"events": [], "vocal_excitement_peaks": [], "timeline_bins": [{"t": t, "db": -18.0} for t in range(10, 42, 4)]}}
    chk_drv = gaming.assess_false_positive_chaos(10.0, 40.0, scenes_drv, aud_drv, "")
    print(f"  Repetitive driving: {chk_drv}")
    assert chk_drv["is_false_positive_noise"] is True
    assert chk_drv["noise_type"] == "repetitive_driving_filler"

    # Case B: Sustained uniform loud noise without reaction/contrast
    bins_loud = [{"t": float(t), "db": -16.0 + (t % 2) * 1.2} for t in range(0, 20)]
    scenes_chaos = [{"start": 0.0, "end": 20.0, "motion_score": 0.30, "observations": {}}]
    aud_chaos = {"segments": [], "audio_events": {"events": [], "vocal_excitement_peaks": [], "timeline_bins": bins_loud}}
    chk_chaos = gaming.assess_false_positive_chaos(0.0, 20.0, scenes_chaos, aud_chaos, "")
    print(f"  Uniform loud chaos: {chk_chaos}")
    assert chk_chaos["is_false_positive_noise"] is True
    assert chk_chaos["noise_type"] == "sustained_uncontextualized_chaos"

    # Case C: Pause/Quit/OBS idle screen
    scenes_menu = [{"start": 20.0, "end": 60.0, "motion_score": 0.05, "observations": {"ocr_text": ["quit", "Are you sure you want to quit Grand Theft Auto V?"]}}]
    chk_menu = gaming.assess_false_positive_chaos(20.0, 50.0, scenes_menu, {"segments": [], "audio_events": {}}, "Pause menu checking settings")
    print(f"  Menu idle: {chk_menu}")
    assert chk_menu["is_false_positive_noise"] is True
    assert chk_menu["noise_type"] == "menu_or_setup_idle"


def test_pre_during_post_arc():
    print("[3/6] Testing pre-setup -> during -> post-payoff temporal boundaries...")
    scenes = [
        {"start": 0.0, "end": 12.0, "motion_score": 0.25},
        {"start": 12.0, "end": 24.0, "motion_score": 0.60},
        {"start": 24.0, "end": 35.0, "motion_score": 0.40},
    ]
    aud = {
        "segments": [
            {"start": 8.0, "end": 12.5, "text": "Wait watch what happens if I drive over this ramp!"},
            {"start": 16.0, "end": 21.0, "text": "Oh no no no! That actually worked!"},
        ],
        "audio_events": {"events": [{"timestamp": 14.5, "type": "sudden_impact_or_explosion"}]},
    }
    arc = gaming.compute_pre_during_post_arc(
        peak_time=14.5, event_start=13.5, event_end=15.5,
        total_duration=40.0, scenes=scenes, audio_data=aud,
    )
    print(f"  Arc: {arc}")
    assert arc["start"] <= 8.0, f"Started too late, clipped setup dialogue: {arc}"
    assert arc["end"] >= 21.0, f"Ended before payoff dialogue finished: {arc}"
    assert arc["captures_setup"] is True and arc["captures_payoff"] is True


def test_hud_profile_and_footage_guard():
    print("[4/6] Testing HUD geometry detection & GTA VI non-validation guard...")
    scenes = [{
        "start": 0.0, "end": 15.0, "motion_score": 0.35,
        "metrics": {
            "face_count": 1, "face_center_x": 0.85, "face_center_y": 0.14,
            "ocr_layout": {
                "has_hud_corners": True,
                "boxes": [{"x": 0.02, "y": 0.78, "w": 0.16, "h": 0.18}],
            },
        },
        "observations": {"visual_style": "webcam_and_gameplay", "game_identification": "Grand Theft Auto V"},
    }]
    hud = gaming.detect_gaming_hud_profile(scenes)
    roles = {r["role"] for r in hud["protected_regions"]}
    print(f"  HUD roles={roles} mode={hud['recommended_9_16_mode']}")
    assert "minimap" in roles and "streamer_webcam" in roles

    trailer_class = gaming.classify_gaming_footage_type(
        [{"metrics": {"is_letterboxed": True, "ocr_layout": {"has_hud_corners": False}, "face_count": 0}, "observations": {"visual_style": "cinematic_film", "ocr_text": ["ROCKSTAR GAMES PRESENTS"], "game_identification": "Grand Theft Auto VI"}}],
        {"transcript": "Do you know why you're here? Bad luck I guess."},
        metadata={"title": "GTA VI Official Trailer 1", "filename": "a7666149_gta6_trailer_official.mp4"},
    )
    print(f"  Trailer guard: {trailer_class}")
    assert trailer_class["is_promotional_trailer"] is True
    assert trailer_class["gta6_gameplay_validated"] is False


def test_eval_dataset():
    print("[5/6] Evaluating Phase 3 detector against gaming_eval_dataset.json...")
    res = gaming.evaluate_gaming_dataset()
    print(f"  Eval metrics: {res}")
    assert res["gta6_gameplay_validated"] is False
    assert res["recall"] >= 0.75, f"Low recall: {res}"
    assert res["negative_noise_rejection_rate"] >= 0.99, f"Failed to suppress negative noise: {res}"
    assert res["mean_boundary_iou"] >= 0.45, f"Low boundary IoU: {res}"
    assert res["setup_and_payoff_preserved_rate"] >= 0.70, f"Truncated setup/payoff: {res}"


def test_real_media_gaming_pipeline():
    print("[6/6] Running analyze_gaming_content on real GTA VI Trailer 1 & GTA V gameplay window...")
    trailer = ROOT / "data" / "uploads" / "a7666149_gta6_trailer_official.mp4"
    aud_t = audio.transcribe_full(trailer)
    sc_t = vision.detect_scenes(trailer)
    res_t = gaming.analyze_gaming_content(sc_t, aud_t, metadata={"title": "GTA 6 Official Trailer 1"})
    print(f"  Trailer moments={len(res_t['detected_moments'])} | gta6_validated={res_t['gta6_gameplay_validated']} | top={res_t['detected_moments'][0]['event_types'] if res_t['detected_moments'] else None}")
    assert len(res_t["detected_moments"]) >= 1
    assert res_t["gta6_gameplay_validated"] is False

    gta5 = ROOT / "data" / "uploads" / "gta5_nocopyright_gameplay_6min.mp4"
    pcm_g = audio.extract_pcm_audio(gta5, start_sec=0, duration_sec=165)
    aud_g = audio.transcribe_full(gta5, audio_samples=pcm_g)
    res_g = gaming.analyze_gaming_content(
        [{"start": 0.0, "end": 35.0, "motion_score": 0.70}, {"start": 35.0, "end": 82.0, "motion_score": 0.63}, {"start": 82.0, "end": 135.0, "motion_score": 0.70}, {"start": 135.0, "end": 162.0, "motion_score": 0.74}],
        aud_g,
        metadata={"title": "GTA V Gameplay"},
        total_duration=165.0,
    )
    print(f"  GTA V gameplay moments={len(res_g['detected_moments'])}, rejected_noise={len(res_g['rejected_noise_windows'])}")
    assert len(res_g["detected_moments"]) >= 1


if __name__ == "__main__":
    test_12_gaming_moment_types()
    test_false_positive_rejection()
    test_pre_during_post_arc()
    test_hud_profile_and_footage_guard()
    test_eval_dataset()
    test_real_media_gaming_pipeline()
    print("\nALL PHASE 3 GAMING INTELLIGENCE TESTS PASSED!")
