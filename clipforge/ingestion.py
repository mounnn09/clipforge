"""Fast, Compliant, Real-Time Observable URL & Local Media Ingestion Engine (Phase 7 + Streaming Fix).

Implements:
- Fast URL validation & explicit authorization/ownership guard (no DRM/auth bypass).
- Metadata-first loading (`yt-dlp --dump-single-json --no-download`) with format size inspection.
- Adaptive Processing Modes (`fast`, `balanced`, `quality`) with automatic `fast` mode default for >=60m videos.
- Unbuffered (`python -u` + `PYTHONUNBUFFERED=1`) yt-dlp execution with structured `--progress-template`
  AND live Windows open-handle `.part` byte tracking in a non-blocking pipe reader loop.
- Stall detection + bounded retry with resumable `--continue` partial preservation.
- Two-channel parallel audio pre-fetch + lightweight analysis proxy -> on-demand native HD clip section fetch.
- Content-based caching & SHA-256 deduplication (`ingestion_cache.json`).
"""
import hashlib
import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from . import config, job_manager

log = logging.getLogger("clipforge.ingestion")

_CACHE_LOCK = threading.Lock()
_CACHE_INDEX_PATH = config.SOURCES / "ingestion_cache.json"

PROCESSING_MODES: Tuple[str, ...] = ("fast", "balanced", "quality")

SUPPORTED_DOMAINS: Tuple[str, ...] = (
    "youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "twitch.tv",
    "kick.com",
    "vimeo.com",
    "dailymotion.com",
    "rumble.com",
    "reddit.com",
    "streamable.com",
)


class IngestionError(Exception):
    def __init__(self, message: str, fallback_to_upload: bool = False, code: str = "ingestion_error", recoverable: bool = True):
        super().__init__(message)
        self.fallback_to_upload = fallback_to_upload
        self.code = code
        self.recoverable = recoverable


def compute_sha256_prefix(file_path: Path, bytes_prefix: int = 16) -> str:
    """Compute SHA-256 hex digest efficiently with chunked I/O."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            blk = f.read(1024 * 1024)
            if not blk:
                break
            h.update(blk)
    return h.hexdigest()[:bytes_prefix]


def extract_canonical_source_key(url: str) -> str:
    """Derive stable cache key for URL (e.g. `youtube:VIDEO_ID` or sha256(url))."""
    parsed = urlparse((url or "").strip())
    host = (parsed.netloc or "").lower().removeprefix("www.")
    if host in ("youtube.com", "m.youtube.com", "youtube-nocookie.com"):
        qs = parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            return f"youtube:{qs['v'][0]}"
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] in ("shorts", "live", "embed"):
            return f"youtube:{parts[1]}"
    elif host == "youtu.be":
        vid = parsed.path.strip("/").split("/")[0]
        if vid:
            return f"youtube:{vid}"
    norm = f"{parsed.scheme}://{host}{parsed.path}?{parsed.query}".rstrip("?")
    return "url:" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def validate_url(url: str, rights_confirmed: bool = True) -> Dict[str, Any]:
    """Validate URL format, protocol safety, supported platform check, and user authorization flag."""
    raw = (url or "").strip()
    if not raw:
        raise IngestionError("Empty URL supplied. Please paste a valid HTTP/HTTPS link or upload a local file.", fallback_to_upload=True, code="empty_url", recoverable=False)

    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise IngestionError(
            "Invalid URL format; only public http/https URLs are supported (or use Direct File Upload).",
            fallback_to_upload=True,
            code="invalid_scheme",
            recoverable=False,
        )

    if not rights_confirmed:
        raise IngestionError(
            "User authorization / ownership confirmation is required before ingesting external media.",
            fallback_to_upload=True,
            code="authorization_required",
            recoverable=False,
        )

    host = parsed.netloc.lower().split(":")[0].removeprefix("www.").removeprefix("m.")
    is_known_platform = any(host == d or host.endswith("." + d) for d in SUPPORTED_DOMAINS)
    canonical_key = extract_canonical_source_key(raw)

    return {
        "valid": True,
        "url": raw,
        "host": host,
        "is_known_platform": is_known_platform,
        "canonical_key": canonical_key,
        "rights_confirmed": bool(rights_confirmed),
    }


def resolve_processing_mode(requested_mode: Optional[str], duration_sec: float = 0.0) -> Tuple[str, bool]:
    """Resolve explicit `fast`/`balanced`/`quality` mode, defaulting >60 min videos to `fast`."""
    req = (requested_mode or "").strip().lower()
    if req in PROCESSING_MODES:
        return req, False
    if float(duration_sec or 0.0) > 3600.0:
        return "fast", True
    return "balanced", False


def select_format_plan(
    processing_mode: str,
    duration_sec: float,
    formats: Optional[List[Dict[str, Any]]] = None,
    max_height_override: Optional[int] = None,
) -> Dict[str, Any]:
    """Select adaptive yt-dlp format selector and estimate total size without forcing 2+ GB streams unnecessarily."""
    fmts = formats or []
    mode = processing_mode if processing_mode in PROCESSING_MODES else "balanced"

    if mode == "fast":
        max_h = 480 if max_height_override is None else min(480, int(max_height_override))
        fmt_expr = (
            f"bv*[height<={max_h}][fps<=30]+ba[ext=m4a]/"
            f"bv*[height<={max_h}]+ba/b[height<={max_h}]/"
            f"bv*[height<=720]+ba/b"
        )
        is_proxy = True
        desc = f"Lightweight <= {max_h}p proxy stream (fast mode)"
    elif mode == "balanced":
        default_h = 720 if float(duration_sec or 0.0) > 1800.0 else 1080
        max_h = default_h if max_height_override is None else min(int(max_height_override), default_h)
        fmt_expr = (
            f"bv*[height<={max_h}][vcodec^=avc1]+ba[ext=m4a]/"
            f"bv*[height<={max_h}]+ba/b[height<={max_h}]/b"
        )
        is_proxy = max_h < 1080
        desc = f"Balanced <= {max_h}p stream"
    else:
        max_h = 1080 if max_height_override is None else int(max_height_override)
        fmt_expr = f"bv*[height<={max_h}]+ba/b[height<={max_h}]/b"
        is_proxy = False
        desc = f"Full-quality <= {max_h}p native stream"

    est_v_bytes = 0
    est_a_bytes = 0
    for f in fmts:
        if f.get("has_drm"):
            continue
        sz = int(f.get("filesize") or f.get("filesize_approx") or 0)
        h = int(f.get("height") or 0)
        vcodec = str(f.get("vcodec") or "none")
        acodec = str(f.get("acodec") or "none")
        if vcodec != "none" and 0 < h <= max_h and sz > 0:
            if est_v_bytes == 0 or h <= max_h:
                est_v_bytes = max(est_v_bytes, sz) if mode != "fast" else min(est_v_bytes or sz, sz) if h >= 360 else est_v_bytes
        elif vcodec == "none" and acodec != "none" and sz > 0:
            if f.get("ext") == "m4a" or est_a_bytes == 0:
                est_a_bytes = min(est_a_bytes or sz, sz) if mode == "fast" else max(est_a_bytes, sz)

    return {
        "processing_mode": mode,
        "format_selector": fmt_expr,
        "target_height": max_h,
        "is_proxy_stream": is_proxy,
        "estimated_total_bytes": est_v_bytes + est_a_bytes,
        "description": desc,
    }


def _load_cache_index() -> Dict[str, Any]:
    config.SOURCES.mkdir(parents=True, exist_ok=True)
    if _CACHE_INDEX_PATH.exists():
        try:
            data = json.loads(_CACHE_INDEX_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("by_key", {})
                data.setdefault("by_hash", {})
                return data
        except Exception:
            pass
    return {"by_key": {}, "by_hash": {}}


def _save_cache_index(index: Dict[str, Any]) -> None:
    config.SOURCES.mkdir(parents=True, exist_ok=True)
    tmp = _CACHE_INDEX_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(index, indent=2), encoding="utf-8")
    tmp.replace(_CACHE_INDEX_PATH)


def lookup_cached_source(canonical_key: Optional[str] = None, content_hash: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Return cached local file & metadata entry if source already downloaded/uploaded cleanly."""
    with _CACHE_LOCK:
        idx = _load_cache_index()
        entry = None
        if canonical_key and canonical_key in idx["by_key"]:
            entry = idx["by_key"][canonical_key]
        elif content_hash and content_hash in idx["by_hash"]:
            entry = idx["by_hash"][content_hash]

        if entry:
            p = Path(entry.get("file_path", ""))
            if p.exists() and p.is_file() and p.stat().st_size > 1024:
                return entry
    return None


def register_source_cache(
    file_path: Path,
    canonical_key: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    audio_path: Optional[Path] = None,
    is_proxy: bool = False,
) -> Dict[str, Any]:
    """Compute SHA-256 digest and store deduplicated source entry in `ingestion_cache.json`."""
    file_path = Path(file_path).resolve()
    content_hash = compute_sha256_prefix(file_path)
    meta = metadata or {}
    rec = {
        "file_path": str(file_path),
        "audio_path": str(audio_path.resolve()) if audio_path and Path(audio_path).exists() else None,
        "canonical_key": canonical_key or f"sha256:{content_hash}",
        "content_hash": content_hash,
        "size_bytes": file_path.stat().st_size,
        "title": meta.get("title") or file_path.stem,
        "duration": float(meta.get("duration") or 0.0),
        "uploader": meta.get("uploader") or meta.get("channel") or "Local Source",
        "thumbnail": meta.get("thumbnail"),
        "is_proxy": bool(is_proxy),
        "cached_at": time.time(),
    }
    with _CACHE_LOCK:
        idx = _load_cache_index()
        idx["by_hash"][content_hash] = rec
        # Only overwrite canonical url key if existing isn't full-res or this is full-res
        if canonical_key:
            existing = idx["by_key"].get(canonical_key)
            if not existing or not is_proxy or existing.get("is_proxy", False):
                idx["by_key"][canonical_key] = rec
        _save_cache_index(idx)
    return rec


def classify_ytdlp_failure(stderr: str) -> Tuple[str, bool]:
    """Translate raw yt-dlp failure into clear message + whether Direct Upload fallback applies."""
    low = job_manager.sanitize_log_message(stderr or "").lower()
    if "drm" in low or "protected" in low:
        return ("Media is DRM-protected. ClipForge will never bypass DRM; upload authorized files directly.", True)
    if "private video" in low or "members-only" in low or "sign in to confirm your age" in low or "cookies" in low:
        return ("Source requires private authentication or membership. Only authorized public/owned media is supported; use Direct Upload if you own the file.", True)
    if "unsupported url" in low:
        return ("URL platform/format is not supported for automated fetch; use Direct File Upload.", True)
    if "video unavailable" in low or "unavailable" in low:
        return ("Source video is unavailable or deleted.", False)
    if "not available in your country" in low or "geo" in low:
        return ("Source video is geographically restricted and unavailable from this location.", True)
    if "timed out" in low or "timeout" in low or "stalled" in low:
        return ("Network transfer timed out or stalled after retries. Partial data was preserved where possible.", True)
    clean_lines = [line.strip() for line in job_manager.sanitize_log_message(stderr or "").splitlines() if line.strip()]
    last_line = clean_lines[-1] if clean_lines else "Download error"
    return (f"Ingestion error: {last_line[:220]}", True)


def fetch_url_metadata(
    url: str,
    timeout_sec: int = 25,
    max_retries: int = 2,
    rights_confirmed: bool = True,
    ignore_cache: bool = False,
) -> Dict[str, Any]:
    """Metadata-first inspection without downloading video bytes. Checks local cache & sources first."""
    v = validate_url(url, rights_confirmed=rights_confirmed)
    ckey = v["canonical_key"]

    if not ignore_cache:
        cached = lookup_cached_source(canonical_key=ckey)
        if cached:
            return {
                "cache_hit": True,
                "canonical_key": ckey,
                "file_path": cached["file_path"],
                "audio_path": cached.get("audio_path"),
                "title": cached.get("title"),
                "duration": cached.get("duration", 0.0),
                "uploader": cached.get("uploader"),
                "thumbnail": cached.get("thumbnail"),
                "is_proxy": bool(cached.get("is_proxy", False)),
                "availability": "cached_local",
                "formats": [],
            }

        if ckey.startswith("youtube:"):
            vid_id = ckey.split(":", 1)[1]
            for cand_name, is_px in ((f"{vid_id}.mp4", False), (f"{vid_id}_proxy480.mp4", True)):
                cand_mp4 = config.SOURCES / cand_name
                cand_json = config.SOURCES / f"{vid_id}.info.json"
                if cand_mp4.exists() and cand_mp4.stat().st_size > 1024:
                    meta = {}
                    if cand_json.exists():
                        try:
                            meta = json.loads(cand_json.read_text(encoding="utf-8"))
                        except Exception:
                            pass
                    reg = register_source_cache(cand_mp4, canonical_key=ckey, metadata=meta, is_proxy=is_px)
                    return {
                        "cache_hit": True,
                        "canonical_key": ckey,
                        "id": vid_id,
                        "file_path": reg["file_path"],
                        "title": reg["title"],
                        "duration": reg["duration"],
                        "uploader": reg["uploader"],
                        "thumbnail": reg["thumbnail"],
                        "is_proxy": is_px,
                        "availability": "cached_sources_dir",
                        "formats": meta.get("formats", []),
                    }

    # Check if an earlier aborted run already saved `<vid_id>.info.json`
    if ckey.startswith("youtube:"):
        vid_id = ckey.split(":", 1)[1]
        saved_json = config.SOURCES / f"{vid_id}.info.json"
        if saved_json.exists() and saved_json.stat().st_size > 512:
            try:
                data = json.loads(saved_json.read_text(encoding="utf-8"))
                if data.get("has_drm") or any(f.get("has_drm") for f in (data.get("formats") or []) if f.get("vcodec") != "none"):
                    raise IngestionError(
                        "Source stream contains DRM protection; ClipForge does not bypass DRM.",
                        fallback_to_upload=True,
                        code="drm_protected",
                        recoverable=False,
                    )
                return {
                    "cache_hit": False,
                    "canonical_key": ckey,
                    "id": data.get("id") or vid_id,
                    "title": data.get("title") or "Untitled Video",
                    "duration": float(data.get("duration") or 0.0),
                    "uploader": data.get("uploader") or data.get("channel") or "Creator",
                    "thumbnail": data.get("thumbnail"),
                    "categories": data.get("categories") or [],
                    "availability": data.get("availability") or "public",
                    "webpage_url": data.get("webpage_url") or url,
                    "formats": data.get("formats") or [],
                }
            except IngestionError:
                raise
            except Exception:
                pass

    cmd = [
        sys.executable, "-u", "-m", "yt_dlp",
        "--dump-single-json",
        "--no-download",
        "--no-playlist",
        "--js-runtimes", "node",
        "--socket-timeout", str(max(6, int(timeout_sec // 2))),
        url,
    ]
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    last_err = ""
    for attempt in range(max_retries + 1):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec, env=env)
            if r.returncode == 0 and r.stdout.strip():
                data = json.loads(r.stdout)
                if data.get("has_drm") or any(f.get("has_drm") for f in (data.get("formats") or []) if f.get("vcodec") != "none"):
                    raise IngestionError(
                        "Source stream contains DRM protection; ClipForge does not bypass DRM.",
                        fallback_to_upload=True,
                        code="drm_protected",
                        recoverable=False,
                    )
                vid_id = data.get("id")
                if vid_id:
                    try:
                        (config.SOURCES / f"{vid_id}.info.json").write_text(json.dumps(data), encoding="utf-8")
                    except Exception:
                        pass
                return {
                    "cache_hit": False,
                    "canonical_key": ckey,
                    "id": vid_id,
                    "title": data.get("title") or "Untitled Video",
                    "duration": float(data.get("duration") or 0.0),
                    "uploader": data.get("uploader") or data.get("channel") or "Creator",
                    "thumbnail": data.get("thumbnail"),
                    "categories": data.get("categories") or [],
                    "availability": data.get("availability") or "public",
                    "webpage_url": data.get("webpage_url") or url,
                    "formats": data.get("formats") or [],
                }
            last_err = r.stderr or r.stdout
        except subprocess.TimeoutExpired:
            last_err = "Metadata fetch timed out"
        except IngestionError:
            raise
        except Exception as e:
            last_err = str(e)
        if attempt < max_retries:
            time.sleep(min(4.0, 1.0 * (attempt + 1)))

    msg, fallback = classify_ytdlp_failure(last_err)
    raise IngestionError(msg, fallback_to_upload=fallback, code="metadata_failed", recoverable=True)


def cleanup_partial_downloads(max_age_hours: float = 12.0) -> Dict[str, Any]:
    """Remove abandoned `.part` / `.ytdl` / temporary transfer artifacts older than cutoff."""
    cutoff = time.time() - max_age_hours * 3600.0
    removed = 0
    reclaimed_bytes = 0
    if not config.SOURCES.exists():
        return {"removed_files": 0, "reclaimed_mb": 0.0}

    for pattern in ("*.part", "*.ytdl", "*.temp", "*.f*.mp4", "*.f*.webm"):
        for fp in config.SOURCES.glob(pattern):
            try:
                st = fp.stat()
                if st.st_mtime <= cutoff:
                    sz = st.st_size
                    fp.unlink()
                    removed += 1
                    reclaimed_bytes += sz
            except Exception:
                pass
    return {"removed_files": removed, "reclaimed_mb": round(reclaimed_bytes / (1024 * 1024), 2)}


def _parse_ytdlp_number(raw: str) -> Optional[float]:
    s = (raw or "").strip().replace(",", "")
    if not s or s.upper() in ("NA", "N/A", "NONE", "UNKNOWN"):
        return None
    s = s.rstrip("%")
    try:
        val = float(s)
        return val if val >= 0 else None
    except Exception:
        return None


def _parse_progress_line(line: str) -> Optional[Dict[str, Any]]:
    """Parse structured `CLIPFORGE_PROG|...` or fallback yt-dlp download line."""
    if line.startswith("CLIPFORGE_PROG|"):
        parts = line.split("|")
        if len(parts) >= 8:
            status = parts[1].strip()
            pct = _parse_ytdlp_number(parts[2])
            dl_b = _parse_ytdlp_number(parts[3])
            tot_b = _parse_ytdlp_number(parts[4]) or _parse_ytdlp_number(parts[5])
            spd = _parse_ytdlp_number(parts[6])
            eta = _parse_ytdlp_number(parts[7])
            return {
                "status": status,
                "percent": pct,
                "downloaded_bytes": int(dl_b) if dl_b is not None else None,
                "total_bytes": int(tot_b) if tot_b is not None else None,
                "speed_bps": float(spd) if spd is not None else None,
                "eta_seconds": float(eta) if eta is not None else None,
            }
    m = re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%", line)
    if m:
        return {"status": "downloading", "percent": float(m.group(1))}
    return None


def _run_monitored_ytdlp(
    cmd: List[str],
    vid_tag: str,
    job_id: Optional[str],
    progress_cb: Optional[Callable[[str, int, Dict[str, Any]], None]],
    cancel_check: Optional[Callable[[], bool]],
    timeout_sec: int,
    stall_timeout_sec: float,
    estimated_total_bytes: int = 0,
    pct_base: int = 15,
    pct_span: int = 65,
) -> Tuple[int, List[str], Optional[Path]]:
    """Execute yt-dlp with unbuffered stdout, reader thread, `.part` open-handle telemetry, and stall watchdog."""
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
    )
    if job_id:
        job_manager.register_job_subprocess(job_id, proc)

    line_q: "queue.Queue[Optional[str]]" = queue.Queue()

    def _reader() -> None:
        try:
            assert proc.stdout is not None
            buf: List[str] = []
            while True:
                ch = proc.stdout.read(1)
                if not ch:
                    if buf:
                        line_q.put("".join(buf))
                    break
                if ch in ("\n", "\r"):
                    if buf:
                        line_q.put("".join(buf))
                        buf.clear()
                else:
                    buf.append(ch)
        except Exception:
            pass
        finally:
            line_q.put(None)

    threading.Thread(target=_reader, daemon=True).start()

    lines: List[str] = []
    filepath: Optional[Path] = None
    t0 = time.time()
    deadline = t0 + max(60, int(timeout_sec))
    last_activity_ts = t0
    last_bytes = 0
    known_total_bytes = int(estimated_total_bytes or 0)
    last_speed_bps = 0.0
    last_eta_s: Optional[float] = None
    last_emit = 0.0
    merging_notified = False
    eof_seen = False

    try:
        while True:
            if (cancel_check and cancel_check()) or (job_id and job_manager.is_job_cancelled(job_id)):
                if job_id:
                    job_manager.terminate_job_subprocesses(job_id, release_gpu=False)
                else:
                    job_manager._kill_process_tree(proc)
                raise IngestionError("Download cancelled by user.", fallback_to_upload=False, code="cancelled", recoverable=False)

            # Drain any pending pipe lines quickly
            drained_any = False
            while True:
                try:
                    item = line_q.get(timeout=0.5 if not drained_any else 0.0)
                except queue.Empty:
                    break
                drained_any = True
                if item is None:
                    eof_seen = True
                    break
                lc = job_manager.sanitize_log_message(item.strip())
                if not lc:
                    continue
                if not lc.startswith("CLIPFORGE_PROG|"):
                    lines.append(lc)
                    if len(lines) > 250:
                        lines = lines[-200:]

                # Output path detection (`--print after_move:filepath`)
                if (lc.endswith(".mp4") or lc.endswith(".mkv") or lc.endswith(".webm")) and "://" not in lc and Path(lc).exists():
                    filepath = Path(lc)
                    last_activity_ts = time.time()
                    continue

                if "[Merger]" in lc or "[ffmpeg]" in lc or "Merging formats" in lc:
                    last_activity_ts = time.time()
                    if not merging_notified:
                        merging_notified = True
                        if progress_cb:
                            progress_cb("merging", pct_base + pct_span, {
                                "downloaded_bytes": last_bytes,
                                "total_bytes": known_total_bytes or last_bytes,
                                "speed_bps": 0.0,
                                "eta_seconds": None,
                                "elapsed_s": round(time.time() - t0, 1),
                                "last_progress_at": last_activity_ts,
                                "message": "Merging audio & video streams via FFmpeg...",
                            })
                    continue

                parsed = _parse_progress_line(lc)
                if parsed:
                    now = time.time()
                    dl_b = parsed.get("downloaded_bytes")
                    tot_b = parsed.get("total_bytes")
                    spd = parsed.get("speed_bps")
                    eta = parsed.get("eta_seconds")
                    pct_val = parsed.get("percent")
                    if tot_b and tot_b > known_total_bytes:
                        known_total_bytes = tot_b
                    if dl_b is not None and dl_b > last_bytes:
                        last_bytes = dl_b
                        last_activity_ts = now
                    if spd is not None and spd > 0:
                        last_speed_bps = spd
                        last_activity_ts = now
                    if eta is not None:
                        last_eta_s = eta
                    if now - last_emit >= 1.0:
                        last_emit = now
                        eff_pct = pct_val
                        if eff_pct is None and known_total_bytes > 0 and last_bytes > 0:
                            eff_pct = min(100.0, (last_bytes / known_total_bytes) * 100.0)
                        mapped = pct_base + int((float(eff_pct or 0.0) / 100.0) * pct_span)
                        if progress_cb:
                            progress_cb("downloading", mapped, {
                                "percent": round(float(eff_pct or 0.0), 1),
                                "downloaded_bytes": last_bytes,
                                "total_bytes": known_total_bytes,
                                "speed_bps": round(last_speed_bps, 1),
                                "eta_seconds": round(last_eta_s, 1) if last_eta_s is not None else None,
                                "elapsed_s": round(now - t0, 1),
                                "last_progress_at": now,
                                "line": lc if not lc.startswith("CLIPFORGE_PROG|") else None,
                            })
                elif "[youtube]" in lc or "[download] Destination:" in lc or "[info]" in lc:
                    last_activity_ts = time.time()
                    if progress_cb and time.time() - last_emit >= 1.0:
                        last_emit = time.time()
                        progress_cb("downloading_info", pct_base, {
                            "line": lc,
                            "elapsed_s": round(time.time() - t0, 1),
                            "last_progress_at": last_activity_ts,
                        })

            now = time.time()
            # Also inspect open `.part` file handle directly so NTFS caching or slow writes never look stuck
            part_bytes, _ = job_manager.probe_active_part_bytes(vid_tag, sources_dir=config.SOURCES)
            if part_bytes > last_bytes:
                dt = max(0.5, now - last_activity_ts)
                inferred_spd = (part_bytes - last_bytes) / dt
                last_bytes = part_bytes
                if last_speed_bps <= 0 or (now - last_emit >= 2.0):
                    last_speed_bps = inferred_spd
                last_activity_ts = now
                if known_total_bytes > last_bytes and last_speed_bps > 1.0:
                    last_eta_s = (known_total_bytes - last_bytes) / last_speed_bps
                else:
                    last_eta_s = None
                if now - last_emit >= 1.0 and progress_cb:
                    last_emit = now
                    eff_pct = min(100.0, (last_bytes / known_total_bytes) * 100.0) if known_total_bytes > 0 else 0.0
                    mapped = pct_base + int((eff_pct / 100.0) * pct_span)
                    progress_cb("downloading", mapped, {
                        "percent": round(eff_pct, 1),
                        "downloaded_bytes": last_bytes,
                        "total_bytes": known_total_bytes,
                        "speed_bps": round(last_speed_bps, 1),
                        "eta_seconds": round(last_eta_s, 1) if last_eta_s is not None else None,
                        "elapsed_s": round(now - t0, 1),
                        "last_progress_at": now,
                    })

            if proc.poll() is not None and eof_seen:
                break

            if now > deadline:
                if job_id:
                    job_manager.terminate_job_subprocesses(job_id, release_gpu=False)
                else:
                    job_manager._kill_process_tree(proc)
                raise IngestionError(
                    f"Download exceeded total time limit ({timeout_sec}s); partial files preserved.",
                    fallback_to_upload=True,
                    code="timeout",
                    recoverable=True,
                )

            if not merging_notified and (now - last_activity_ts) > stall_timeout_sec:
                if job_id:
                    job_manager.terminate_job_subprocesses(job_id, release_gpu=False)
                else:
                    job_manager._kill_process_tree(proc)
                raise IngestionError(
                    f"Transfer stalled (0 bytes & no activity for {now - last_activity_ts:.0f}s); partial files preserved.",
                    fallback_to_upload=True,
                    code="stalled",
                    recoverable=True,
                )

            if proc.poll() is not None and line_q.empty():
                break

        try:
            proc.stdout and proc.stdout.close()
        except Exception:
            pass
        rc = proc.wait()
        return rc, lines, filepath
    finally:
        if proc.poll() is None:
            job_manager._kill_process_tree(proc)
        if job_id:
            job_manager.unregister_job_subprocess(job_id, proc)


def fetch_hd_clip_section(
    url: str,
    start_sec: float,
    end_sec: float,
    out_path: Path,
    vid_tag: str,
    job_id: Optional[str] = None,
    max_height: int = 1080,
    timeout_sec: int = 120,
) -> Dict[str, Any]:
    """Fetch native high-resolution clip segment for winning timestamps via `--download-sections`."""
    pad_before = max(0.0, float(start_sec) - 2.0)
    pad_after = float(end_sec) + 2.0
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists() and out_path.stat().st_size > 10_000:
        return {
            "ok": True,
            "file_path": str(out_path),
            "section_start": pad_before,
            "section_end": pad_after,
            "offset_sec": round(float(start_sec) - pad_before, 3),
            "cached": True,
        }

    tpl = str(out_path.with_suffix("")) + ".%(ext)s"
    cmd = [
        sys.executable, "-u", "-m", "yt_dlp",
        "--no-playlist", "--js-runtimes", "node",
        "-f", f"bv*[height<={int(max_height)}]+ba/b[height<={int(max_height)}]/b",
        "--download-sections", f"*{pad_before:.2f}-{pad_after:.2f}",
        "--merge-output-format", "mp4",
        "-o", tpl,
        url,
    ]
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    if job_id:
        job_manager.register_job_subprocess(job_id, proc)
    try:
        stdout_txt, _ = proc.communicate(timeout=timeout_sec)
        if proc.returncode == 0 and out_path.exists() and out_path.stat().st_size > 10_000:
            return {
                "ok": True,
                "file_path": str(out_path),
                "section_start": pad_before,
                "section_end": pad_after,
                "offset_sec": round(float(start_sec) - pad_before, 3),
                "cached": False,
            }
        return {"ok": False, "reason": job_manager.sanitize_log_message((stdout_txt or "")[-200:])}
    except Exception as ex:
        return {"ok": False, "reason": str(ex)}
    finally:
        if job_id:
            job_manager.unregister_job_subprocess(job_id, proc)


def ingest_url(
    url: str,
    progress_cb: Optional[Callable[[str, int, Dict[str, Any]], None]] = None,
    on_audio_ready: Optional[Callable[[Path, Dict[str, Any]], None]] = None,
    rights_confirmed: bool = True,
    max_height: Optional[int] = None,
    timeout_sec: Optional[int] = None,
    early_audio_parallel: bool = True,
    processing_mode: Optional[str] = None,
    job_id: Optional[str] = None,
    stall_timeout_sec: float = 45.0,
    max_download_retries: int = 2,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    """Metadata-first resumable URL ingestion with adaptive fast/balanced/quality modes,
    real-time unbuffered byte/speed/ETA progress, stall recovery, and early audio readiness.
    """
    t_start = time.time()
    meta = fetch_url_metadata(url, rights_confirmed=rights_confirmed)
    t_meta = round(time.time() - t_start, 3)

    dur = float(meta.get("duration") or 0.0)
    eff_mode, auto_fast = resolve_processing_mode(processing_mode, dur)
    fmt_plan = select_format_plan(
        eff_mode,
        dur,
        formats=meta.get("formats"),
        max_height_override=max_height,
    )

    if progress_cb:
        progress_cb("metadata_ready", 15, {
            **meta,
            "processing_mode": eff_mode,
            "auto_selected_fast": auto_fast,
            "estimated_total_bytes": fmt_plan["estimated_total_bytes"],
            "is_proxy_stream": fmt_plan["is_proxy_stream"],
            "format_description": fmt_plan["description"],
            "time_to_first_preview_s": t_meta,
        })

    # Fast cache hit -> return immediately unless quality mode requested and only 480p proxy is cached
    if meta.get("cache_hit") and meta.get("file_path") and not (eff_mode == "quality" and meta.get("is_proxy")):
        fp = Path(meta["file_path"])
        if on_audio_ready:
            aud_p = Path(meta["audio_path"]) if meta.get("audio_path") else fp
            on_audio_ready(aud_p, meta)
        return {
            "status": "cached",
            "cache_hit": True,
            "file_path": str(fp),
            "audio_path": meta.get("audio_path") or str(fp),
            "metadata": meta,
            "processing_mode": eff_mode,
            "is_proxy_stream": bool(meta.get("is_proxy", False)),
            "time_to_first_preview_s": t_meta,
            "total_ingestion_s": t_meta,
        }

    ckey = meta["canonical_key"]
    vid_tag = meta.get("id") or ckey.replace(":", "_")
    audio_out = config.SOURCES / f"{vid_tag}_fast_audio.m4a"
    audio_thread = None

    if early_audio_parallel and (on_audio_ready is not None or eff_mode == "fast"):
        def _fetch_audio() -> None:
            if audio_out.exists() and audio_out.stat().st_size > 10_000:
                if on_audio_ready:
                    on_audio_ready(audio_out, meta)
                return
            cmd_a = [
                sys.executable, "-u", "-m", "yt_dlp",
                "--no-playlist", "--continue", "--retries", "3",
                "--js-runtimes", "node", "--socket-timeout", "15",
                "-f", "ba[abr<=96][ext=m4a]/ba[ext=m4a]/ba",
                "-o", str(audio_out),
                url,
            ]
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
            proc_a = None
            try:
                proc_a = subprocess.Popen(cmd_a, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
                if job_id:
                    job_manager.register_job_subprocess(job_id, proc_a)
                proc_a.communicate(timeout=max(120, int(dur * 0.25 + 60)))
                if proc_a.returncode == 0 and audio_out.exists() and audio_out.stat().st_size > 1024:
                    if on_audio_ready:
                        on_audio_ready(audio_out, meta)
            except Exception as ex:
                log.debug(f"Parallel audio pre-fetch skipped: {ex}")
            finally:
                if proc_a is not None and job_id:
                    job_manager.unregister_job_subprocess(job_id, proc_a)

        audio_thread = threading.Thread(target=_fetch_audio, daemon=True)
        audio_thread.start()

    target_stem = f"{vid_tag}_proxy480" if fmt_plan["is_proxy_stream"] else vid_tag
    out_tpl = str(config.SOURCES / f"{target_stem}.%(ext)s")
    cmd_v = [
        sys.executable, "-u", "-m", "yt_dlp",
        "--newline", "--continue",
        "--retries", "4", "--fragment-retries", "4",
        "--concurrent-fragments", "4",
        "--js-runtimes", "node",
        "--socket-timeout", "20", "--no-playlist",
        "--progress-template",
        "download:CLIPFORGE_PROG|%(progress.status)s|%(progress._percent_str)s|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s",
        "-f", fmt_plan["format_selector"],
        "--merge-output-format", "mp4",
        "--write-info-json",
        "-o", out_tpl,
        "--print", "after_move:filepath",
        url,
    ]

    # Scale timeout sensibly for 10m-8h sources unless caller forced specific timeout
    eff_timeout = int(timeout_sec) if timeout_sec is not None else max(300, int(dur * 1.5 + 300))

    attempt = 0
    filepath: Optional[Path] = None
    lines: List[str] = []
    rc = 1

    while attempt <= max_download_retries:
        try:
            rc, lines, filepath = _run_monitored_ytdlp(
                cmd=cmd_v,
                vid_tag=vid_tag,
                job_id=job_id,
                progress_cb=progress_cb,
                cancel_check=cancel_check,
                timeout_sec=eff_timeout,
                stall_timeout_sec=stall_timeout_sec,
                estimated_total_bytes=fmt_plan["estimated_total_bytes"],
                pct_base=15,
                pct_span=29,
            )
            if rc == 0:
                break
            msg, fallback = classify_ytdlp_failure("\n".join(lines[-15:]))
            if not fallback or attempt >= max_download_retries:
                raise IngestionError(msg, fallback_to_upload=fallback, code="download_failed", recoverable=fallback)
        except IngestionError as ie:
            if not ie.recoverable or ie.code == "cancelled" or attempt >= max_download_retries:
                raise
            attempt += 1
            backoff_s = min(12, 3 * attempt)
            if progress_cb:
                progress_cb("retrying", 15, {
                    "retry_count": attempt,
                    "backoff_s": backoff_s,
                    "reason": str(ie),
                })
            time.sleep(backoff_s)
            continue

        attempt += 1
        backoff_s = min(12, 3 * attempt)
        if progress_cb:
            progress_cb("retrying", 15, {
                "retry_count": attempt,
                "backoff_s": backoff_s,
                "reason": lines[-1] if lines else f"yt-dlp exited with code {rc}",
            })
        time.sleep(backoff_s)

    if audio_thread is not None and audio_thread.is_alive():
        audio_thread.join(timeout=3.0)

    if filepath is None:
        cand = config.SOURCES / f"{target_stem}.mp4"
        if cand.exists():
            filepath = cand
        else:
            raise IngestionError("Download finished but output file was missing.", fallback_to_upload=True, code="missing_output")

    reg = register_source_cache(
        filepath,
        canonical_key=ckey,
        metadata=meta,
        audio_path=audio_out if audio_out.exists() else None,
        is_proxy=fmt_plan["is_proxy_stream"],
    )
    if progress_cb:
        progress_cb("ready", 45, {
            **reg,
            "processing_mode": eff_mode,
            "is_proxy_stream": fmt_plan["is_proxy_stream"],
            "downloaded_bytes": reg["size_bytes"],
            "total_bytes": reg["size_bytes"],
        })

    return {
        "status": "downloaded",
        "cache_hit": False,
        "file_path": reg["file_path"],
        "audio_path": reg.get("audio_path") or reg["file_path"],
        "metadata": meta,
        "processing_mode": eff_mode,
        "is_proxy_stream": fmt_plan["is_proxy_stream"],
        "content_hash": reg["content_hash"],
        "retry_count": attempt,
        "time_to_first_preview_s": t_meta,
        "total_ingestion_s": round(time.time() - t_start, 3),
    }


def ingest_uploaded_file(file_path: Path, title: Optional[str] = None, rights_confirmed: bool = True) -> Dict[str, Any]:
    """Direct user-upload ingestion with duplicate content SHA-256 detection."""
    if not rights_confirmed:
        raise IngestionError("Authorization/ownership confirmation required.", fallback_to_upload=False, code="authorization_required")
    p = Path(file_path)
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"Uploaded file not found: {p}")

    content_hash = compute_sha256_prefix(p)
    dup = lookup_cached_source(content_hash=content_hash)
    if dup:
        return {
            "status": "duplicate_cached",
            "duplicate_detected": True,
            "file_path": dup["file_path"],
            "original_file": str(p),
            "content_hash": content_hash,
            "metadata": dup,
        }

    meta = {"title": title or p.stem}
    try:
        r = subprocess.run([
            "ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags=title", "-of", "json", str(p)
        ], capture_output=True, text=True, timeout=8)
        if r.returncode == 0:
            fmt = json.loads(r.stdout).get("format", {})
            meta["duration"] = float(fmt.get("duration") or 0.0)
            if not title and fmt.get("tags", {}).get("title"):
                meta["title"] = fmt["tags"]["title"]
    except Exception:
        pass

    reg = register_source_cache(p, canonical_key=f"upload:{content_hash}", metadata=meta)
    return {
        "status": "uploaded",
        "duplicate_detected": False,
        "file_path": reg["file_path"],
        "content_hash": content_hash,
        "metadata": reg,
    }


def _parse_vtt_ts(ts: str) -> float:
    parts = ts.strip().replace(",", ".").split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return 0.0


def _parse_json3_subtitles(json3_path: Path) -> List[Dict[str, Any]]:
    data = json.loads(json3_path.read_text(encoding="utf-8"))
    out: List[Dict[str, Any]] = []
    for ev in data.get("events", []):
        segs = ev.get("segs")
        if not segs:
            continue
        t_ms = int(ev.get("tStartMs") or 0)
        d_ms = int(ev.get("dDurationMs") or 2000)
        st = round(t_ms / 1000.0, 3)
        en = round((t_ms + max(250, d_ms)) / 1000.0, 3)
        words: List[Dict[str, Any]] = []
        raw_parts: List[str] = []
        for idx, sg in enumerate(segs):
            txt = str(sg.get("utf8") or "").replace("\n", " ").strip()
            if not txt:
                continue
            raw_parts.append(txt)
            w_off = int(sg.get("tOffsetMs") or 0)
            w_st = round((t_ms + w_off) / 1000.0, 3)
            if idx + 1 < len(segs) and segs[idx + 1].get("tOffsetMs") is not None:
                w_en = round((t_ms + int(segs[idx + 1]["tOffsetMs"])) / 1000.0, 3)
            else:
                w_en = en
            for tok in txt.split():
                words.append({"w": tok, "word": tok, "start": w_st, "end": max(w_st + 0.08, w_en)})
        full_tx = re.sub(r"\s+", " ", " ".join(raw_parts)).strip()
        if not full_tx or full_tx.startswith("[") and full_tx.endswith("]"):
            continue
        if out and out[-1]["text"] == full_tx and st <= out[-1]["end"] + 0.25:
            out[-1]["end"] = max(out[-1]["end"], en)
            continue
        out.append({"start": st, "end": en, "text": full_tx, "words": words})
    # Clamp rolling-caption display tails to next spoken cue start so subtitles never lag behind voice
    for i in range(len(out) - 1):
        nxt_st = out[i + 1]["start"]
        if out[i]["end"] > nxt_st - 0.02 and nxt_st > out[i]["start"] + 0.15:
            out[i]["end"] = round(nxt_st - 0.02, 3)
            for w in out[i]["words"]:
                if w["end"] > out[i]["end"]:
                    w["end"] = out[i]["end"]
                    w["start"] = min(w["start"], max(out[i]["start"], w["end"] - 0.08))
    return out


def _parse_vtt_srt_subtitles(sub_path: Path) -> List[Dict[str, Any]]:
    raw = sub_path.read_text(encoding="utf-8", errors="ignore")
    blocks = re.split(r"\r?\n\r?\n+", raw)
    out: List[Dict[str, Any]] = []
    time_re = re.compile(r"(\d{1,2}:?\d{2}:\d{2}[.,]\d{3})\s*-->\s*(\d{1,2}:?\d{2}:\d{2}[.,]\d{3})")
    for blk in blocks:
        m = time_re.search(blk)
        if not m:
            continue
        st = round(_parse_vtt_ts(m.group(1)), 3)
        en = round(_parse_vtt_ts(m.group(2)), 3)
        if en <= st:
            continue
        lines = blk[m.end():].splitlines()
        cleaned = []
        for ln in lines:
            ln = re.sub(r"<[^>]+>", "", ln).strip()
            if ln and not ln.isdigit():
                cleaned.append(ln)
        txt = re.sub(r"\s+", " ", " ".join(cleaned)).strip()
        if not txt or (txt.startswith("[") and txt.endswith("]")):
            continue
        if out and txt == out[-1]["text"]:
            out[-1]["end"] = max(out[-1]["end"], en)
            continue
        # Handle rolling YouTube VTT captions where line N repeats line N-1 prefix
        if out and txt.startswith(out[-1]["text"] + " "):
            txt = txt[len(out[-1]["text"]):].strip()
        toks = txt.split()
        step = (en - st) / max(1, len(toks))
        words = [
            {"w": t, "word": t, "start": round(st + i * step, 3), "end": round(st + (i + 1) * step, 3)}
            for i, t in enumerate(toks)
        ]
        out.append({"start": st, "end": en, "text": txt, "words": words})
    return out


def fetch_url_transcript_segments(
    url: str,
    out_dir: Optional[Path] = None,
    vid_tag: Optional[str] = None,
    languages: Tuple[str, ...] = ("en", "en-orig", "en-US", "en-GB", "hi"),
    timeout_sec: int = 30,
) -> Dict[str, Any]:
    """Downloads available manual or auto-generated transcripts via yt-dlp (`--skip-download`)
    and parses timed segments + word timings into `<vid_tag>.transcript.json`.
    """
    dst_dir = Path(out_dir or config.SOURCES)
    dst_dir.mkdir(parents=True, exist_ok=True)
    raw_key = extract_canonical_source_key(url)
    tag = vid_tag or (raw_key.split(":", 1)[-1] if ":" in raw_key else raw_key.replace(":", "_"))
    cache_json = dst_dir / f"{tag}.transcript.json"
    if cache_json.exists():
        try:
            cached = json.loads(cache_json.read_text(encoding="utf-8"))
            if cached.get("segments"):
                return {**cached, "cached": True}
        except Exception:
            pass

    sub_lang_arg = ",".join(languages)
    out_tmpl = str(dst_dir / f"{tag}_sub")
    cmd = [
        sys.executable, "-m", "yt_dlp",
        "--skip-download",
        "--write-subs",
        "--write-auto-subs",
        "--sub-langs", sub_lang_arg,
        "--sub-format", "json3/vtt/srt",
        "--ignore-errors",
        "--no-playlist",
        "-o", out_tmpl,
        url,
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec)
    except Exception as e:
        return {"ok": False, "segments": [], "language": None, "error": str(e)[:180]}

    # Prefer Hindi or English json3 over vtt/srt
    candidates = sorted(dst_dir.glob(f"{tag}_sub*.json3")) + sorted(dst_dir.glob(f"{tag}_sub*.vtt")) + sorted(dst_dir.glob(f"{tag}_sub*.srt"))
    if not candidates:
        return {"ok": False, "segments": [], "language": None, "source": "none"}

    # Prioritize Hindi tracks first if present, else English
    def _rank_sub(p: Path) -> Tuple[int, int]:
        n = p.name.lower()
        fmt_rank = 0 if n.endswith(".json3") else (1 if n.endswith(".vtt") else 2)
        lang_rank = 0 if ".hi" in n else (1 if ".en" in n else 2)
        return (lang_rank, fmt_rank)

    chosen = min(candidates, key=_rank_sub)
    det_lang = "hi" if ".hi" in chosen.name.lower() else ("en" if ".en" in chosen.name.lower() else "auto")
    try:
        segs = _parse_json3_subtitles(chosen) if chosen.suffix == ".json3" else _parse_vtt_srt_subtitles(chosen)
    except Exception as e:
        return {"ok": False, "segments": [], "language": det_lang, "error": str(e)[:180]}

    # Cleanup raw subtitle files after caching parsed JSON
    for c in candidates:
        try:
            c.unlink(missing_ok=True)
        except Exception:
            pass

    res = {
        "ok": bool(segs),
        "language": det_lang,
        "source": f"yt_dlp_{chosen.suffix.lstrip('.')}",
        "segment_count": len(segs),
        "segments": segs,
        "fetched_at": time.time(),
    }
    if segs:
        cache_json.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    return res
