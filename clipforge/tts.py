"""Local Neural Text-to-Speech (TTS) Engine.
Integrates Kokoro-82M (Apache 2.0) with ONNX runtime for ultra-fast local inference,
word-level timestamp alignment, multi-speaker commentary, and caching.
"""
import hashlib
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import soundfile as sf

from . import config

log = logging.getLogger("clipforge.tts")

MODELS_DIR = config.DATA / "models" / "kokoro"
TTS_CACHE_DIR = config.DATA / "tts_cache"
TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Supported Voice Library & Personas
# ---------------------------------------------------------------------------
VOICE_LIBRARY: Dict[str, Dict[str, Any]] = {
    "energetic_commentator": {
        "id": "am_adam",
        "name": "Alex (Energetic Commentator)",
        "style": "Fast-paced, dynamic gaming breakdown with high excitement",
        "gender": "male",
        "lang": "en-us",
        "recommended_speed": 1.10,
        "sample_rate": 24000,
        "license": "Apache 2.0 (Kokoro-82M)",
        "tags": ["gaming", "action", "shorts", "fast"],
    },
    "tech_analyst": {
        "id": "am_echo",
        "name": "Marcus (Technology Analyst)",
        "style": "Calm, analytical, articulate review of rendering & physics",
        "gender": "male",
        "lang": "en-us",
        "recommended_speed": 1.02,
        "sample_rate": 24000,
        "license": "Apache 2.0 (Kokoro-82M)",
        "tags": ["tech", "graphics", "analysis", "measured"],
    },
    "curious_storyteller": {
        "id": "af_bella",
        "name": "Elena (Curious Storyteller)",
        "style": "Engaging, inquisitive exploration of easter eggs and lore",
        "gender": "female",
        "lang": "en-us",
        "recommended_speed": 1.00,
        "sample_rate": 24000,
        "license": "Apache 2.0 (Kokoro-82M)",
        "tags": ["story", "easter_eggs", "secrets", "expressive"],
    },
    "documentary_narrator": {
        "id": "bm_george",
        "name": "Arthur (Documentary Narrator)",
        "style": "Deep, authoritative, historical documentary exposition",
        "gender": "male",
        "lang": "en-gb",
        "recommended_speed": 0.95,
        "sample_rate": 24000,
        "license": "Apache 2.0 (Kokoro-82M)",
        "tags": ["documentary", "deep", "formal", "cinematic"],
    },
    "cinematic_narrator": {
        "id": "bm_lewis",
        "name": "Julian (Cinematic Trailer Narrator)",
        "style": "Resonant, dramatic cadence suited for cinematic spectacles",
        "gender": "male",
        "lang": "en-gb",
        "recommended_speed": 0.92,
        "sample_rate": 24000,
        "license": "Apache 2.0 (Kokoro-82M)",
        "tags": ["cinematic", "dramatic", "trailer"],
    },
    "conversational_male": {
        "id": "am_onyx",
        "name": "David (Conversational Host)",
        "style": "Friendly, relatable discussion; natural gaming buddy vibe",
        "gender": "male",
        "lang": "en-us",
        "recommended_speed": 1.00,
        "sample_rate": 24000,
        "license": "Apache 2.0 (Kokoro-82M)",
        "tags": ["casual", "host", "natural"],
    },
    "conversational_female": {
        "id": "af_nicole",
        "name": "Chloe (Conversational Co-Host)",
        "style": "Warm, lively, natural conversational dialogue partner",
        "gender": "female",
        "lang": "en-us",
        "recommended_speed": 1.02,
        "sample_rate": 24000,
        "license": "Apache 2.0 (Kokoro-82M)",
        "tags": ["casual", "co-host", "warm"],
    },
    "af_heart": {
        "id": "af_heart",
        "name": "Heart (Warm & Engaging)",
        "style": "Warm, engaging, natural neural commentary",
        "gender": "female",
        "lang": "en-us",
        "recommended_speed": 1.05,
        "sample_rate": 24000,
        "license": "Apache 2.0 (Kokoro-82M)",
        "tags": ["warm", "engaging", "narrator"],
    },
    "am_adam": {
        "id": "am_adam",
        "name": "Adam (Energetic Commentator)",
        "style": "Fast-paced, dynamic gaming breakdown with high excitement",
        "gender": "male",
        "lang": "en-us",
        "recommended_speed": 1.08,
        "sample_rate": 24000,
        "license": "Apache 2.0 (Kokoro-82M)",
        "tags": ["gaming", "action", "energetic"],
    },
    "af_sky": {
        "id": "af_sky",
        "name": "Sky (Dynamic Narrator)",
        "style": "Resonant, dramatic cadence suited for cinematic spectacles",
        "gender": "female",
        "lang": "en-us",
        "recommended_speed": 1.02,
        "sample_rate": 24000,
        "license": "Apache 2.0 (Kokoro-82M)",
        "tags": ["cinematic", "dynamic", "trailer"],
    },
}


def get_voice_catalog() -> List[Dict[str, Any]]:
    """Return list of supported voice personas with metadata."""
    is_avail = is_kokoro_available()
    return [
        {
            "id": k,
            "persona_id": v["id"],
            "name": v["name"],
            "style": v["style"],
            "gender": v["gender"],
            "lang": v["lang"],
            "recommended_speed": v["recommended_speed"],
            "license": v["license"],
            "tags": v["tags"],
            "engine": "Kokoro-82M ONNX" if is_avail else "Piper / Synth Fallback",
            "available": is_avail,
        }
        for k, v in VOICE_LIBRARY.items()
    ]


_KOKORO_INSTANCE = None


def get_model_paths() -> Tuple[Path, Path]:
    """Return model and voice bin paths."""
    model_path = MODELS_DIR / "kokoro-v1.0.onnx"
    voices_path = MODELS_DIR / "voices-v1.0.bin"
    return model_path, voices_path


def is_kokoro_available() -> bool:
    """Check if Kokoro ONNX model weights exist locally."""
    model_path, voices_path = get_model_paths()
    return (
        model_path.exists()
        and voices_path.exists()
        and model_path.stat().st_size > 250_000_000
        and voices_path.stat().st_size > 20_000_000
    )


def load_kokoro_engine():
    """Singleton loader for Kokoro ONNX runtime."""
    global _KOKORO_INSTANCE
    if _KOKORO_INSTANCE is not None:
        return _KOKORO_INSTANCE

    if not is_kokoro_available():
        return None

    try:
        from kokoro_onnx import Kokoro
        model_path, voices_path = get_model_paths()
        _KOKORO_INSTANCE = Kokoro(str(model_path), str(voices_path))
        log.info("Kokoro-82M ONNX engine initialized successfully.")
        return _KOKORO_INSTANCE
    except Exception as e:
        log.warning(f"Failed to initialize Kokoro engine: {e}")
        return None


def list_voices() -> List[Dict[str, Any]]:
    """Return catalog of available voices with styles and active status."""
    ready = is_kokoro_available()
    out = []
    for k, v in VOICE_LIBRARY.items():
        out.append({
            "key": k,
            **v,
            "ready": ready,
            "engine": "kokoro_onnx",
        })
    return out


def estimate_speech_duration(text: str, speed: float = 1.0, wpm: int = 150) -> float:
    """Accurately estimate speech duration from word count and speaking rate."""
    words = re.findall(r"\w+", text)
    word_count = max(1, len(words))
    # Base duration in seconds = (words / WPM) * 60
    base_dur = (word_count / float(wpm)) * 60.0
    # Adjust for pauses after punctuation (. ? ! : ;)
    punctuation_count = len(re.findall(r"[\.\?\!\:\;]", text))
    pause_time = punctuation_count * 0.35
    total = (base_dur + pause_time) / max(0.5, speed)
    return round(total, 2)


def align_speech_with_whisper(wav_path: Path, reference_text: str) -> List[Dict[str, Any]]:
    """Generate exact millisecond word timestamps using local Faster Whisper on the in-memory speech array."""
    try:
        from . import audio
        model = audio.get_whisper_model()
        if not model:
            return []

        # Read samples directly via soundfile to bypass PyAV audio decoder
        samples, sr = sf.read(str(wav_path))
        if sr != 16000:
            indices = np.round(np.arange(0, len(samples), sr / 16000)).astype(int)
            samples = samples[indices[indices < len(samples)]]

        samples = samples.astype(np.float32)
        segments_gen, _ = model.transcribe(
            samples,
            word_timestamps=True,
            vad_filter=True,
            language="en",
        )

        words = []
        for seg in segments_gen:
            if hasattr(seg, "words") and seg.words:
                for w in seg.words:
                    clean_w = w.word.strip()
                    if clean_w:
                        words.append({
                            "word": clean_w,
                            "start": round(float(w.start), 2),
                            "end": round(float(w.end), 2),
                            "probability": round(float(w.probability), 2),
                        })
        return words
    except Exception as e:
        log.warning(f"Whisper word alignment fallback error: {e}")
        return []


def synthesize_speech(
    text: str,
    voice_key: str = "energetic_commentator",
    speed: float = 1.0,
    language: str = "en-us",
    output_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Synthesize high-fidelity voiceover using local Kokoro-82M neural engine.
    Returns audio path, exact measured duration, sample rate, and word-level alignment.
    """
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("Cannot synthesize empty text.")

    # 1. Resolve voice profile
    profile = VOICE_LIBRARY.get(voice_key)
    if profile:
        voice_id = profile["id"]
        speed_factor = float(speed or profile.get("recommended_speed", 1.0))
        lang_to_use = profile.get("lang", "en-us")
    else:
        # Support direct Kokoro voice IDs (e.g. af_heart, am_adam, af_sky)
        voice_id = voice_key
        speed_factor = float(speed or 1.05)
        lang_to_use = language or "en-us"

    # 2. Check TTS disk cache
    cache_key = hashlib.sha256(f"{voice_id}_{speed_factor:.2f}_{clean_text}".encode("utf-8")).hexdigest()[:16]
    target_wav = output_path or (TTS_CACHE_DIR / f"tts_{voice_key}_{cache_key}.wav")
    meta_json = target_wav.with_suffix(".json")

    if target_wav.exists() and meta_json.exists():
        try:
            cached_meta = json.loads(meta_json.read_text(encoding="utf-8"))
            if target_wav.stat().st_size > 1000:
                return cached_meta
        except Exception:
            pass

    # 3. Synthesize audio
    t0 = time.time()
    kokoro = load_kokoro_engine()

    if kokoro is not None:
        # Run Kokoro-82M ONNX inference
        try:
            samples, sr = kokoro.create(
                clean_text,
                voice=voice_id,
                speed=speed_factor,
                lang=lang_to_use,
            )
            sf.write(str(target_wav), samples, sr)
            measured_dur = round(len(samples) / float(sr), 2)
            engine_used = "kokoro_82m_onnx"
        except Exception as e:
            log.warning(f"Kokoro synthesis failed: {e}; falling back to synthetic generator")
            samples, sr, measured_dur = _generate_synthetic_speech_fallback(clean_text, speed_factor, target_wav)
            engine_used = "synthetic_fallback"
    else:
        samples, sr, measured_dur = _generate_synthetic_speech_fallback(clean_text, speed_factor, target_wav)
        engine_used = "synthetic_fallback"

    inf_time = time.time() - t0
    rtf = round(inf_time / max(0.01, measured_dur), 3)

    # 4. Generate Word-Level Timing Alignment
    word_timings = align_speech_with_whisper(target_wav, clean_text)
    if not word_timings:
        # Fallback to linear proportional word distribution
        words = clean_text.split()
        sec_per_word = measured_dur / max(1, len(words))
        word_timings = [
            {
                "word": w,
                "start": round(i * sec_per_word, 2),
                "end": round((i + 1) * sec_per_word, 2),
                "probability": 1.0,
            }
            for i, w in enumerate(words)
        ]

    result = {
        "audio_path": str(target_wav.resolve()),
        "duration": measured_dur,
        "sample_rate": sr,
        "voice_key": voice_key,
        "voice_name": profile.get("name", voice_id) if profile else voice_id,
        "speed": speed_factor,
        "engine": engine_used,
        "inference_time_sec": round(inf_time, 2),
        "real_time_factor": rtf,
        "text": clean_text,
        "word_timings": word_timings,
    }

    meta_json.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def synthesize_multi_speaker(
    script_turns: List[Dict[str, str]],
    primary_voice: str = "tech_analyst",
    secondary_voice: str = "conversational_female",
    speed: float = 1.0,
    output_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Synthesize multi-speaker dual-host commentary (e.g. Analyst + Co-host).
    Stitches individual voice turns with natural conversational inter-turn pauses.
    """
    if not script_turns:
        raise ValueError("script_turns list cannot be empty.")

    voice_map = {
        "analyst": primary_voice,
        "host": primary_voice,
        "narrator": primary_voice,
        "enthusiast": secondary_voice,
        "co-host": secondary_voice,
        "partner": secondary_voice,
    }

    turn_audios = []
    global_words = []
    current_time_offset = 0.0
    sr = 24000

    for idx, turn in enumerate(script_turns):
        role = turn.get("speaker", "host").lower()
        text = turn.get("text", "").strip()
        if not text:
            continue

        selected_voice = voice_map.get(role, primary_voice if idx % 2 == 0 else secondary_voice)
        turn_res = synthesize_speech(text, voice_key=selected_voice, speed=speed)

        # Read samples
        samples, sr = sf.read(turn_res["audio_path"])
        turn_audios.append(samples)

        # Offset word timings into master timeline
        for wt in turn_res.get("word_timings", []):
            global_words.append({
                "word": wt["word"],
                "start": round(current_time_offset + wt["start"], 2),
                "end": round(current_time_offset + wt["end"], 2),
                "speaker": role,
            })

        current_time_offset += turn_res["duration"]

        # Insert 0.25s natural pause between conversational speaker turns
        if idx < len(script_turns) - 1:
            pause_samples = np.zeros(int(sr * 0.25), dtype=np.float32)
            turn_audios.append(pause_samples)
            current_time_offset += 0.25

    if not turn_audios:
        raise ValueError("No speaker turns were synthesized.")
    combined_audio = np.concatenate(turn_audios, axis=0)
    total_dur = round(len(combined_audio) / float(sr), 2)

    cache_hash = hashlib.sha256(json.dumps(script_turns).encode("utf-8")).hexdigest()[:16]
    out_wav = output_path or (TTS_CACHE_DIR / f"multi_speaker_{cache_hash}.wav")
    sf.write(str(out_wav), combined_audio, sr)

    return {
        "audio_path": str(out_wav.resolve()),
        "duration": total_dur,
        "sample_rate": sr,
        "turn_count": len(script_turns),
        "primary_voice": primary_voice,
        "secondary_voice": secondary_voice,
        "word_timings": global_words,
        "engine": "kokoro_multi_speaker",
    }


def _generate_synthetic_speech_fallback(text: str, speed: float, out_path: Path) -> Tuple[np.ndarray, int, float]:
    """Graceful acoustic sine/harmonic speech fallback when models are loading or unavailable."""
    sr = 24000
    est_dur = estimate_speech_duration(text, speed=speed)
    num_samples = int(sr * est_dur)
    t = np.linspace(0, est_dur, num_samples, endpoint=False)

    # Formant frequencies for natural speech-like cadence
    carrier = 0.15 * np.sin(2 * np.pi * 180 * t) + 0.08 * np.sin(2 * np.pi * 360 * t)
    # Speech modulation envelope
    words = text.split()
    mod_freq = max(1.0, len(words) / est_dur)
    envelope = 0.5 * (1.0 + np.sin(2 * np.pi * mod_freq * t))
    audio_sig = (carrier * envelope).astype(np.float32)

    sf.write(str(out_path), audio_sig, sr)
    return audio_sig, sr, est_dur
