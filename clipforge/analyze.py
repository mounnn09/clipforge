"""Find the moments worth clipping.

Signals (ideas borrowed from clipping-gta-6 / lxgic-clipper):
  loudness  - peaks above the video's own normal level
  jump      - sudden rise vs the previous seconds (screams, reactions, explosions)
  heatmap   - YouTube "Most replayed" graph, when the source has one
  keywords  - hype / GTA words in the Whisper transcript of each candidate
"""
import subprocess, json, threading
import numpy as np
from . import config

SR = 16000
_model = None
_wlock = threading.Lock()   # one Whisper run at a time (CPU heavy); everything else runs in parallel


def video_duration(path):
    """Retrieve actual video duration in seconds using ffprobe."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "format=duration", "-of", "json", str(path)],
                           capture_output=True, text=True, timeout=10)
        j = json.loads(r.stdout)
        return float(j["format"]["duration"])
    except Exception:
        return 0.0


def audio_db(path):
    """Per-second loudness (dB) of the file's audio."""
    raw = subprocess.run([config.FFMPEG, "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(SR),
                          "-f", "s16le", "-"], capture_output=True).stdout
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
    n = len(a) // SR
    if n == 0:
        return np.zeros(0)
    a = a[: n * SR].reshape(n, SR)
    return 20 * np.log10(np.sqrt((a ** 2).mean(axis=1)) + 1e-6)


def norm(x):
    if len(x) == 0:
        return x
    lo, hi = np.percentile(x, 5), np.percentile(x, 99)
    return np.clip((x - lo) / (hi - lo + 1e-9), 0, 1)


def heat_series(info, n):
    h = np.zeros(n)
    for seg in (info or {}).get("heatmap") or []:
        a, b = int(seg["start_time"]), int(np.ceil(seg["end_time"]))
        h[a:min(b, n)] = seg["value"]
    return h


def signal_score(path, info, w):
    db = audio_db(path)
    n = len(db)
    if n == 0:
        # Silent video or no audio track: probe video duration directly
        vdur = int(video_duration(path))
        if vdur > 0:
            return np.full(vdur, 0.5), vdur
        return np.zeros(0), 0
    loud = norm(db - np.median(db))
    jump = np.zeros(n)
    for t in range(5, n):
        jump[t] = db[t] - db[t - 5:t].mean()
    jump = norm(np.clip(jump, 0, None))
    heat = norm(heat_series(info, n))
    has_heat = heat.any()
    wl, wj, wh = w["loudness"], w["jump"], w["heatmap"] if has_heat else 0
    s = (wl * loud + wj * jump + wh * heat) / (wl + wj + wh)
    k = np.ones(5) / 5
    return np.convolve(s, k, mode="same"), n


def pick_windows(score, n, cc, limit):
    lo, tgt, hi = cc["min_seconds"], cc["target_seconds"], cc["max_seconds"]
    s = score.copy()
    out = []
    for _ in range(limit * 3):
        t = int(s.argmax())
        if s[t] <= 0:
            break
        start = max(0, t - int(tgt * 0.6))
        end = min(n, start + tgt)
        start = max(0, end - tgt)
        if end - start >= lo:
            out.append({"start": start, "end": end, "peak": t, "signal": float(score[t])})
        s[max(0, t - tgt):t + tgt] = 0
    return out


def transcribe(path, start, end, model_name):
    """Whisper transcript of one window -> list of {start,end,text} (times relative to the window)."""
    global _model
    try:
        try:
            import av
        except Exception:
            import sys, types
            if "av" not in sys.modules:
                mock_av = types.ModuleType("av")
                mock_av.logging = types.SimpleNamespace(ERROR=0, WARNING=0, INFO=0, set_level=lambda x: None)
                sys.modules["av"] = mock_av
        from faster_whisper import WhisperModel
    except Exception:
        return []
    res = subprocess.run([config.FFMPEG, "-v", "error", "-ss", str(start), "-t", str(end - start), "-i", str(path),
                          "-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"], capture_output=True)
    if res.returncode != 0 or len(res.stdout) == 0:
        return []
    audio = np.frombuffer(res.stdout, dtype=np.int16).astype(np.float32) / 32768  # array input avoids PyAV decoding
    try:
        with _wlock:
            if _model is None:
                _model = WhisperModel(model_name, device="cpu", compute_type="int8")
            segs, _ = _model.transcribe(audio, vad_filter=True, language="en", word_timestamps=True)
            segs = list(segs)
        return [{"start": s.start, "end": s.end, "text": s.text.strip(),
                 "words": [{"w": w.word.strip(), "start": w.start, "end": w.end} for w in (s.words or [])]} for s in segs]
    except Exception:
        return []


def kw_score(text, kws):
    t = text.lower()
    return min(1.0, sum(1 for k in kws if k in t) / 4)


def find_clips(path, info, cfg, log=print):
    cc, w = cfg["clip"], cfg["weights"]
    log("Scanning audio and signals for highlight moments…")
    score, n = signal_score(path, info, w)
    if n < cc["min_seconds"]:
        log("Video too short (below minimum clip seconds)")
        return []
    wins = pick_windows(score, n, cc, cc["max_per_source"] * 2)
    # If video is silent or flat, fallback to evenly distributed candidate windows
    if len(wins) == 0:
        log("No audio peak detected (video may be quiet/silent): slicing video into segments")
        tgt = cc["target_seconds"]
        step = max(tgt, (n - tgt) // max(1, cc["max_per_source"]))
        for st in range(0, max(1, n - cc["min_seconds"]), step):
            en = min(n, st + tgt)
            if en - st >= cc["min_seconds"]:
                wins.append({"start": st, "end": en, "peak": st, "signal": 0.5})
            if len(wins) >= cc["max_per_source"]:
                break
    log(f"{len(wins)} candidate moment(s) identified")
    wk = w["keywords"]
    for i, win in enumerate(wins, 1):
        try:
            win["segments"] = transcribe(path, win["start"], win["end"], cfg["asr"]["model"])
        except Exception as e:
            log(f"transcribe skipped: {e}")
            win["segments"] = []
        win["transcript"] = " ".join(s["text"] for s in win["segments"])
        win["kw"] = kw_score(win["transcript"], cfg["keywords"])
        win["score"] = round((win["signal"] + wk * win["kw"]) / (1 + wk), 3)
    wins = [x for x in wins if x["score"] >= cc["min_score"]]
    if len(wins) == 0 and n >= cc["min_seconds"]:
        # Fallback to keep at least 1 clip even if score is below min_score
        log("No clips exceeded min_score threshold; keeping top window")
        tgt = min(n, cc["target_seconds"])
        wins = [{"start": 0, "end": tgt, "peak": 0, "signal": 0.5, "score": 0.5, "transcript": "", "kw": 0.0, "segments": []}]
    wins.sort(key=lambda x: -x["score"])
    return wins[: cc["max_per_source"]]
