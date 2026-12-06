"""Persistent SQLite Job Queue, Process-Tree Cancellation, Watchdog & Crash Recovery Engine (Phase 11 + Ingestion Fix)."""
import datetime
import json
import logging
import os
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from . import config, database, hardware, health

log = logging.getLogger("clipforge.job_manager")

_ACTIVE_PROCS_LOCK = threading.Lock()
_ACTIVE_PROCS: Dict[str, List[subprocess.Popen]] = {}
_CANCEL_EVENTS_LOCK = threading.Lock()
_CANCEL_EVENTS: Dict[str, threading.Event] = {}
_PART_WATCH_LOCK = threading.Lock()
_PART_WATCH_STATE: Dict[str, Tuple[int, float, float]] = {}  # job_id -> (last_bytes, last_seen_ts, last_slow_log_ts)
_JOB_CACHE_LOCK = threading.Lock()
_WATCHDOG_STARTED = False
_WATCHDOG_LOCK = threading.Lock()

_UNSET = object()

_SENSITIVE_URL_RE = re.compile(r"https?://[^\s\"']*googlevideo\.com/videoplayback\?[^\s\"']+", re.IGNORECASE)
_SENSITIVE_KV_RE = re.compile(
    r"((?:token|auth|key|sig|signature|password|secret|cookie|cookies|sapid|sid|lsig|lsparams|sparams|api_key)=)[^&\s\"']+",
    re.IGNORECASE,
)
_SENSITIVE_HDR_RE = re.compile(r"((?:Cookie|Authorization|X-Api-Key)\s*:\s*)[^\r\n]+", re.IGNORECASE)
_SENSITIVE_CLI_RE = re.compile(r"(--cookies(?:-from-browser)?\s+)(\S+)", re.IGNORECASE)


def sanitize_log_message(msg: str) -> str:
    """Strip credentials, cookies, bearer tokens, and signed CDN URLs from diagnostic logs."""
    s = str(msg or "")
    s = _SENSITIVE_URL_RE.sub("https://[googlevideo-cdn-stream-redacted]", s)
    s = _SENSITIVE_KV_RE.sub(r"\1[REDACTED]", s)
    s = _SENSITIVE_HDR_RE.sub(r"\1[REDACTED]", s)
    s = _SENSITIVE_CLI_RE.sub(r"\1[REDACTED]", s)
    return s


def format_log_line(msg: str) -> str:
    """Attach a local timestamp prefix to a sanitized log message unless already timestamped."""
    clean = sanitize_log_message(msg).strip()
    if not clean:
        return ""
    if re.match(r"^\[\d{2}:\d{2}:\d{2}\]", clean):
        return clean
    stamp = datetime.datetime.now().strftime("%H:%M:%S")
    return f"[{stamp}] {clean}"


def get_cancel_event(job_id: str) -> threading.Event:
    with _CANCEL_EVENTS_LOCK:
        ev = _CANCEL_EVENTS.get(job_id)
        if ev is None:
            ev = threading.Event()
            _CANCEL_EVENTS[job_id] = ev
        return ev


def clear_job_cancel(job_id: str) -> None:
    with _CANCEL_EVENTS_LOCK:
        ev = _CANCEL_EVENTS.get(job_id)
        if ev is not None:
            ev.clear()
        else:
            _CANCEL_EVENTS[job_id] = threading.Event()


def is_job_cancelled(job_id: Optional[str]) -> bool:
    if not job_id:
        return False
    with _CANCEL_EVENTS_LOCK:
        ev = _CANCEL_EVENTS.get(job_id)
        if ev is not None and ev.is_set():
            return True
    j = get_job(job_id)
    return bool(j and j.get("status") == "cancelled")


def register_job_subprocess(job_id: str, proc: subprocess.Popen) -> None:
    if not job_id or proc is None:
        return
    with _ACTIVE_PROCS_LOCK:
        _ACTIVE_PROCS.setdefault(job_id, []).append(proc)


def unregister_job_subprocess(job_id: str, proc: subprocess.Popen) -> None:
    if not job_id or proc is None:
        return
    with _ACTIVE_PROCS_LOCK:
        lst = _ACTIVE_PROCS.get(job_id)
        if lst and proc in lst:
            lst.remove(proc)


def inspect_job_subprocesses(job_id: str) -> List[Dict[str, Any]]:
    """Inspect active tracked child processes (PID, liveness, returncode)."""
    with _ACTIVE_PROCS_LOCK:
        procs = list(_ACTIVE_PROCS.get(job_id, []))
    out: List[Dict[str, Any]] = []
    for p in procs:
        rc = p.poll()
        out.append({"pid": p.pid, "alive": rc is None, "returncode": rc})
    return out


def _kill_process_tree(proc: subprocess.Popen) -> bool:
    """Terminate a subprocess and its entire child tree (critical on Windows .venv shims + ffmpeg/node)."""
    try:
        if proc.poll() is not None:
            return False
    except Exception:
        return False

    killed = False
    pid = proc.pid
    if os.name == "nt" and pid:
        try:
            r = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if r.returncode == 0:
                killed = True
        except Exception:
            pass

    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
            killed = True
        except Exception:
            pass
    if proc.poll() is None:
        try:
            proc.kill()
            proc.wait(timeout=2.0)
            killed = True
        except Exception:
            pass
    return killed


def terminate_job_subprocesses(job_id: str, release_gpu: bool = True) -> int:
    killed = 0
    with _ACTIVE_PROCS_LOCK:
        procs = _ACTIVE_PROCS.pop(job_id, [])
    for p in procs:
        if _kill_process_tree(p):
            killed += 1
    if release_gpu:
        try:
            hardware.release_gpu_memory()
        except Exception:
            pass
    return killed


def _extract_yt_tag(target: str) -> Optional[str]:
    parsed = urlparse((target or "").strip())
    host = (parsed.netloc or "").lower().removeprefix("www.")
    if host in ("youtube.com", "m.youtube.com", "youtube-nocookie.com"):
        qs = parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            return qs["v"][0]
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] in ("shorts", "live", "embed"):
            return parts[1]
    elif host == "youtu.be":
        vid = parsed.path.strip("/").split("/")[0]
        if vid:
            return vid
    return None


def probe_active_part_bytes(vid_tag: str, sources_dir: Optional[Path] = None) -> Tuple[int, Optional[Path]]:
    """Measure true written stream bytes for `.part` downloads on Windows using shared read-only seek.
    NTFS directory metadata can remain 0 bytes while yt-dlp holds an open file handle.
    """
    src_dir = sources_dir or config.SOURCES
    if not vid_tag or not src_dir.exists():
        return (0, None)
    best_bytes = 0
    best_path: Optional[Path] = None
    total_bytes = 0
    for fp in src_dir.glob(f"*{vid_tag}*.part"):
        try:
            sz = 0
            try:
                with open(fp, "rb") as f:
                    f.seek(0, os.SEEK_END)
                    sz = int(f.tell())
            except Exception:
                sz = int(fp.stat().st_size)
            total_bytes += sz
            if sz >= best_bytes:
                best_bytes = sz
                best_path = fp
        except Exception:
            pass
    return (total_bytes, best_path)


def create_job(
    kind: str,
    target: str,
    title: Optional[str] = None,
    opts: Optional[Dict[str, Any]] = None,
    max_retries: int = 2,
) -> Dict[str, Any]:
    """Persist a new job cleanly into SQLite (`pipeline_jobs`) with duplicate active-target guard."""
    database.init_db()
    with _JOB_CACHE_LOCK:
        with database.get_db() as conn:
            existing = conn.execute(
                "SELECT * FROM pipeline_jobs WHERE kind=? AND target=? AND status IN ('queued','running') LIMIT 1",
                (kind, target),
            ).fetchone()
            if existing:
                return _row_to_dict(existing)

            jid = uuid.uuid4().hex[:8]
            now = time.time()
            opts_dict = dict(opts or {})
            proc_mode = str(opts_dict.get("processing_mode") or "balanced").lower()
            if proc_mode not in ("fast", "balanced", "quality"):
                proc_mode = "balanced"
            resolved_title = title or opts_dict.get("title") or (Path(target).stem if kind == "file" else target)
            init_logs = [format_log_line(f"Queued {kind} job (requested mode={proc_mode.upper()}).")]
            conn.execute(
                """INSERT INTO pipeline_jobs
                (job_id, kind, target, title, status, stage, progress, opts_json, log_json, clips_json,
                 error_json, error_message, attempt_count, max_retries, processing_mode,
                 downloaded_bytes, total_bytes, download_speed_bps, eta_seconds, elapsed_s,
                 last_progress_at, heartbeat_at, retry_count, stall_count, analysis_source, source_duration,
                 created_at, updated_at)
                VALUES (?, ?, ?, ?, 'queued', 'queued', 0, ?, ?, '[]', NULL, NULL, 0, ?, ?, 0, 0, 0.0, NULL, 0.0, ?, ?, 0, 0, NULL, 0.0, ?, ?)""",
                (
                    jid, kind, target, resolved_title, json.dumps(opts_dict), json.dumps(init_logs),
                    int(max_retries), proc_mode, now, now, now, now,
                ),
            )
            clear_job_cancel(jid)
            row = conn.execute("SELECT * FROM pipeline_jobs WHERE job_id=?", (jid,)).fetchone()
            return _row_to_dict(row)


def update_job_state(
    job_id: str,
    status: Optional[str] = None,
    stage: Optional[str] = None,
    progress: Optional[int] = None,
    title: Optional[str] = None,
    log_msg: Optional[str] = None,
    clips: Optional[List[str]] = None,
    error_obj: Optional[Dict[str, Any]] = None,
    error_message: Optional[str] = None,
    increment_attempt: bool = False,
    opts: Optional[Dict[str, Any]] = None,
    processing_mode: Optional[str] = None,
    downloaded_bytes: Optional[int] = None,
    total_bytes: Optional[int] = None,
    download_speed_bps: Optional[float] = None,
    eta_seconds: Any = _UNSET,
    elapsed_s: Optional[float] = None,
    last_progress_at: Optional[float] = None,
    heartbeat_at: Optional[float] = None,
    retry_count: Optional[int] = None,
    stall_count: Optional[int] = None,
    analysis_source: Optional[str] = None,
    source_duration: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    database.init_db()
    with _JOB_CACHE_LOCK:
        with database.get_db() as conn:
            row = conn.execute("SELECT * FROM pipeline_jobs WHERE job_id=?", (job_id,)).fetchone()
            if not row:
                return None
            cur_logs = json.loads(row["log_json"] or "[]")
            if log_msg:
                formatted = format_log_line(log_msg)
                if formatted:
                    cur_logs.append(formatted)
                    cur_logs = cur_logs[-120:]

            new_status = status or row["status"]
            new_stage = stage or row["stage"]
            new_prog = max(0, min(100, int(progress))) if progress is not None else int(row["progress"])
            new_title = title or row["title"]
            new_clips = json.dumps(clips) if clips is not None else row["clips_json"]
            new_err_json = json.dumps(error_obj) if error_obj is not None else row["error_json"]
            new_err_msg = error_message if error_message is not None else row["error_message"]
            new_opts = json.dumps(opts) if opts is not None else row["opts_json"]
            attempts = int(row["attempt_count"]) + (1 if increment_attempt else 0)
            now = time.time()

            new_mode = processing_mode or row["processing_mode"] or "balanced"
            new_dl_bytes = int(downloaded_bytes) if downloaded_bytes is not None else int(row["downloaded_bytes"] or 0)
            new_tot_bytes = int(total_bytes) if total_bytes is not None else int(row["total_bytes"] or 0)
            new_speed = float(download_speed_bps) if download_speed_bps is not None else float(row["download_speed_bps"] or 0.0)
            new_eta = row["eta_seconds"] if eta_seconds is _UNSET else (float(eta_seconds) if eta_seconds is not None else None)
            new_elapsed = float(elapsed_s) if elapsed_s is not None else float(row["elapsed_s"] or max(0.0, now - float(row["created_at"])))
            new_hb = float(heartbeat_at) if heartbeat_at is not None else now
            progressed = (
                last_progress_at is not None
                or (progress is not None and int(progress) != int(row["progress"]))
                or (downloaded_bytes is not None and int(downloaded_bytes) > int(row["downloaded_bytes"] or 0))
                or (stage is not None and stage != row["stage"])
                or (status is not None and status != row["status"])
            )
            new_last_prog = float(last_progress_at) if last_progress_at is not None else (now if progressed else (row["last_progress_at"] or row["updated_at"]))
            new_retries = int(retry_count) if retry_count is not None else int(row["retry_count"] or 0)
            new_stalls = int(stall_count) if stall_count is not None else int(row["stall_count"] or 0)
            new_analysis_src = analysis_source if analysis_source is not None else row["analysis_source"]
            new_src_dur = float(source_duration) if source_duration is not None else float(row["source_duration"] or 0.0)

            conn.execute(
                """UPDATE pipeline_jobs SET
                status=?, stage=?, progress=?, title=?, opts_json=?, log_json=?, clips_json=?,
                error_json=?, error_message=?, attempt_count=?, processing_mode=?,
                downloaded_bytes=?, total_bytes=?, download_speed_bps=?, eta_seconds=?, elapsed_s=?,
                last_progress_at=?, heartbeat_at=?, retry_count=?, stall_count=?,
                analysis_source=?, source_duration=?, updated_at=?
                WHERE job_id=?""",
                (
                    new_status, new_stage, new_prog, new_title, new_opts, json.dumps(cur_logs),
                    new_clips, new_err_json, new_err_msg, attempts, new_mode,
                    new_dl_bytes, new_tot_bytes, new_speed, new_eta, new_elapsed,
                    new_last_prog, new_hb, new_retries, new_stalls,
                    new_analysis_src, new_src_dur, now, job_id,
                ),
            )
            updated = conn.execute("SELECT * FROM pipeline_jobs WHERE job_id=?", (job_id,)).fetchone()
            return _row_to_dict(updated)


def touch_heartbeat(
    job_id: str,
    stage: Optional[str] = None,
    downloaded_bytes: Optional[int] = None,
    total_bytes: Optional[int] = None,
    download_speed_bps: Optional[float] = None,
    eta_seconds: Any = _UNSET,
    elapsed_s: Optional[float] = None,
    last_progress_at: Optional[float] = None,
    analysis_source: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    return update_job_state(
        job_id,
        stage=stage,
        downloaded_bytes=downloaded_bytes,
        total_bytes=total_bytes,
        download_speed_bps=download_speed_bps,
        eta_seconds=eta_seconds,
        elapsed_s=elapsed_s,
        last_progress_at=last_progress_at,
        heartbeat_at=time.time(),
        analysis_source=analysis_source,
    )


def get_job(job_id: str) -> Optional[Dict[str, Any]]:
    database.init_db()
    with database.get_db() as conn:
        row = conn.execute("SELECT * FROM pipeline_jobs WHERE job_id=?", (job_id,)).fetchone()
    return _row_to_dict(row) if row else None


def list_jobs(limit: int = 100) -> List[Dict[str, Any]]:
    database.init_db()
    with database.get_db() as conn:
        rows = conn.execute("SELECT * FROM pipeline_jobs ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
    return [_row_to_dict(r) for r in rows]


def cancel_job(job_id: str, preserve_partials: bool = True) -> bool:
    """Persist cancellation, signal cancel event, and kill the entire subprocess tree."""
    get_cancel_event(job_id).set()
    killed = terminate_job_subprocesses(job_id, release_gpu=True)
    j = get_job(job_id)
    if not j or j["status"] not in ("queued", "running", "recovering", "retry_scheduled"):
        return False
    note = f"Job cancelled cleanly by user (terminated {killed} subprocess tree(s); {'resumable partial files preserved' if preserve_partials else 'cleanup requested'})."
    update_job_state(
        job_id,
        status="cancelled",
        stage="cancelled",
        download_speed_bps=0.0,
        eta_seconds=None,
        log_msg=note,
    )
    return True


def resume_job(
    job_id: str,
    requeue_fn: Optional[Callable[[str], None]] = None,
    clear_error: bool = True,
) -> Optional[Dict[str, Any]]:
    """Requeue an interrupted, failed, stalled, or cancelled job in place, preserving partial files."""
    j = get_job(job_id)
    if not j:
        return None
    if j["status"] in ("queued", "running"):
        return j
    clear_job_cancel(job_id)
    with _PART_WATCH_LOCK:
        _PART_WATCH_STATE.pop(job_id, None)

    now = time.time()
    updated = update_job_state(
        job_id,
        status="queued",
        stage="resuming",
        error_obj=None if clear_error else j.get("error_detail"),
        error_message="" if clear_error else j.get("error"),
        last_progress_at=now,
        heartbeat_at=now,
        retry_count=int(j.get("retry_count", 0)) + 1,
        log_msg=f"Resuming job cleanly (attempt #{int(j.get('attempt_count', 0)) + 1}; existing partial files preserved for continuation).",
    )
    if requeue_fn:
        requeue_fn(job_id)
    return updated


def scan_stalled_jobs(
    requeue_fn: Optional[Callable[[str], None]] = None,
    download_stall_timeout_sec: float = 45.0,
    processing_stall_timeout_sec: float = 180.0,
    sources_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Inspect all running jobs for true transfer/worker stalls vs healthy slow transfers."""
    database.init_db()
    now = time.time()
    running = [j for j in list_jobs(100) if j.get("status") == "running"]
    active_slow: List[str] = []
    retried: List[str] = []
    failed: List[str] = []

    for j in running:
        jid = j["id"]
        if is_job_cancelled(jid):
            continue

        stage = str(j.get("stage") or "")
        in_download = stage in ("downloading", "starting", "metadata")
        limit_sec = float(download_stall_timeout_sec if in_download else processing_stall_timeout_sec)

        # Live open-handle byte check on Windows `.part` files avoids false stall reports
        part_bytes = 0
        if in_download and j.get("kind") == "url":
            vid_tag = _extract_yt_tag(j.get("target", ""))
            if vid_tag:
                part_bytes, _ = probe_active_part_bytes(vid_tag, sources_dir=sources_dir)

        with _PART_WATCH_LOCK:
            prev_bytes, prev_ts, last_slow_log_ts = _PART_WATCH_STATE.get(
                jid, (int(j.get("downloaded_bytes") or 0), float(j.get("last_progress_at") or j.get("updated") or now), 0.0)
            )
            if part_bytes > prev_bytes and part_bytes > 0:
                dt_bytes = max(0.5, now - prev_ts)
                est_speed = (part_bytes - prev_bytes) / dt_bytes
                tot_b = int(j.get("total_bytes") or 0)
                est_eta = ((tot_b - part_bytes) / est_speed) if (tot_b > part_bytes and est_speed > 1.0) else None
                pct = j.get("progress") or 0
                if tot_b > 0:
                    pct = max(int(pct), min(84, 15 + int((part_bytes / tot_b) * 69)))
                slow_note = None
                if now - last_slow_log_ts >= 20.0:
                    last_slow_log_ts = now
                    mb = part_bytes / (1024 * 1024)
                    kbps = est_speed / 1024.0
                    slow_note = f"Transfer active (filesystem verified): {mb:.1f} MB downloaded at {kbps:.0f} KB/s."
                _PART_WATCH_STATE[jid] = (part_bytes, now, last_slow_log_ts)
                pipe_stale = (now - float(j.get("last_progress_at") or now)) >= 3.0
                update_job_state(
                    jid,
                    downloaded_bytes=part_bytes,
                    download_speed_bps=round(est_speed, 1) if (pipe_stale or float(j.get("download_speed_bps") or 0.0) <= 0) else None,
                    eta_seconds=round(est_eta, 1) if est_eta is not None else _UNSET,
                    progress=pct if tot_b > 0 else None,
                    last_progress_at=now,
                    heartbeat_at=now,
                    log_msg=slow_note,
                )
                active_slow.append(jid)
                continue
            elif jid not in _PART_WATCH_STATE:
                _PART_WATCH_STATE[jid] = (prev_bytes, float(j.get("last_progress_at") or now), last_slow_log_ts)

        raw_prog = j.get("last_progress_at")
        raw_hb = j.get("heartbeat_at")
        if raw_prog is not None or raw_hb is not None:
            last_activity = max(float(raw_prog or 0.0), float(raw_hb or 0.0))
        else:
            last_activity = float(j.get("updated") or now)
        idle_s = max(0.0, now - last_activity)
        if idle_s < limit_sec:
            continue

        # Genuine stall detected -> inspect subprocesses and handle recovery
        procs_info = inspect_job_subprocesses(jid)
        killed = terminate_job_subprocesses(jid, release_gpu=True)
        get_cancel_event(jid).set()  # interrupt any blocked Python worker loop immediately

        cur_retry = int(j.get("retry_count") or 0)
        cur_stalls = int(j.get("stall_count") or 0) + 1
        max_retries = int(j.get("max_retries") or 2)
        diag = (
            f"Watchdog detected stall at stage='{stage}' after {idle_s:.1f}s without progress or heartbeat "
            f"(subprocesses={procs_info}, terminated={killed}). Partial files preserved."
        )

        if cur_retry < max_retries:
            backoff_s = min(15, 3 * (cur_retry + 1))
            next_retry = cur_retry + 1
            update_job_state(
                jid,
                status="queued",
                stage="retry_scheduled",
                download_speed_bps=0.0,
                eta_seconds=None,
                stall_count=cur_stalls,
                retry_count=next_retry,
                heartbeat_at=now,
                last_progress_at=now,
                log_msg=f"{diag} Retrying ({next_retry}/{max_retries}) in {backoff_s}s.",
            )
            with _PART_WATCH_LOCK:
                _PART_WATCH_STATE.pop(jid, None)

            def _delayed_requeue(target_jid: str, delay_s: float) -> None:
                time.sleep(delay_s)
                cur = get_job(target_jid)
                if cur and cur["status"] == "queued":
                    clear_job_cancel(target_jid)
                    if requeue_fn:
                        requeue_fn(target_jid)

            threading.Thread(target=_delayed_requeue, args=(jid, float(backoff_s)), daemon=True).start()
            retried.append(jid)
        else:
            err_obj = health.format_structured_error(
                stage or "watchdog",
                TimeoutError(f"Job stalled in '{stage}' after {idle_s:.0f}s with retry budget exhausted ({max_retries})."),
                recoverable=True,
                hint="Partial download was preserved. Click Resume/Retry or check network speed.",
            )
            update_job_state(
                jid,
                status="error",
                stage="stalled_failed",
                download_speed_bps=0.0,
                eta_seconds=None,
                stall_count=cur_stalls,
                error_obj=err_obj,
                error_message=err_obj["message"],
                log_msg=f"{diag} Retry limit reached; marked stalled_failed.",
            )
            failed.append(jid)

    return {"active_slow": active_slow, "retried": retried, "failed": failed}


def start_watchdog(
    requeue_fn: Optional[Callable[[str], None]] = None,
    poll_interval_sec: float = 5.0,
    download_stall_timeout_sec: float = 45.0,
    processing_stall_timeout_sec: float = 180.0,
) -> bool:
    """Start the singleton background Watchdog daemon."""
    global _WATCHDOG_STARTED
    with _WATCHDOG_LOCK:
        if _WATCHDOG_STARTED:
            return False
        _WATCHDOG_STARTED = True

    def _loop() -> None:
        while True:
            try:
                scan_stalled_jobs(
                    requeue_fn=requeue_fn,
                    download_stall_timeout_sec=download_stall_timeout_sec,
                    processing_stall_timeout_sec=processing_stall_timeout_sec,
                )
            except Exception as exc:
                log.debug(f"Watchdog scan error: {exc}")
            time.sleep(poll_interval_sec)

    threading.Thread(target=_loop, name="clipforge-watchdog", daemon=True).start()
    return True


def recover_interrupted_jobs(requeue_fn: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Detect crashed/interrupted `running` or `queued` jobs at startup and recover or mark retry exhausted cleanly."""
    database.init_db()
    recovered: List[str] = []
    failed_exhausted: List[str] = []
    with _JOB_CACHE_LOCK:
        with database.get_db() as conn:
            interrupted = conn.execute(
                "SELECT * FROM pipeline_jobs WHERE status IN ('running', 'queued') ORDER BY created_at ASC"
            ).fetchall()
            for r in interrupted:
                jid = r["job_id"]
                status = r["status"]
                attempts = int(r["attempt_count"])
                max_retries = int(r["max_retries"])
                cur_logs = json.loads(r["log_json"] or "[]")
                now = time.time()
                if status == "running" and attempts > max_retries:
                    err_obj = health.format_structured_error(
                        r["stage"] or "recovery",
                        RuntimeError("Process interrupted unexpectedly across restart after max retry budget."),
                        recoverable=True,
                        hint="Partial files preserved where supported. Use Retry/Resume to continue.",
                    )
                    cur_logs.append(format_log_line("Crash recovery: max retries exceeded; marked as error."))
                    conn.execute(
                        "UPDATE pipeline_jobs SET status='error', stage='crash_recovery_failed', download_speed_bps=0.0, eta_seconds=NULL, error_json=?, error_message=?, log_json=?, updated_at=? WHERE job_id=?",
                        (json.dumps(err_obj), err_obj["message"], json.dumps(cur_logs[-120:]), now, jid),
                    )
                    failed_exhausted.append(jid)
                else:
                    msg = format_log_line(f"Recovered interrupted {status} job on startup (stage was '{r['stage']}'; partial data preserved).")
                    cur_logs.append(msg)
                    conn.execute(
                        "UPDATE pipeline_jobs SET status='queued', stage='recovered_queued', download_speed_bps=0.0, eta_seconds=NULL, log_json=?, heartbeat_at=?, last_progress_at=?, updated_at=? WHERE job_id=?",
                        (json.dumps(cur_logs[-120:]), now, now, now, jid),
                    )
                    recovered.append(jid)

    if requeue_fn:
        for jid in recovered:
            clear_job_cancel(jid)
            requeue_fn(jid)

    return {
        "recovered_job_ids": recovered,
        "failed_exhausted_ids": failed_exhausted,
        "recovered_count": len(recovered),
    }


def _row_to_dict(row) -> Dict[str, Any]:
    d = dict(row)
    now = time.time()
    last_prog = d.get("last_progress_at") or d.get("updated_at")
    last_hb = d.get("heartbeat_at") or d.get("updated_at")
    dl_bytes = int(d.get("downloaded_bytes") or 0)
    tot_bytes = int(d.get("total_bytes") or 0)
    spd_bps = float(d.get("download_speed_bps") or 0.0)
    eta_s = d.get("eta_seconds")
    elapsed_s = float(d.get("elapsed_s") or 0.0)
    if d.get("status") in ("running", "queued"):
        elapsed_s = max(elapsed_s, max(0.0, now - float(d["created_at"])))

    return {
        "id": d["job_id"],
        "job_id": d["job_id"],
        "kind": d["kind"],
        "target": d["target"],
        "title": d["title"],
        "status": d["status"],
        "stage": d["stage"],
        "progress": d["progress"],
        "processing_mode": d.get("processing_mode") or "balanced",
        "downloaded_bytes": dl_bytes,
        "total_bytes": tot_bytes,
        "downloaded_mb": round(dl_bytes / (1024 * 1024), 2),
        "total_mb": round(tot_bytes / (1024 * 1024), 2) if tot_bytes > 0 else None,
        "download_speed_bps": round(spd_bps, 1),
        "download_speed_mbps": round(spd_bps / (1024 * 1024), 2),
        "eta_seconds": round(float(eta_s), 1) if eta_s is not None else None,
        "elapsed_s": round(elapsed_s, 1),
        "last_progress_at": last_prog,
        "last_update_age_s": round(max(0.0, now - float(last_prog)), 1) if last_prog else None,
        "heartbeat_at": last_hb,
        "retry_count": int(d.get("retry_count") or 0),
        "stall_count": int(d.get("stall_count") or 0),
        "analysis_source": d.get("analysis_source"),
        "source_duration": float(d.get("source_duration") or 0.0),
        "opts": json.loads(d.get("opts_json") or "{}"),
        "log": json.loads(d.get("log_json") or "[]"),
        "clips": json.loads(d.get("clips_json") or "[]"),
        "error": d.get("error_message"),
        "error_detail": json.loads(d["error_json"]) if d.get("error_json") else None,
        "attempt_count": d.get("attempt_count", 0),
        "max_retries": d.get("max_retries", 2),
        "created": d["created_at"],
        "updated": d["updated_at"],
    }
