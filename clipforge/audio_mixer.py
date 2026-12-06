"""Professional Multi-Track Audio Mixing & Sidechain Ducking Pipeline.
Mixes original source audio, AI narration, and optional background music with automatic
sidechain compression ducking, EBU R128 loudness normalization (-14 LUFS), and clipping prevention.
"""
import json
import logging
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from . import config

log = logging.getLogger("clipforge.audio_mixer")


def has_audio_stream(file_path: Path | str) -> bool:
    """Check if media file contains at least one audio stream using ffprobe."""
    try:
        cmd = [
            "ffprobe", "-v", "error",
            "-select_streams", "a:0",
            "-show_entries", "stream=codec_name",
            "-of", "csv=p=0",
            str(file_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
        return bool(res.stdout.strip())
    except Exception:
        return False


def build_audio_ducking_filtergraph(
    has_source_audio: bool,
    has_bg_music: bool = False,
    narration_vol: float = 1.30,
    source_vol: float = 0.25,
    ducking_ratio: float = 8.0,
    target_lufs: float = -14.0,
    fade_in: float = 0.2,
    fade_out: float = 0.4,
    duration: float = 30.0,
    mute_source: bool = False,
    narration_first: bool = False,
) -> str:
    """Build FFmpeg complex audio filtergraph for automatic sidechain ducking and narration isolation.
    [0:a] = Source video audio (if present)
    [1:a] = AI Narration voiceover (clean speech)
    [2:a] = Optional background music
    """
    fade_out_st = max(0.1, duration - fade_out)

    # 1. Narration-first solo mode or explicitly muted source audio
    if mute_source or source_vol <= 0.01 or (not has_source_audio and not has_bg_music):
        # Pristine solo narration track with silence padding to match exact video duration
        return (
            f"[1:a]volume={narration_vol:.2f},"
            f"apad,atrim=0:{duration:.2f},"
            f"afade=t=in:ss=0:d={fade_in:.2f},"
            f"afade=t=out:st={fade_out_st:.2f}:d={fade_out:.2f},"
            f"loudnorm=I={target_lufs:.1f}:LRA=7:TP=-1.5[aout]"
        )

    # 2. Configurable Ducking Parameters based on audio mode
    if narration_first:
        # Aggressive vocal isolation: attenuate vocal clash frequencies (1-3 kHz) and heavy sidechain ducking
        effective_source_vol = min(source_vol, 0.15)
        effective_ratio = max(ducking_ratio, 16.0)
        source_filter = f"[0:a]volume={effective_source_vol:.2f},equalizer=f=1800:width_type=o:w=1.5:g=-8[source_raw];"
        compress_filter = f"[source_raw][narr_sc]sidechaincompress=threshold=0.03:ratio={effective_ratio:.1f}:attack=10:release=450[ducked_source];"
    else:
        # Balanced mix: sensible background bed with robust sidechain ducking
        effective_source_vol = min(source_vol, 0.30)
        effective_ratio = max(ducking_ratio, 8.0)
        source_filter = f"[0:a]volume={effective_source_vol:.2f}[source_raw];"
        compress_filter = f"[source_raw][narr_sc]sidechaincompress=threshold=0.05:ratio={effective_ratio:.1f}:attack=15:release=350[ducked_source];"

    if has_source_audio and not has_bg_music:
        return (
            f"{source_filter}"
            f"[1:a]volume={narration_vol:.2f},asplit=2[narr_sc][narr_mix];"
            f"{compress_filter}"
            f"[ducked_source][narr_mix]amix=inputs=2:duration=first:dropout_transition=2,"
            f"apad,atrim=0:{duration:.2f},"
            f"afade=t=in:ss=0:d={fade_in:.2f},"
            f"afade=t=out:st={fade_out_st:.2f}:d={fade_out:.2f},"
            f"loudnorm=I={target_lufs:.1f}:LRA=7:TP=-1.5[aout]"
        )

    if has_source_audio and has_bg_music:
        # 3-track mix: source + bg music both ducked by narration
        return (
            f"{source_filter}"
            f"[2:a]volume=0.20[bgm_raw];"
            f"[source_raw][bgm_raw]amix=inputs=2:duration=first[combined_bg];"
            f"[1:a]volume={narration_vol:.2f},asplit=2[narr_sc][narr_mix];"
            f"[combined_bg][narr_sc]sidechaincompress=threshold=0.04:ratio={effective_ratio:.1f}:attack=12:release=400[ducked_bg];"
            f"[ducked_bg][narr_mix]amix=inputs=2:duration=first:dropout_transition=2,"
            f"apad,atrim=0:{duration:.2f},"
            f"afade=t=in:ss=0:d={fade_in:.2f},"
            f"afade=t=out:st={fade_out_st:.2f}:d={fade_out:.2f},"
            f"loudnorm=I={target_lufs:.1f}:LRA=7:TP=-1.5[aout]"
        )

    # Fallback: Solo narration
    return (
        f"[1:a]volume={narration_vol:.2f},"
        f"apad,atrim=0:{duration:.2f},"
        f"loudnorm=I={target_lufs:.1f}:LRA=7:TP=-1.5[aout]"
    )


def build_silence_removal_plan(
    segments: list,
    clip_start: float,
    clip_end: float,
    category: str = "podcasts",
    min_dead_gap_sec: float = 1.8,
    pad_sec: float = 0.25,
) -> Dict[str, Any]:
    """Identify long silent gaps (>= min_dead_gap_sec) appropriate to remove in speech-driven
    categories (podcasts, interviews, educational, business, news), while leaving cinematic
    and non-dialogue gaming timing untouched.
    """
    keep_intact = category in ("cinematic", "gaming", "sports")
    dur = max(0.0, clip_end - clip_start)
    if keep_intact or not segments or dur <= 5.0:
        return {"should_trim": False, "keep_intervals": [(0.0, round(dur, 3))], "saved_seconds": 0.0}

    rel_spans = []
    for seg in segments:
        st = max(0.0, float(seg.get("start", 0.0)) - clip_start - pad_sec)
        en = min(dur, float(seg.get("end", 0.0)) - clip_start + pad_sec)
        if en > st:
            if not rel_spans or st - rel_spans[-1][1] > min_dead_gap_sec:
                rel_spans.append([st, en])
            else:
                rel_spans[-1][1] = max(rel_spans[-1][1], en)

    if len(rel_spans) <= 1 and (not rel_spans or (rel_spans[0][1] - rel_spans[0][0]) >= dur - min_dead_gap_sec):
        return {"should_trim": False, "keep_intervals": [(0.0, round(dur, 3))], "saved_seconds": 0.0}

    # Ensure opening doesn't abruptly chop small preamble
    if rel_spans and rel_spans[0][0] < min_dead_gap_sec:
        rel_spans[0][0] = 0.0
    kept_dur = sum(en - st for st, en in rel_spans)
    saved = round(max(0.0, dur - kept_dur), 2)
    return {
        "should_trim": saved >= min_dead_gap_sec,
        "keep_intervals": [(round(st, 3), round(en, 3)) for st, en in rel_spans],
        "saved_seconds": saved,
    }


def build_solo_audio_filter(
    target_lufs: float = -14.0,
    fade_in: float = 0.15,
    fade_out: float = 0.30,
    duration: float = 30.0,
    noise_reduction: bool = True,
) -> str:
    """Build polished solo audio chain with high-pass rumble removal, FFT denoising,
    EBU R128 loudness normalization, and smooth fades.
    """
    fade_out_st = max(0.1, duration - fade_out)
    parts = []
    if noise_reduction:
        parts.append("highpass=f=75,afftdn=nf=-25")
    parts.append("acompressor=threshold=-20dB:ratio=2.5:attack=10:release=120")
    parts.append(f"loudnorm=I={target_lufs:.1f}:LRA=7:TP=-1.5")
    if fade_in > 0.01:
        parts.append(f"afade=t=in:ss=0:d={fade_in:.2f}")
    if fade_out > 0.01 and duration > fade_out + 0.3:
        parts.append(f"afade=t=out:st={fade_out_st:.2f}:d={fade_out:.2f}")
    return ",".join(parts)


def mix_and_normalize_audio(
    source_video_path: Path,
    narration_wav_path: Path,
    output_audio_path: Path,
    clip_start: float = 0.0,
    clip_duration: float = 30.0,
    bg_music_path: Optional[Path] = None,
    narration_vol: float = 1.25,
    source_vol: float = 0.85,
    ducking_ratio: float = 4.0,
    target_lufs: float = -14.0,
) -> Path:
    """Renders the mixed master audio track to a standalone 48kHz AAC/WAV file."""
    output_audio_path = Path(output_audio_path)
    output_audio_path.parent.mkdir(parents=True, exist_ok=True)

    src_has_audio = has_audio_stream(source_video_path)
    bgm_has_audio = bool(bg_music_path and bg_music_path.exists() and has_audio_stream(bg_music_path))

    filter_complex = build_audio_ducking_filtergraph(
        has_source_audio=src_has_audio,
        has_bg_music=bgm_has_audio,
        narration_vol=narration_vol,
        source_vol=source_vol,
        ducking_ratio=ducking_ratio,
        target_lufs=target_lufs,
        duration=clip_duration,
    )

    cmd = [
        config.FFMPEG, "-y", "-v", "error",
        "-ss", str(clip_start),
        "-t", str(clip_duration),
        "-i", str(source_video_path),
        "-i", str(narration_wav_path),
    ]

    if bgm_has_audio:
        cmd.extend(["-stream_loop", "-1", "-i", str(bg_music_path)])

    cmd.extend([
        "-filter_complex", filter_complex,
        "-map", "[aout]",
        "-c:a", "aac",
        "-b:a", "192k",
        "-ar", "48000",
        str(output_audio_path),
    ])

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        log.warning(f"Audio mixdown filter_complex failed: {res.stderr}; trying fallback")
        # Fallback to solo narration
        cmd_fallback = [
            config.FFMPEG, "-y", "-v", "error",
            "-i", str(narration_wav_path),
            "-t", str(clip_duration),
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            str(output_audio_path),
        ]
        subprocess.run(cmd_fallback, check=True)

    return output_audio_path
