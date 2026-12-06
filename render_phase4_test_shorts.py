"""Render 3 distinct Phase 4 Shorts with original AI narration, multi-speaker commentary,
karaoke captions, and sidechain audio ducking.
Short 1: Graphics Analysis (Solo, Tech Analyst, dynamic keywords captions)
Short 2: Hidden Details Breakdown (Dual-Speaker Q&A, Storyteller + Analyst, bold gaming captions)
Short 3: Silent Source Footage (Solo, Energetic Commentator, full audio track synthesized)
"""
import json
import logging
import time
from pathlib import Path

from clipforge import (
    audio_mixer,
    captions,
    config,
    director,
    quality_control,
    reframing,
    render_advanced,
    scripting,
    store,
    tts,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("phase4_render")


def run_phase4_renders():
    log.info("Starting Phase 4 Autonomous Narration & Audio Mixing Verification...")

    # Ensure Kokoro weights are loaded
    assert tts.is_kokoro_available(), "Kokoro ONNX weights not found!"
    engine = tts.load_kokoro_engine()
    log.info(f"Kokoro-82M ONNX engine verified: {engine}")

    results = []

    # -------------------------------------------------------------------------
    # SHORT 1: Graphics Analysis (Solo Narrator: Tech Analyst)
    # Source: c4b3790d_gta6_trailer_official.mp4 (Clip 01)
    # -------------------------------------------------------------------------
    cid_1 = "20261125-0328_c4b3790d-gta6-trailer-official_01"
    log.info(f"\n==========================================")
    log.info(f"Rendering Short 1: Solo Tech Analyst ({cid_1})")
    log.info(f"==========================================")
    m1 = store.load(cid_1)
    src_1 = Path(m1["source_file"])
    v_dir_1 = config.DATA / "vision_cache" / src_1.stem
    scenes_1 = []
    if (v_dir_1 / "vision_analysis.json").exists():
        scenes_1 = json.loads((v_dir_1 / "vision_analysis.json").read_text()).get("scenes", [])

    dur_1 = 30.0  # standard 30s Short window
    clip_st_1 = m1.get("start", 0.0)
    clip_en_1 = clip_st_1 + dur_1
    m1["duration"] = dur_1
    m1["start"] = clip_st_1
    m1["end"] = clip_en_1

    # Script generation
    script_1 = scripting.generate_script(
        scenes=scenes_1,
        clip_start=clip_st_1,
        clip_end=clip_en_1,
        clip_duration=dur_1,
        mode="graphics_analysis",
        language="en",
        speaker_mode="single",
    )
    log.info(f"Script 1 Generated ({script_1['word_count']} words): {script_1['spoken_text'][:100]}...")

    # TTS Synthesis
    narr_wav_1 = config.DATA / "tts_cache" / f"narration_{cid_1}.wav"
    synth_res_1 = tts.synthesize_speech(
        text=script_1["spoken_text"],
        voice_key="tech_analyst",
        output_path=narr_wav_1,
        speed=1.02,
    )
    log.info(f"TTS 1 Audio Synthesized: {synth_res_1['duration']}s at {synth_res_1['sample_rate']}Hz, RTF={synth_res_1['real_time_factor']}")

    # Editing Plan & NVENC Render
    edit_plan_1 = director.create_editing_plan(
        video_path=src_1,
        clip_start=clip_st_1,
        clip_end=clip_en_1,
        scenes=scenes_1,
        script_data=m1,
        preset_id="auto_director",
        manual_overrides={"reframing_mode": "smart_tracking", "hook_text": "LEONIDA REAL-TIME LIGHTING"},
    )
    edit_plan_1["narration_audio"] = str(narr_wav_1)
    edit_plan_1["narration_words"] = synth_res_1["word_timings"]
    edit_plan_1["caption_preset"] = "dynamic_keywords"
    edit_plan_1["ducking_ratio"] = 4.0
    edit_plan_1["narration_vol"] = 1.30
    edit_plan_1["source_vol"] = 0.80

    out_folder_1 = store.folder(cid_1)
    out_video_1 = out_folder_1 / "clip.mp4"
    log.info(f"Rendering NVENC 1080x1920 Short to {out_video_1}...")
    render_advanced.render_short_advanced(
        source_path=src_1,
        editing_plan=edit_plan_1,
        out_path=out_video_1,
        segments=m1.get("segments", []),
    )

    qc_1 = quality_control.verify_rendered_short(out_video_1, expected_duration=dur_1)
    other_clips_1 = [c for c in store.all_clips() if c.get("id") != cid_1]
    overlap_1 = quality_control.detect_source_footage_overlap(m1, other_clips_1)
    ret_1 = quality_control.evaluate_audience_retention(edit_plan_1, qc_1, scenes=scenes_1)

    m1["narration"] = {"script": script_1, "audio_path": str(narr_wav_1), "words": synth_res_1["word_timings"], "voice_id": "tech_analyst", "caption_preset": "dynamic_keywords"}
    m1["editing_plan"] = edit_plan_1
    m1["quality_control"] = qc_1
    m1["retention"] = ret_1
    m1["overlap"] = overlap_1
    store.save(cid_1, m1)
    results.append({"name": "Short 1 (Tech Analyst Solo)", "id": cid_1, "qc": qc_1, "retention": ret_1, "overlap": overlap_1})
    log.info(f"Short 1 QC: {qc_1['passed']}, Retention: {ret_1['retention_index']}/100 ({ret_1['quality_tier']})")

    # -------------------------------------------------------------------------
    # SHORT 2: Dual-Speaker Dialogue (Storyteller + Tech Analyst)
    # Source: c4b3790d_gta6_trailer_official.mp4 (Clip 02)
    # -------------------------------------------------------------------------
    cid_2 = "20261125-0328_c4b3790d-gta6-trailer-official_02"
    log.info(f"\n==========================================")
    log.info(f"Rendering Short 2: Dual Commentary Dialogue ({cid_2})")
    log.info(f"==========================================")
    m2 = store.load(cid_2)
    src_2 = Path(m2["source_file"])
    v_dir_2 = config.DATA / "vision_cache" / src_2.stem
    scenes_2 = []
    if (v_dir_2 / "vision_analysis.json").exists():
        scenes_2 = json.loads((v_dir_2 / "vision_analysis.json").read_text()).get("scenes", [])

    dur_2 = float(m2.get("duration", 21.2))
    clip_st_2 = m2.get("start", 15.0)
    clip_en_2 = clip_st_2 + dur_2

    script_2 = scripting.generate_script(
        scenes=scenes_2,
        clip_start=clip_st_2,
        clip_end=clip_en_2,
        clip_duration=dur_2,
        mode="hidden_details",
        language="en",
        speaker_mode="dual",
    )
    log.info(f"Script 2 (Dual Turns: {len(script_2.get('speaker_turns', []))}): {script_2['spoken_text'][:100]}...")

    narr_wav_2 = config.DATA / "tts_cache" / f"narration_{cid_2}.wav"
    synth_res_2 = tts.synthesize_multi_speaker(
        script_turns=script_2.get("speaker_turns", []),
        primary_voice="curious_storyteller",
        secondary_voice="tech_analyst",
        output_path=narr_wav_2,
        speed=1.05,
    )
    log.info(f"TTS 2 Multi-Speaker Audio Synthesized: {synth_res_2['duration']}s")

    edit_plan_2 = director.create_editing_plan(
        video_path=src_2,
        clip_start=clip_st_2,
        clip_end=clip_en_2,
        scenes=scenes_2,
        script_data=m2,
        preset_id="auto_director",
        manual_overrides={"reframing_mode": "smart_tracking", "hook_text": "SECRET DETAILS FOUND"},
    )
    edit_plan_2["narration_audio"] = str(narr_wav_2)
    edit_plan_2["narration_words"] = synth_res_2["word_timings"]
    edit_plan_2["caption_preset"] = "bold_gaming"
    edit_plan_2["ducking_ratio"] = 4.5
    edit_plan_2["narration_vol"] = 1.35
    edit_plan_2["source_vol"] = 0.75

    out_folder_2 = store.folder(cid_2)
    out_video_2 = out_folder_2 / "clip.mp4"
    log.info(f"Rendering NVENC Short 2 to {out_video_2}...")
    render_advanced.render_short_advanced(
        source_path=src_2,
        editing_plan=edit_plan_2,
        out_path=out_video_2,
        segments=m2.get("segments", []),
    )

    qc_2 = quality_control.verify_rendered_short(out_video_2, expected_duration=dur_2)
    other_clips_2 = [c for c in store.all_clips() if c.get("id") != cid_2]
    overlap_2 = quality_control.detect_source_footage_overlap(m2, other_clips_2)
    ret_2 = quality_control.evaluate_audience_retention(edit_plan_2, qc_2, scenes=scenes_2)

    m2["narration"] = {"script": script_2, "audio_path": str(narr_wav_2), "words": synth_res_2["word_timings"], "voice_id": "curious_storyteller", "voice_id_b": "tech_analyst", "caption_preset": "bold_gaming"}
    m2["editing_plan"] = edit_plan_2
    m2["quality_control"] = qc_2
    m2["retention"] = ret_2
    m2["overlap"] = overlap_2
    store.save(cid_2, m2)
    results.append({"name": "Short 2 (Dual Commentary)", "id": cid_2, "qc": qc_2, "retention": ret_2, "overlap": overlap_2})
    log.info(f"Short 2 QC: {qc_2['passed']}, Retention: {ret_2['retention_index']}/100 ({ret_2['quality_tier']})")

    # -------------------------------------------------------------------------
    # SHORT 3: Silent Source Footage (Energetic Commentator)
    # Source: gta6_action_silent.mp4
    # -------------------------------------------------------------------------
    cid_3 = "20261125-0400_silent-action-gameplay_01"
    log.info(f"\n==========================================")
    log.info(f"Rendering Short 3: Silent Video with Voiceover ({cid_3})")
    log.info(f"==========================================")
    src_3 = config.DATA / "real_sample" / "gta6_action_silent.mp4"
    assert src_3.exists(), f"Silent sample not found: {src_3}"

    v_dir_3 = config.DATA / "vision_cache" / src_3.stem
    scenes_3 = []
    if (v_dir_3 / "vision_analysis.json").exists():
        scenes_3 = json.loads((v_dir_3 / "vision_analysis.json").read_text()).get("scenes", [])

    dur_3 = 30.0
    clip_st_3 = 0.0
    clip_en_3 = 30.0

    # Ensure clip exists in store
    m3 = {
        "id": cid_3,
        "title": "GTA 6 Vehicle Physics & Highway Chase Breakdown",
        "description": "High-octane physics simulation breakdown of high-speed highway gameplay in GTA 6.",
        "tags": ["GTA6", "gameplay", "physics", "shorts"],
        "source": "gta6_action_silent.mp4",
        "source_file": str(src_3.resolve()),
        "start": clip_st_3,
        "end": clip_en_3,
        "duration": dur_3,
        "status": "approved",
        "approved": True,
        "score": 89,
        "created_at": time.time(),
    }
    store.save(cid_3, m3)

    script_3 = scripting.generate_script(
        scenes=scenes_3,
        clip_start=clip_st_3,
        clip_end=clip_en_3,
        clip_duration=dur_3,
        mode="gaming_technology",
        language="en",
        speaker_mode="single",
        custom_hook="Watch how the car suspension and weight transfer react in real time!",
    )
    log.info(f"Script 3 Generated ({script_3['word_count']} words): {script_3['spoken_text'][:100]}...")

    narr_wav_3 = config.DATA / "tts_cache" / f"narration_{cid_3}.wav"
    synth_res_3 = tts.synthesize_speech(
        text=script_3["spoken_text"],
        voice_key="energetic_commentator",
        output_path=narr_wav_3,
        speed=1.08,
    )
    log.info(f"TTS 3 Audio Synthesized: {synth_res_3['duration']}s")

    edit_plan_3 = director.create_editing_plan(
        video_path=src_3,
        clip_start=clip_st_3,
        clip_end=clip_en_3,
        scenes=scenes_3,
        script_data=m3,
        preset_id="auto_director",
        manual_overrides={"reframing_mode": "smart_tracking", "hook_text": "DYNAMIC VEHICLE PHYSICS"},
    )
    edit_plan_3["narration_audio"] = str(narr_wav_3)
    edit_plan_3["narration_words"] = synth_res_3["word_timings"]
    edit_plan_3["caption_preset"] = "dynamic_keywords"
    edit_plan_3["ducking_ratio"] = 4.0
    edit_plan_3["narration_vol"] = 1.30
    edit_plan_3["source_vol"] = 0.0  # Silent video

    out_folder_3 = store.folder(cid_3)
    out_video_3 = out_folder_3 / "clip.mp4"
    log.info(f"Rendering NVENC Short 3 (Silent Source) to {out_video_3}...")
    render_advanced.render_short_advanced(
        source_path=src_3,
        editing_plan=edit_plan_3,
        out_path=out_video_3,
        segments=[],
    )

    qc_3 = quality_control.verify_rendered_short(out_video_3, expected_duration=dur_3)
    other_clips_3 = [c for c in store.all_clips() if c.get("id") != cid_3]
    overlap_3 = quality_control.detect_source_footage_overlap(m3, other_clips_3)
    ret_3 = quality_control.evaluate_audience_retention(edit_plan_3, qc_3, scenes=scenes_3)

    m3["narration"] = {"script": script_3, "audio_path": str(narr_wav_3), "words": synth_res_3["word_timings"], "voice_id": "energetic_commentator", "caption_preset": "dynamic_keywords"}
    m3["editing_plan"] = edit_plan_3
    m3["quality_control"] = qc_3
    m3["retention"] = ret_3
    m3["overlap"] = overlap_3
    store.save(cid_3, m3)
    results.append({"name": "Short 3 (Silent Video + Voiceover)", "id": cid_3, "qc": qc_3, "retention": ret_3, "overlap": overlap_3})
    log.info(f"Short 3 QC: {qc_3['passed']}, Retention: {ret_3['retention_index']}/100 ({ret_3['quality_tier']})")

    log.info("\n==========================================")
    log.info("PHASE 4 RENDERS COMPLETED SUCCESSFULLY!")
    log.info("==========================================")
    for r in results:
        log.info(f" * {r['name']} ({r['id']}): QC Passed={r['qc']['passed']}, Retention={r['retention']['retention_index']}/100, Overlap={r['overlap']['max_overlap_pct']}%")

    return results


if __name__ == "__main__":
    run_phase4_renders()
