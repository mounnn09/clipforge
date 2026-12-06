"""Audio intelligence engine: Faster Whisper integration (CUDA + CPU fallback),
multilingual / Hindi+English ASR, word-level timestamps, spectral audio event detection,
vocal excitement/reaction cues, and silence detection.
"""
import json
import logging
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import numpy as np
from . import ai_local, config

log = logging.getLogger("clipforge.audio")

SR = 16000
_whisper_models: Dict[Tuple[str, str], Any] = {}
_whisper_active_device: Dict[str, str] = {}
_LOCAL_CACHE_MISSING: set = set()
_lock = threading.Lock()


def _resolve_model_for_language(model_name: str, language: Optional[str]) -> str:
    """Use multilingual Whisper variant when auto-detect or non-English (e.g. Hindi/Hinglish) is requested."""
    lang = (language or "").strip().lower()
    if lang in ("", "auto", "multilingual", "hi", "hi-en", "hinglish") or (lang and not lang.startswith("en")):
        if model_name.endswith(".en"):
            return model_name[:-3]  # e.g. base.en -> base, small.en -> small
    return model_name


def _verify_whisper_model(model: Any) -> None:
    """Execute a tiny 0.2s silence transcribe check to verify CUDA DLLs (cublas/cudnn) actually work."""
    probe = np.zeros(int(SR * 0.2), dtype=np.float32)
    segs, _ = model.transcribe(probe, vad_filter=False, beam_size=1)
    list(segs)


def get_whisper_model(model_name: str = "base.en", language: Optional[str] = None, allow_download: bool = False):
    """Thread-safe lazy loader for Faster-Whisper with CUDA DLL auto-discovery,
    runtime self-test, local-cache-first multilingual resolution, and safe CPU int8 fallback.
    """
    resolved_name = _resolve_model_for_language(model_name, language)
    with _lock:
        if resolved_name in _whisper_active_device:
            dev = _whisper_active_device[resolved_name]
            cached = _whisper_models.get((resolved_name, dev))
            if cached is not None:
                return cached

        ai_local.ensure_cuda_dll_paths()

        # Handle Windows 11 WDAC mock for PyAV if av fails import
        try:
            import av  # noqa: F401
        except Exception:
            import sys
            import types
            if "av" not in sys.modules:
                mock_av = types.ModuleType("av")
                mock_av.logging = types.SimpleNamespace(ERROR=0, WARNING=0, INFO=0, set_level=lambda x: None)
                sys.modules["av"] = mock_av

        from faster_whisper import WhisperModel
        import ctranslate2

        def _try_load(target_model: str, local_only: bool):
            if ctranslate2.get_cuda_device_count() > 0:
                try:
                    from . import hardware
                    v_free = float(hardware.get_gpu_telemetry().get("vram_free_mb", 0) or 0)
                    if v_free < 1200 and ai_local.is_ollama_available():
                        ai_local.unload_models_from_vram()
                        hardware.release_gpu_memory()
                    prof = hardware.select_inference_profile()
                    cuda_ctype = prof.get("whisper_compute_type", "float16") if prof.get("whisper_device") == "cuda" else "float16"
                except Exception:
                    cuda_ctype = "float16"
                try:
                    m_cuda = WhisperModel(target_model, device="cuda", compute_type=cuda_ctype, local_files_only=local_only)
                    _verify_whisper_model(m_cuda)
                    _whisper_models[(target_model, "cuda")] = m_cuda
                    _whisper_active_device[target_model] = "cuda"
                    _whisper_active_device[resolved_name] = "cuda"
                    _whisper_active_device[model_name] = "cuda"
                    log.info(f"Loaded Faster-Whisper '{target_model}' on CUDA ({cuda_ctype})")
                    return m_cuda
                except Exception as cuda_ex:
                    err_str = str(cuda_ex)
                    if local_only and ("local_files_only" in err_str or "cached snapshot" in err_str or isinstance(cuda_ex, FileNotFoundError)):
                        raise
                    log.warning(f"Whisper CUDA probe failed for '{target_model}' ({cuda_ex}); falling back to CPU int8")

            m_cpu = WhisperModel(target_model, device="cpu", compute_type="int8", local_files_only=local_only)
            _verify_whisper_model(m_cpu)
            _whisper_models[(target_model, "cpu")] = m_cpu
            _whisper_active_device[target_model] = "cpu"
            _whisper_active_device[resolved_name] = "cpu"
            _whisper_active_device[model_name] = "cpu"
            log.info(f"Loaded Faster-Whisper '{target_model}' on CPU (int8)")
            return m_cpu

        # Try local cache first for requested model, then multilingual alternatives (small/base/tiny),
        # and fall back to cached base.en if offline/un-cached unless allow_download=True.
        candidates = [resolved_name]
        if resolved_name != model_name:
            for alt in ("small", "base", "tiny"):
                if alt not in candidates:
                    candidates.append(alt)

        for cand in candidates:
            if cand in _LOCAL_CACHE_MISSING:
                continue
            try:
                return _try_load(cand, local_only=True)
            except Exception as ex:
                if "local_files_only" in str(ex) or "cached snapshot" in str(ex) or isinstance(ex, FileNotFoundError):
                    _LOCAL_CACHE_MISSING.add(cand)
                continue

        if allow_download:
            try:
                _LOCAL_CACHE_MISSING.discard(resolved_name)
                return _try_load(resolved_name, local_only=False)
            except Exception as e:
                log.warning(f"Download failed for '{resolved_name}' ({e}); checking cached '{model_name}'")

        return _try_load(model_name, local_only=True)


def get_whisper_device(model_name: str = "base.en", language: Optional[str] = None) -> str:
    resolved = _resolve_model_for_language(model_name, language)
    return _whisper_active_device.get(resolved, _whisper_active_device.get(model_name, "unloaded"))


def unload_whisper_models() -> None:
    """Release cached Whisper models when VRAM needs reclaiming."""
    with _lock:
        _whisper_models.clear()
        _whisper_active_device.clear()
    ai_local.release_gpu_memory() if hasattr(ai_local, "release_gpu_memory") else None


def extract_pcm_audio(video_path: Path, start_sec: float = 0.0, duration_sec: Optional[float] = None) -> np.ndarray:
    """Extract 16kHz mono s16le PCM audio into float32 numpy array."""
    cmd = [config.FFMPEG, "-v", "error"]
    if start_sec and start_sec > 0:
        cmd.extend(["-ss", str(start_sec)])
    if duration_sec is not None:
        cmd.extend(["-t", str(duration_sec)])
    cmd.extend([
        "-i", str(video_path),
        "-vn", "-ac", "1", "-ar", str(SR),
        "-f", "s16le", "-"
    ])
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or len(r.stdout) == 0:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def analyze_audio_events(audio_samples: np.ndarray, duration_sec: float) -> Dict[str, Any]:
    """Analyze loudness curve, spectral features (ZCR, centroid, flux, frequency bands),
    classified audio events (speech bursts, laughter/reaction, impacts/explosions, crowd/applause, music),
    vocal excitement curve, and silence periods.
    """
    if len(audio_samples) == 0 or duration_sec <= 0:
        return {
            "has_audio": False,
            "mean_db": -100.0,
            "max_db": -100.0,
            "min_db": -100.0,
            "is_silent": True,
            "events": [],
            "silence_periods": [{"start": 0.0, "end": round(max(0.0, duration_sec), 2)}],
            "audio_profile": "silent_video",
            "timeline_bins": [],
            "vocal_excitement_peaks": [],
            "music_ratio": 0.0,
            "speech_energy_ratio": 0.0,
        }

    hop = SR // 2  # 0.5s windows (8000 samples)
    total_hops = len(audio_samples) // hop
    if total_hops == 0:
        total_hops = 1
        windows = [audio_samples]
    else:
        trimmed = audio_samples[: total_hops * hop].reshape(total_hops, hop)
        windows = [trimmed[i] for i in range(total_hops)]

    freqs = np.fft.rfftfreq(len(windows[0]), d=1.0 / SR)
    low_mask = (freqs >= 20) & (freqs < 300)
    speech_mask = (freqs >= 300) & (freqs <= 3400)
    high_mask = freqs > 3400
    hann = np.hanning(len(windows[0]))

    db_vals: List[float] = []
    zcr_vals: List[float] = []
    centroids: List[float] = []
    flux_vals: List[float] = []
    speech_band_ratios: List[float] = []
    low_band_ratios: List[float] = []
    high_band_ratios: List[float] = []
    timeline_bins: List[Dict[str, Any]] = []

    prev_mag = None
    for idx, win in enumerate(windows):
        rms = float(np.sqrt(np.mean(win ** 2) + 1e-9))
        db = float(20.0 * np.log10(rms))
        db_vals.append(db)

        # Zero-crossing rate
        signs = np.signbit(win)
        zcr = float(np.mean(signs[1:] != signs[:-1])) if len(win) > 1 else 0.0
        zcr_vals.append(zcr)

        # FFT Spectrum
        spec = np.abs(np.fft.rfft(win * hann)) + 1e-9
        total_e = float(np.sum(spec))
        centroid = float(np.sum(freqs * spec) / total_e)
        centroids.append(centroid)

        norm_spec = spec / total_e
        if prev_mag is not None and len(prev_mag) == len(norm_spec):
            flux = float(np.sum(np.maximum(0.0, norm_spec - prev_mag)))
        else:
            flux = 0.0
        prev_mag = norm_spec
        flux_vals.append(flux)

        low_r = float(np.sum(spec[low_mask]) / total_e)
        sp_r = float(np.sum(spec[speech_mask]) / total_e)
        hi_r = float(np.sum(spec[high_mask]) / total_e)
        low_band_ratios.append(low_r)
        speech_band_ratios.append(sp_r)
        high_band_ratios.append(hi_r)

        timeline_bins.append({
            "t": round(idx * 0.5, 2),
            "db": round(db, 1),
            "zcr": round(zcr, 3),
            "centroid_hz": round(centroid, 0),
            "flux": round(flux, 3),
            "speech_band": round(sp_r, 3),
            "low_band": round(low_r, 3),
            "high_band": round(hi_r, 3),
        })

    mean_db = float(np.mean(db_vals))
    max_db = float(np.max(db_vals))
    min_db = float(np.min(db_vals))
    is_silent = bool(max_db < -48.0)

    silence_periods: List[Dict[str, float]] = []
    events: List[Dict[str, Any]] = []
    vocal_excitement_peaks: List[Dict[str, Any]] = []
    in_silence = False
    silence_start = 0.0
    music_bins = 0
    speech_like_bins = 0

    for idx, db in enumerate(db_vals):
        sec = idx * 0.5
        sp_r = speech_band_ratios[idx]
        low_r = low_band_ratios[idx]
        hi_r = high_band_ratios[idx]
        flux = flux_vals[idx]
        zcr = zcr_vals[idx]
        cent = centroids[idx]

        # Silence tracking (< -38 dB)
        if db < -38.0:
            if not in_silence:
                in_silence = True
                silence_start = sec
        else:
            if in_silence:
                in_silence = False
                if sec - silence_start >= 0.8:
                    silence_periods.append({"start": round(silence_start, 2), "end": round(sec, 2)})

            if sp_r > 0.42 and flux > 0.04 and 500 < cent < 3200:
                speech_like_bins += 1
            elif flux < 0.045 and db > -34.0:
                music_bins += 1

        # Spectral & energy event classification
        if idx >= 4 and db > -28.0:
            prev_avg = float(np.mean(db_vals[idx - 4: idx]))
            delta_db = db - prev_avg
            if delta_db > 8.5:
                if low_r > 0.45 and flux > 0.06:
                    ev_type = "sudden_impact_or_explosion"
                elif sp_r > 0.48 and flux > 0.08:
                    ev_type = "laughter_or_reaction"
                elif hi_r > 0.28 and zcr > 0.14:
                    ev_type = "applause_or_crowd"
                else:
                    ev_type = "audio_intensity_jump"

                events.append({
                    "timestamp": round(sec, 2),
                    "type": ev_type,
                    "delta_db": round(delta_db, 1),
                    "db": round(db, 1),
                    "centroid_hz": round(cent, 0),
                    "flux": round(flux, 3),
                })

        # Vocal excitement / reaction energy (speech band + elevated loudness + flux)
        if db > max(mean_db + 4.5, -24.0) and sp_r > 0.45 and flux > 0.055:
            excitement = min(1.0, max(0.0, ((db - mean_db) / 16.0) * 0.6 + min(1.0, flux / 0.15) * 0.4))
            if excitement >= 0.45:
                vocal_excitement_peaks.append({
                    "timestamp": round(sec, 2),
                    "excitement": round(excitement, 2),
                    "db": round(db, 1),
                })

    if in_silence and (duration_sec - silence_start >= 0.8):
        silence_periods.append({"start": round(silence_start, 2), "end": round(duration_sec, 2)})

    active_bins = max(1, total_hops)
    music_ratio = round(music_bins / active_bins, 2)
    speech_energy_ratio = round(speech_like_bins / active_bins, 2)

    if is_silent:
        profile = "silent_video"
    elif any(e["type"] == "sudden_impact_or_explosion" for e in events) or (len(events) >= 3 and max_db > -12.0):
        profile = "high_action_dynamic"
    elif speech_energy_ratio >= 0.45 and music_ratio < 0.25:
        profile = "dialogue_or_commentary"
    elif len(silence_periods) > (duration_sec / 10.0):
        profile = "sparse_dialogue_ambient"
    elif music_ratio >= 0.40:
        profile = "music_driven"
    else:
        profile = "continuous_soundtrack"

    # Downsample timeline_bins to max ~120 entries for compact JSON storage
    stride = max(1, len(timeline_bins) // 120)
    compact_bins = timeline_bins[::stride]

    return {
        "has_audio": True,
        "mean_db": round(mean_db, 2),
        "max_db": round(max_db, 2),
        "min_db": round(min_db, 2),
        "is_silent": is_silent,
        "events": events[:40],
        "silence_periods": silence_periods,
        "audio_profile": profile,
        "music_ratio": music_ratio,
        "speech_energy_ratio": speech_energy_ratio,
        "vocal_excitement_peaks": vocal_excitement_peaks[:40],
        "timeline_bins": compact_bins,
    }


def _extract_emotion_and_reaction_cues(segments: List[Dict[str, Any]], audio_events: Dict[str, Any]) -> Dict[str, Any]:
    """Detect emotional/reaction cues across speech text and vocal acoustic energy."""
    reaction_markers = {
        "excitement": ["let's go", "lets go", "insane", "crazy", "unbelievable", "omg", "oh my god", "no way", "wtf", "bro", "bro!", "kya", "bhai", "arre", "mast", "zabardast", "amazing", "wow"],
        "humor": ["haha", "lol", "lmao", "funny", "hilarious", "joke", "comedy", "laugh", "hasna", "maza"],
        "surprise_shock": ["what", "wait", "actually", "seriously", "how", "impossible", "whoa", "kya baat", "sach mein"],
        "tension_drama": ["careful", "watch out", "run", "kill", "crash", "police", "cops", "danger", "failed", "died", "mission"],
    }

    cues: List[Dict[str, Any]] = []
    counts = {k: 0 for k in reaction_markers}
    exclamations = 0
    questions = 0

    excitement_times = [p["timestamp"] for p in audio_events.get("vocal_excitement_peaks", [])]

    for seg in segments:
        txt = seg.get("text", "")
        low = txt.lower()
        exclamations += txt.count("!")
        questions += txt.count("?")
        matched_cats = []
        for cat, kws in reaction_markers.items():
            if any(k in low for k in kws):
                counts[cat] += 1
                matched_cats.append(cat)

        seg_mid = (seg["start"] + seg["end"]) / 2.0
        has_vocal_spike = any(abs(t - seg_mid) <= 1.5 for t in excitement_times)
        if matched_cats or has_vocal_spike or "!" in txt:
            intensity = min(1.0, 0.35 + 0.2 * len(matched_cats) + (0.3 if has_vocal_spike else 0.0) + (0.15 if "!" in txt else 0.0))
            cues.append({
                "start": seg["start"],
                "end": seg["end"],
                "types": matched_cats or (["vocal_spike"] if has_vocal_spike else ["emphasis"]),
                "intensity": round(intensity, 2),
                "text": txt[:120],
            })

    dominant = max(counts.items(), key=lambda kv: kv[1])[0] if any(counts.values()) else (
        "vocal_energy" if excitement_times else "neutral_informative"
    )
    return {
        "dominant_tone": dominant,
        "category_counts": counts,
        "exclamation_count": exclamations,
        "question_count": questions,
        "reaction_cues": cues[:30],
    }


def _infer_dialogue_themes(full_transcript: str, segments: List[Dict[str, Any]]) -> List[str]:
    """Infer broad content themes from transcript cues without hardcoding single titles."""
    themes: List[str] = []
    text_lower = (full_transcript or "").lower()
    if any(w in text_lower for w in ("mission", "level", "spawn", "player", "glitch", "map", "game", "fps")):
        themes.append("gaming_action")
    if any(w in text_lower for w in ("podcast", "episode", "guest", "host", "question", "tell us", "agree")):
        themes.append("conversation_discussion")
    if any(w in text_lower for w in ("learn", "explain", "tutorial", "step", "because", "example", "how to")):
        themes.append("educational_explanation")
    if any(w in text_lower for w in ("market", "revenue", "startup", "company", "business", "invest", "growth")):
        themes.append("business_strategy")
    if any(w in text_lower for w in ("news", "breaking", "report", "update", "government", "announced")):
        themes.append("news_commentary")
    if not themes:
        themes.append("spoken_narrative" if segments else "ambient_audio")
    return themes


def _probe_audio_duration(video_path: Path) -> float:
    """Fast duration probe via ffprobe without reading full audio stream into RAM."""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(video_path)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if r.returncode == 0 and r.stdout.strip():
            return float(json.loads(r.stdout).get("format", {}).get("duration") or 0.0)
    except Exception:
        pass
    return 0.0


def load_platform_transcript(video_path: Path) -> Optional[Dict[str, Any]]:
    """Loads cached yt-dlp downloaded transcript JSON (<stem>.transcript.json) if present."""
    p = Path(video_path)
    stem = p.stem
    for suffix in ("_480p_proxy", "_fast_audio"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
    candidates = [
        p.parent / f"{stem}.transcript.json",
        p.parent / f"youtube_{stem}.transcript.json",
        config.SOURCES / f"{stem}.transcript.json",
        config.SOURCES / f"youtube_{stem}.transcript.json",
    ]
    for cp in candidates:
        if cp.exists():
            try:
                data = json.loads(cp.read_text(encoding="utf-8"))
                if data.get("segments"):
                    return data
            except Exception:
                continue
    return None


def transcribe_window(
    video_path: Path,
    start_sec: float,
    end_sec: float,
    model_name: str = "base.en",
    language: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Run high-precision (`beam_size=5`, `word_timestamps=True`) ASR on a narrow clip window [start_sec, end_sec]."""
    dur = max(0.5, float(end_sec) - float(start_sec))
    pcm = extract_pcm_audio(Path(video_path), start_sec=max(0.0, float(start_sec)), duration_sec=dur)
    if len(pcm) < SR // 2:
        return []
    try:
        model = get_whisper_model(model_name, language=language)
        lang_arg = None
        if language and language.lower() not in ("auto", "multilingual", "hi-en", "hinglish"):
            lang_arg = language.split("-")[0].lower()
        with _lock:
            segs, _ = model.transcribe(pcm, vad_filter=True, language=lang_arg, word_timestamps=True, beam_size=5)
            segs = list(segs)
        out: List[Dict[str, Any]] = []
        base = max(0.0, float(start_sec))
        for s in segs:
            txt = s.text.strip()
            if not txt:
                continue
            words = [
                {
                    "w": w.word.strip(),
                    "word": w.word.strip(),
                    "start": round(float(w.start) + base, 2),
                    "end": round(float(w.end) + base, 2),
                    "confidence": round(float(getattr(w, "probability", 0.9)), 2),
                }
                for w in (s.words or [])
                if w.word.strip()
            ]
            out.append({
                "start": round(float(s.start) + base, 2),
                "end": round(float(s.end) + base, 2),
                "text": txt,
                "words": words,
            })
        return out
    except Exception as ex:
        log.debug(f"Window ASR refine skipped: {ex}")
        pt = load_platform_transcript(Path(video_path))
        if pt:
            sliced = []
            for s in pt.get("segments", []):
                if float(s.get("end", 0)) > start_sec and float(s.get("start", 0)) < end_sec:
                    sliced.append(s)
            if sliced:
                return sliced
        return []


def transcribe_full(
    video_path: Path,
    model_name: str = "base.en",
    language: Optional[str] = None,
    audio_samples: Optional[np.ndarray] = None,
    chunk_sec: float = 300.0,
    progress_callback=None,
    cancel_check=None,
) -> Dict[str, Any]:
    """Extract timestamped transcription with word-level timing, language detection,
    audio event classification, and dialogue emotion cues.
    Streams in bounded `chunk_sec` chunks for long media (>5m) to cap RAM <30 MB even on 8h videos.
    """
    video_path = Path(video_path)
    total_dur = (len(audio_samples) / SR) if audio_samples is not None else _probe_audio_duration(video_path)

    # Chunked bounded-RAM execution for long audio sources (> chunk_sec)
    if audio_samples is None and total_dur > max(60.0, float(chunk_sec)):
        chunks_meta = []
        offset = 0.0
        chunk_idx = 0
        all_segments: List[Dict[str, Any]] = []
        all_text_parts: List[str] = []
        all_events: List[Dict[str, Any]] = []
        all_silences: List[Dict[str, float]] = []
        all_peaks: List[Dict[str, Any]] = []
        all_bins: List[Dict[str, Any]] = []
        db_means: List[float] = []
        max_db_overall = -100.0
        min_db_overall = 0.0
        speech_time = 0.0
        total_words = 0
        speech_energy_weights: List[float] = []
        music_weights: List[float] = []
        lang_votes: Dict[str, int] = {}
        lang_probs: List[float] = []

        model = None
        lang_arg = None
        if language and language.lower() not in ("auto", "multilingual", "hi-en", "hinglish"):
            lang_arg = language.split("-")[0].lower()

        # Pre-demux a single 16kHz mono WAV once so 20-96 chunks read in milliseconds without re-opening a 2+ GB MP4
        import tempfile as _tf
        wav_tmp_dir = None
        audio_read_src = video_path
        try:
            wav_tmp_dir = _tf.TemporaryDirectory(prefix="cf_wav_")
            wav_path = Path(wav_tmp_dir.name) / "audio16k.wav"
            r_demux = subprocess.run(
                [config.FFMPEG, "-y", "-v", "error", "-i", str(video_path), "-vn", "-ac", "1", "-ar", str(SR), str(wav_path)],
                capture_output=True,
                timeout=max(60, int(total_dur * 0.05 + 30)),
            )
            if r_demux.returncode == 0 and wav_path.exists() and wav_path.stat().st_size > 1024:
                audio_read_src = wav_path
        except Exception:
            audio_read_src = video_path

        try:
            while offset < total_dur:
                if cancel_check and cancel_check():
                    break
                win_len = min(float(chunk_sec), total_dur - offset)
                if win_len < 0.5:
                    break
                chunk_idx += 1
                pcm = extract_pcm_audio(audio_read_src, start_sec=offset, duration_sec=win_len)
                real_len = len(pcm) / SR if len(pcm) > 0 else win_len
                ev = analyze_audio_events(pcm, real_len)
                if ev.get("has_audio"):
                    db_means.append(float(ev["mean_db"]))
                    max_db_overall = max(max_db_overall, float(ev["max_db"]))
                    min_db_overall = min(min_db_overall, float(ev["min_db"]))
                    speech_energy_weights.append(float(ev.get("speech_energy_ratio", 0.0)))
                    music_weights.append(float(ev.get("music_ratio", 0.0)))
                    for e in ev.get("events", []):
                        ec = dict(e)
                        ec["timestamp"] = round(float(e["timestamp"]) + offset, 2)
                        all_events.append(ec)
                    for sp in ev.get("silence_periods", []):
                        all_silences.append({"start": round(float(sp["start"]) + offset, 2), "end": round(float(sp["end"]) + offset, 2)})
                    for pk in ev.get("vocal_excitement_peaks", []):
                        pkc = dict(pk)
                        pkc["timestamp"] = round(float(pk["timestamp"]) + offset, 2)
                        all_peaks.append(pkc)
                    for b in ev.get("timeline_bins", []):
                        bc = dict(b)
                        bc["t"] = round(float(b["t"]) + offset, 2)
                        all_bins.append(bc)

                if not ev.get("is_silent") and len(pcm) >= SR:
                    try:
                        if model is None:
                            model = get_whisper_model(model_name, language=language)
                        fast_pass1 = bool(total_dur > 900.0)
                        with _lock:
                            if fast_pass1:
                                try:
                                    from faster_whisper import BatchedInferencePipeline
                                    from . import hardware
                                    prof = hardware.select_inference_profile(total_dur)
                                    dyn_bs = max(4, int(prof.get("whisper_batch_size") or 8))
                                    pipe = BatchedInferencePipeline(model=model)
                                    segs, info = pipe.transcribe(
                                        pcm,
                                        batch_size=dyn_bs,
                                        vad_filter=True,
                                        language=lang_arg,
                                        word_timestamps=False,
                                        beam_size=1,
                                    )
                                except Exception:
                                    segs, info = model.transcribe(
                                        pcm,
                                        vad_filter=True,
                                        language=lang_arg,
                                        word_timestamps=False,
                                        beam_size=1,
                                    )
                            else:
                                segs, info = model.transcribe(
                                    pcm,
                                    vad_filter=True,
                                    language=lang_arg,
                                    word_timestamps=True,
                                    beam_size=5,
                                )
                            segs = list(segs)
                        det_l = getattr(info, "language", lang_arg or "en")
                        lang_votes[det_l] = lang_votes.get(det_l, 0) + 1
                        lang_probs.append(float(getattr(info, "language_probability", 0.0) or 0.0))

                        for s in segs:
                            clean_text = s.text.strip()
                            if not clean_text:
                                continue
                            all_text_parts.append(clean_text)
                            speech_time += max(0.0, float(s.end) - float(s.start))
                            words = []
                            for w in (s.words or []):
                                wt = w.word.strip()
                                if not wt:
                                    continue
                                total_words += 1
                                words.append({
                                    "w": wt,
                                    "word": wt,
                                    "start": round(float(w.start) + offset, 2),
                                    "end": round(float(w.end) + offset, 2),
                                    "confidence": round(float(getattr(w, "probability", 0.9)), 2),
                                })
                            all_segments.append({
                                "start": round(float(s.start) + offset, 2),
                                "end": round(float(s.end) + offset, 2),
                                "text": clean_text,
                                "words": words,
                            })
                    except Exception as ex:
                        log.warning(f"Chunked ASR warning at {offset:.0f}s: {ex}")

                del pcm
                chunks_meta.append(round(offset + win_len, 1))
                if progress_callback:
                    progress_callback(f"Audio chunk {chunk_idx} ({offset/60:.1f}–{(offset+win_len)/60:.1f}m)", min(100, int(((offset + win_len) / max(1.0, total_dur)) * 100)))
                offset += win_len
        finally:
            if wav_tmp_dir is not None:
                try:
                    wav_tmp_dir.cleanup()
                except Exception:
                    pass

        has_audio = len(db_means) > 0
        stride = max(1, len(all_bins) // 180)
        mean_db_all = round(float(np.mean(db_means)), 2) if db_means else -100.0
        sp_r = round(float(np.mean(speech_energy_weights)), 2) if speech_energy_weights else 0.0
        mu_r = round(float(np.mean(music_weights)), 2) if music_weights else 0.0
        profile = "silent_video" if (not has_audio or max_db_overall < -48.0) else (
            "high_action_dynamic" if any(e["type"] == "sudden_impact_or_explosion" for e in all_events) else
            "dialogue_or_commentary" if sp_r >= 0.45 and mu_r < 0.25 else "continuous_soundtrack"
        )
        merged_events_dict = {
            "has_audio": has_audio,
            "mean_db": mean_db_all,
            "max_db": round(max_db_overall, 2),
            "min_db": round(min_db_overall, 2) if has_audio else -100.0,
            "is_silent": not has_audio or max_db_overall < -48.0,
            "events": all_events[:160],
            "silence_periods": all_silences[:200],
            "audio_profile": profile,
            "music_ratio": mu_r,
            "speech_energy_ratio": sp_r,
            "vocal_excitement_peaks": all_peaks[:120],
            "timeline_bins": all_bins[::stride],
            "chunked_windows": len(chunks_meta),
        }
        full_transcript = " ".join(all_text_parts)
        pt = load_platform_transcript(video_path)
        if pt and (not all_segments or (pt.get("language") == "hi" and (lang_votes.get("en", 0) > 0 and model_name.endswith(".en")))):
            all_segments = pt["segments"]
            all_text_parts = [s.get("text", "") for s in all_segments if s.get("text")]
            full_transcript = " ".join(all_text_parts)
            lang_votes = {pt.get("language") or "hi": len(all_segments)}
            lang_probs = [0.95]
            speech_time = sum(max(0.0, float(s.get("end", 0)) - float(s.get("start", 0))) for s in all_segments)
            total_words = sum(len(s.get("words") or s.get("text", "").split()) for s in all_segments)

        speech_ratio = round(speech_time / max(1.0, total_dur), 2)
        speech_wpm = round((total_words / max(1.0, speech_time)) * 60.0, 1) if speech_time > 1.0 else 0.0
        emotion_cues = _extract_emotion_and_reaction_cues(all_segments, merged_events_dict)
        detected_lang = max(lang_votes, key=lambda k: lang_votes[k]) if lang_votes else (lang_arg or "en")
        lang_prob = round(float(np.mean(lang_probs)), 3) if lang_probs else 0.0
        themes = _infer_dialogue_themes(full_transcript, all_segments)
        return {
            "has_speech": bool(len(all_segments) > 0),
            "transcript": full_transcript,
            "text": full_transcript,
            "segments": all_segments,
            "detected_language": detected_lang if all_segments else None,
            "language_probability": lang_prob,
            "speech_wpm": speech_wpm,
            "whisper_device": get_whisper_device(model_name, language),
            "audio_events": merged_events_dict,
            "emotion_cues": emotion_cues,
            "dialogue_context": {
                "themes": themes,
                "key_dialogue": [s["text"] for s in all_segments[:5]],
                "speech_duration_ratio": speech_ratio,
            },
        }

    samples = audio_samples if audio_samples is not None else extract_pcm_audio(video_path)
    dur = len(samples) / SR if len(samples) > 0 else 0.0

    audio_events = analyze_audio_events(samples, dur)

    if audio_events["is_silent"] or len(samples) < SR:
        return {
            "has_speech": False,
            "transcript": "",
            "text": "",
            "segments": [],
            "detected_language": None,
            "language_probability": 0.0,
            "speech_wpm": 0.0,
            "audio_events": audio_events,
            "emotion_cues": {"dominant_tone": "silent_or_ambient", "reaction_cues": [], "category_counts": {}},
            "dialogue_context": {
                "themes": ["instrumental_or_ambient", "visual_focus"],
                "key_dialogue": [],
                "speech_duration_ratio": 0.0,
            },
        }

    try:
        model = get_whisper_model(model_name, language=language)
        lang_arg = None
        if language and language.lower() not in ("auto", "multilingual", "hi-en", "hinglish"):
            lang_arg = language.split("-")[0].lower()

        with _lock:
            segs, info = model.transcribe(samples, vad_filter=True, language=lang_arg, word_timestamps=True)
            segs = list(segs)
            if not segs:
                segs, info = model.transcribe(samples, vad_filter=False, language=lang_arg, word_timestamps=True)
                segs = list(segs)

        detected_lang = getattr(info, "language", lang_arg or "en")
        lang_prob = round(float(getattr(info, "language_probability", 0.0) or 0.0), 3)

        processed_segments = []
        full_text_parts = []
        speech_time = 0.0
        total_words = 0

        for s in segs:
            clean_text = s.text.strip()
            if not clean_text:
                continue
            full_text_parts.append(clean_text)
            speech_time += max(0.0, float(s.end) - float(s.start))

            words = []
            for w in (s.words or []):
                wt = w.word.strip()
                if not wt:
                    continue
                total_words += 1
                words.append({
                    "w": wt,
                    "word": wt,
                    "start": round(float(w.start), 2),
                    "end": round(float(w.end), 2),
                    "confidence": round(float(getattr(w, "probability", 0.9)), 2),
                })

            processed_segments.append({
                "start": round(float(s.start), 2),
                "end": round(float(s.end), 2),
                "text": clean_text,
                "words": words,
            })

        full_transcript = " ".join(full_text_parts)
        speech_ratio = round(speech_time / max(1.0, dur), 2)
        speech_wpm = round((total_words / max(1.0, speech_time)) * 60.0, 1) if speech_time > 1.0 else 0.0
        emotion_cues = _extract_emotion_and_reaction_cues(processed_segments, audio_events)
        themes = _infer_dialogue_themes(full_transcript, processed_segments)

        return {
            "has_speech": bool(len(processed_segments) > 0),
            "transcript": full_transcript,
            "text": full_transcript,
            "segments": processed_segments,
            "detected_language": detected_lang,
            "language_probability": lang_prob,
            "speech_wpm": speech_wpm,
            "whisper_device": get_whisper_device(model_name, language),
            "audio_events": audio_events,
            "emotion_cues": emotion_cues,
            "dialogue_context": {
                "themes": themes,
                "key_dialogue": [s["text"] for s in processed_segments[:5]],
                "speech_duration_ratio": speech_ratio,
            },
        }

    except Exception as e:
        log.error(f"Audio transcription failed: {e}", exc_info=True)
        pt = load_platform_transcript(video_path)
        if pt:
            segs = pt.get("segments", [])
            txt = " ".join(s.get("text", "") for s in segs if s.get("text"))
            sp_t = sum(max(0.0, float(s.get("end", 0)) - float(s.get("start", 0))) for s in segs)
            tot_w = sum(len(s.get("words") or s.get("text", "").split()) for s in segs)
            return {
                "has_speech": bool(segs),
                "transcript": txt,
                "text": txt,
                "segments": segs,
                "detected_language": pt.get("language") or "hi",
                "language_probability": 0.95,
                "speech_wpm": round((tot_w / max(1.0, sp_t)) * 60.0, 1) if sp_t > 1.0 else 0.0,
                "whisper_device": "platform_transcript",
                "audio_events": audio_events,
                "emotion_cues": _extract_emotion_and_reaction_cues(segs, audio_events),
                "dialogue_context": {
                    "themes": _infer_dialogue_themes(txt, segs),
                    "key_dialogue": [s["text"] for s in segs[:5]],
                    "speech_duration_ratio": round(sp_t / max(1.0, dur), 2),
                },
            }
        return {
            "has_speech": False,
            "transcript": "",
            "text": "",
            "segments": [],
            "detected_language": None,
            "language_probability": 0.0,
            "speech_wpm": 0.0,
            "audio_events": audio_events,
            "emotion_cues": {"dominant_tone": "error_fallback", "reaction_cues": [], "category_counts": {}},
            "dialogue_context": {"themes": ["processing_fallback"], "key_dialogue": [], "speech_duration_ratio": 0.0},
            "error": str(e),
        }
