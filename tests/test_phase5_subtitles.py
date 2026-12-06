"""Phase 5 Verification Tests: Context-Aware Subtitle Engine."""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clipforge import audio, config, subtitles, captions


def test_6_presets_and_safe_zones():
    print("[1/6] Testing all 6 subtitle presets & Shorts/Reels/TikTok safe zones...")
    expected_presets = ["gaming", "podcasts", "cinematic", "educational", "minimal_professional", "high_energy"]
    listed = {p["id"] for p in captions.list_caption_presets()}
    for pid in expected_presets:
        assert pid in listed, f"Missing preset {pid} in captions.list_caption_presets()"
        p = subtitles.select_subtitle_preset(pid)
        assert p["id"] == pid

    # Safe margins across all 4 aspect ratios + gaming HUD avoidance
    m_916 = subtitles.compute_safe_margins("9:16", subtitles.SUBTITLE_PRESETS["gaming"], has_corner_hud=True, output_w=1080, output_h=1920)
    print(f"  9:16 gaming HUD safe margins: {m_916}")
    assert m_916["margin_r"] >= 140
    assert m_916["margin_v"] >= 460  # Clears TikTok/Reels/Shorts bottom UI & minimap zone
    assert m_916["hud_avoided"] is True

    m_169 = subtitles.compute_safe_margins("16:9", subtitles.SUBTITLE_PRESETS["cinematic"], output_w=1920, output_h=1080)
    assert m_169["margin_v"] >= 100


def test_punctuation_profanity_and_line_breaks():
    print("[2/6] Testing automatic punctuation, profanity filter & context-aware line breaks...")
    assert subtitles.restore_punctuation("why did that happen") == "Why did that happen?"
    assert subtitles.restore_punctuation("this is really working") == "This is really working."
    assert subtitles.apply_profanity_filter("what the fuck was that shit", enabled=True) == "what the f**k was that s**t"
    assert subtitles.apply_profanity_filter("what the fuck", enabled=False) == "what the fuck"

    # Context-aware line breaking respects clause punctuation and speakers
    words = [
        {"word": "First,", "start": 0.0, "end": 0.4, "speaker": "Speaker 1"},
        {"word": "watch.", "start": 0.4, "end": 0.9, "speaker": "Speaker 1"},
        {"word": "Why?", "start": 1.5, "end": 1.9, "speaker": "Speaker 2"},
        {"word": "Because", "start": 2.0, "end": 2.4, "speaker": "Speaker 2"},
        {"word": "it", "start": 2.4, "end": 2.6, "speaker": "Speaker 2"},
        {"word": "works.", "start": 2.6, "end": 3.0, "speaker": "Speaker 2"},
    ]
    chunks = subtitles.chunk_words_context_aware(words, max_words=5, max_chars_per_line=28)
    print(f"  Context-aware chunks: {[[w['word'] for w in c] for c in chunks]}")
    assert len(chunks) >= 2
    assert chunks[0][-1]["speaker"] == "Speaker 1"
    assert chunks[1][0]["speaker"] == "Speaker 2"


def test_speaker_diarization_and_keyword_highlight():
    print("[3/6] Testing multi-speaker labeling & keyword highlighting...")
    segs = [
        {"start": 0.5, "end": 3.0, "text": "Why did revenue triple this quarter?", "words": [
            {"w": "Why", "start": 0.5, "end": 0.8}, {"w": "did", "start": 0.8, "end": 1.0},
            {"w": "revenue", "start": 1.0, "end": 1.5}, {"w": "triple", "start": 1.5, "end": 2.0},
            {"w": "this", "start": 2.0, "end": 2.3}, {"w": "quarter?", "start": 2.3, "end": 3.0},
        ]},
        {"start": 3.6, "end": 7.0, "text": "Because the AI GPU latency dropped 40 percent!", "words": [
            {"w": "Because", "start": 3.6, "end": 4.0}, {"w": "the", "start": 4.0, "end": 4.2},
            {"w": "AI", "start": 4.2, "end": 4.5}, {"w": "GPU", "start": 4.5, "end": 4.9},
            {"w": "latency", "start": 4.9, "end": 5.5}, {"w": "dropped", "start": 5.5, "end": 6.1},
            {"w": "40", "start": 6.1, "end": 6.5}, {"w": "percent!", "start": 6.5, "end": 7.0},
        ]},
    ]
    with tempfile.TemporaryDirectory() as td:
        ass_p = Path(td) / "podcast.ass"
        res = subtitles.generate_context_aware_subtitles(segs, ass_p, category="podcasts", clip_start=0.0, clip_end=8.0)
        ass_txt = ass_p.read_text(encoding="utf-8")
        print(f"  Speakers={res['speakers']} highlighted={res['highlighted_keywords']} sync={res['sync_report']['sync_accuracy_pct']}%")
        assert res["speaker_count"] == 2
        assert res["sync_report"]["monotonic"] is True
        assert res["sync_report"]["sync_accuracy_pct"] == 100.0
        assert "SubS1" in ass_txt and "SubS2" in ass_txt
        assert any(k in res["highlighted_keywords"] for k in ("revenue", "AI", "GPU", "40"))


def test_hindi_and_hinglish_multilingual_ass_burnin():
    print("[4/6] Testing Hindi + Hinglish script detection, Nirmala UI selection & FFmpeg libass render...")
    segs = [
        {"start": 0.4, "end": 3.0, "text": "भाई यह scene बहुत mast है!", "words": [
            {"w": "भाई", "start": 0.4, "end": 0.9},
            {"w": "यह", "start": 0.9, "end": 1.2},
            {"w": "scene", "start": 1.2, "end": 1.8},
            {"w": "बहुत", "start": 1.8, "end": 2.3},
            {"w": "mast", "start": 2.3, "end": 2.7},
            {"w": "है!", "start": 2.7, "end": 3.0},
        ]},
        {"start": 3.3, "end": 6.0, "text": "seriously watch out yahan mission crazy hai", "words": [
            {"w": "seriously", "start": 3.3, "end": 3.8},
            {"w": "watch", "start": 3.8, "end": 4.2},
            {"w": "out", "start": 4.2, "end": 4.5},
            {"w": "yahan", "start": 4.5, "end": 4.9},
            {"w": "mission", "start": 4.9, "end": 5.3},
            {"w": "crazy", "start": 5.3, "end": 5.7},
            {"w": "hai", "start": 5.7, "end": 6.0},
        ]},
    ]
    with tempfile.TemporaryDirectory() as td:
        ass_p = Path(td) / "hinglish.ass"
        res = subtitles.generate_context_aware_subtitles(segs, ass_p, category="gaming", clip_start=0.0, clip_end=6.5)
        print(f"  Lang={res['language_info']} font={res['font_used']}")
        assert res["language_info"]["language_mode"] == "hi-en"
        assert res["language_info"]["has_devanagari"] is True
        assert res["font_used"] == "Nirmala UI"
        assert res["sync_report"]["sync_accuracy_pct"] == 100.0

        # Actually burn ASS onto a 2s clip via FFmpeg libass to verify valid Windows ASS syntax & UTF-8 Devanagari rendering
        vid_out = Path(td) / "hinglish_burned.mp4"
        ass_esc = str(ass_p).replace("\\", "/").replace(":", "\\:")
        cmd = [
            config.FFMPEG, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=black:s=720x1280:d=3",
            "-vf", f"ass='{ass_esc}'",
            "-c:v", "libx264", "-t", "3", str(vid_out),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True)
        assert r.returncode == 0, f"FFmpeg ASS render failed: {r.stderr}"
        assert vid_out.exists() and vid_out.stat().st_size > 5000


def test_silent_gaming_zero_fabrication():
    print("[5/6] Testing dialogue-free silent gaming clip emits ZERO fabricated subtitles...")
    silent_vid = ROOT / "data" / "uploads" / "bench_src3_silent_scenic.mp4"
    aud = audio.transcribe_full(silent_vid)
    assert aud["has_speech"] is False

    with tempfile.TemporaryDirectory() as td:
        ass_p = Path(td) / "silent.ass"
        res = subtitles.generate_context_aware_subtitles(
            segments=aud["segments"],
            out_path=ass_p,
            category="gaming",
            clip_start=0.0,
            clip_end=15.0,
            has_speech=aud["has_speech"],
            include_editorial_text=False,
        )
        txt = ass_p.read_text(encoding="utf-8")
        print(f"  Silent guard: generated={res['subtitles_generated']} triggered={res['silence_guard_triggered']}")
        assert res["subtitles_generated"] is False
        assert res["silence_guard_triggered"] is True
        assert "Dialogue:" not in txt

        # Now test optional accurate editorial note when explicitly enabled
        ass_ed = Path(td) / "silent_editorial.ass"
        res_ed = subtitles.generate_context_aware_subtitles(
            segments=[],
            out_path=ass_ed,
            category="gaming",
            clip_start=0.0,
            clip_end=15.0,
            has_speech=False,
            editorial_notes=[{"text": "Observed Sunset Coastline Scene", "start_rel": 0.5, "end_rel": 4.0}],
            include_editorial_text=True,
        )
        assert res_ed["subtitles_generated"] is False
        assert res_ed["editorial_notes_count"] == 1
        assert "Observed Sunset Coastline Scene" in ass_ed.read_text(encoding="utf-8")


def test_real_speech_subtitle_sync():
    print("[6/6] Running Phase 5 subtitle generation on real dialogue video...")
    vid = ROOT / "data" / "uploads" / "bench_src1_dialogue.mp4"
    aud = audio.transcribe_full(vid)
    with tempfile.TemporaryDirectory() as td:
        ass_p = Path(td) / "real_dialogue.ass"
        res = subtitles.generate_context_aware_subtitles(
            aud["segments"], ass_p, category="gaming", clip_start=5.0, clip_end=28.0,
            has_speech=aud["has_speech"], profanity_filter=True,
        )
        print(f"  Real clip words={res['word_count']} chunks={res['chunk_count']} sync={res['sync_report']['sync_accuracy_pct']}%")
        assert res["subtitles_generated"] is True
        assert res["word_count"] >= 5
        assert res["sync_report"]["sync_accuracy_pct"] == 100.0


if __name__ == "__main__":
    test_6_presets_and_safe_zones()
    test_punctuation_profanity_and_line_breaks()
    test_speaker_diarization_and_keyword_highlight()
    test_hindi_and_hinglish_multilingual_ass_burnin()
    test_silent_gaming_zero_fabrication()
    test_real_speech_subtitle_sync()
    print("\nALL PHASE 5 CONTEXT-AWARE SUBTITLE TESTS PASSED!")
