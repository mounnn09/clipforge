"""Job queue: URL / file -> adaptive download + Watchdog -> proxy/chunked AI Vision & Audio -> Ranking -> AI Director -> NVENC Render."""
import concurrent.futures
import datetime
import json
import queue
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from . import (
    agent,
    ai_local,
    analyze,
    audio as audio_mod,
    commentary,
    config,
    content_modes,
    director,
    feedback,
    gaming,
    hardware,
    health,
    ingestion,
    job_manager,
    layout as layout_mod,
    presets,
    quality_control,
    ranking,
    reframing,
    render,
    render_advanced,
    seo,
    store,
    subtitles,
    understanding,
    vision,
    youtube,
)

JOBS = {}  # id -> job dict
Q = queue.Queue()
_lock = threading.Lock()
_AUDIO_FUTURES = {}  # jid -> (ThreadPoolExecutor, Future) kept outside JOBS JSON dict


def _diagnose_ytdlp_error(stderr: str, url: str) -> str:
    msg, _ = ingestion.classify_ytdlp_failure(stderr)
    return msg


def _sync_job_dict(target_j: dict, persisted: dict) -> dict:
    if persisted:
        target_j.update(persisted)
    return target_j


def new_job(kind, target, **opts):
    with _lock:
        active_cnt = sum(1 for j in job_manager.list_jobs(50) if j.get("status") in ("queued", "running"))
        lim_check = health.check_processing_limits(active_jobs_count=active_cnt)
        if not lim_check["allowed"]:
            raise RuntimeError("; ".join(lim_check["violations"]))

        persisted = job_manager.create_job(kind=kind, target=target, title=opts.get("title"), opts=opts)
        j = JOBS.get(persisted["id"]) or {}
        _sync_job_dict(j, persisted)
        JOBS[j["id"]] = j
    if persisted["status"] == "queued":
        Q.put(j["id"])
    return j


def cancel_job(jid):
    with _lock:
        cancelled = job_manager.cancel_job(jid)
        j = JOBS.get(jid)
        if j:
            persisted = job_manager.get_job(jid)
            if persisted:
                _sync_job_dict(j, persisted)
        return cancelled


def resume_job(jid):
    with _lock:
        persisted = job_manager.resume_job(jid, requeue_fn=lambda target_id: Q.put(target_id))
        if not persisted:
            return None
        j = JOBS.get(jid) or {}
        _sync_job_dict(j, persisted)
        JOBS[jid] = j
        return j


def retry_job(jid):
    with _lock:
        old_j = job_manager.get_job(jid) or JOBS.get(jid)
        if not old_j:
            return None
        if old_j.get("status") in ("error", "cancelled", "stalled_failed"):
            persisted = job_manager.resume_job(jid, requeue_fn=lambda target_id: Q.put(target_id))
            if persisted:
                j = JOBS.get(jid) or {}
                _sync_job_dict(j, persisted)
                JOBS[jid] = j
                return j
        return new_job(old_j["kind"], old_j["target"], **old_j.get("opts", {}))


def _log(j, msg=None, stage=None, progress=None, **telemetry):
    """Persist structured progress, sanitized timestamped log line, and watchdog heartbeat."""
    try:
        updated = job_manager.update_job_state(
            j["id"],
            status=telemetry.pop("status", None),
            stage=stage,
            progress=progress,
            title=telemetry.pop("title", None),
            log_msg=msg,
            clips=j.get("clips"),
            processing_mode=telemetry.pop("processing_mode", None),
            downloaded_bytes=telemetry.pop("downloaded_bytes", None),
            total_bytes=telemetry.pop("total_bytes", None),
            download_speed_bps=telemetry.pop("download_speed_bps", None),
            eta_seconds=telemetry.pop("eta_seconds", job_manager._UNSET),
            elapsed_s=telemetry.pop("elapsed_s", None),
            last_progress_at=telemetry.pop("last_progress_at", None),
            heartbeat_at=time.time(),
            retry_count=telemetry.pop("retry_count", None),
            stall_count=telemetry.pop("stall_count", None),
            analysis_source=telemetry.pop("analysis_source", None),
            source_duration=telemetry.pop("source_duration", None),
        )
        if updated:
            _sync_job_dict(j, updated)
    except Exception:
        if msg:
            j.setdefault("log", []).append(job_manager.format_log_line(msg))
            j["log"] = j["log"][-120:]
        if stage:
            j["stage"] = stage
        if progress is not None:
            j["progress"] = progress


def _fmt_bytes(b: int) -> str:
    if b >= 1024 * 1024 * 1024:
        return f"{b / (1024 ** 3):.2f} GB"
    return f"{b / (1024 ** 2):.1f} MB"


def download(url, j):
    cfg = config.load()
    requested_mode = (j.get("opts") or {}).get("processing_mode")
    _log(j, f"URL validated; fetching metadata first (requested_mode={requested_mode or 'auto'})...", stage="metadata", progress=5)

    last_dl_log_ts = 0.0
    audio_future_holder = {"future": None}

    def _on_prog(stage_name, pct, data):
        nonlocal last_dl_log_ts
        now = time.time()
        if stage_name == "metadata_ready":
            dur = float(data.get("duration") or 0.0)
            eff_mode = data.get("processing_mode") or "balanced"
            auto_fast = data.get("auto_selected_fast", False)
            est_total = int(data.get("estimated_total_bytes") or 0)
            j["title"] = data.get("title") or j["title"]
            j["meta_preview"] = {
                "title": j["title"],
                "duration": dur,
                "uploader": data.get("uploader"),
                "thumbnail": data.get("thumbnail"),
                "time_to_first_preview_s": data.get("time_to_first_preview_s"),
                "cache_hit": data.get("cache_hit", False),
                "processing_mode": eff_mode,
                "auto_selected_fast": auto_fast,
            }
            if data.get("cache_hit"):
                msg = f"Cache hit in {data.get('time_to_first_preview_s', 0):.2f}s! Reusing verified local media '{j['title']}'."
            else:
                mode_note = f" (auto-selected FAST mode for {dur/60:.0f}m video)" if auto_fast else f" (mode={eff_mode.upper()})"
                sz_note = f", est. {_fmt_bytes(est_total)}" if est_total > 0 else ""
                msg = f"Metadata ready in {data.get('time_to_first_preview_s', 0):.2f}s: '{j['title']}' ({dur/60:.1f} min{sz_note}){mode_note}."
            _log(
                j, msg,
                stage="downloading",
                progress=pct,
                title=j["title"],
                processing_mode=eff_mode,
                source_duration=dur,
                total_bytes=est_total if est_total > 0 else None,
                analysis_source="proxy_480p" if data.get("is_proxy_stream") else "native_source",
            )
        elif stage_name == "downloading":
            dl_b = int(data.get("downloaded_bytes") or 0)
            tot_b = int(data.get("total_bytes") or 0)
            spd = float(data.get("speed_bps") or 0.0)
            eta = data.get("eta_seconds")
            elapsed = float(data.get("elapsed_s") or 0.0)
            prog_msg = None
            if now - last_dl_log_ts >= 10.0 and dl_b > 0:
                last_dl_log_ts = now
                tot_str = f" / {_fmt_bytes(tot_b)}" if tot_b > 0 else ""
                eta_str = f", ETA {int(eta)}s" if eta is not None else ""
                prog_msg = f"Downloading: {_fmt_bytes(dl_b)}{tot_str} ({data.get('percent', 0):.1f}%) @ {spd / (1024 * 1024):.2f} MB/s{eta_str}"
            _log(
                j, prog_msg,
                stage="downloading",
                progress=pct,
                downloaded_bytes=dl_b,
                total_bytes=tot_b if tot_b > 0 else None,
                download_speed_bps=spd,
                eta_seconds=eta,
                elapsed_s=elapsed,
                last_progress_at=data.get("last_progress_at"),
            )
        elif stage_name == "downloading_info":
            _log(j, data.get("line"), stage="downloading", progress=pct, last_progress_at=data.get("last_progress_at"))
        elif stage_name == "merging":
            _log(j, data.get("message") or "Merging downloaded audio & video streams via FFmpeg...", stage="merging", progress=pct, download_speed_bps=0.0, eta_seconds=None)
        elif stage_name == "retrying":
            _log(
                j,
                f"Download retry #{data.get('retry_count')} scheduled in {data.get('backoff_s')}s ({data.get('reason')}); partial files preserved.",
                stage="downloading",
                progress=pct,
                retry_count=int(data.get("retry_count") or 0),
                download_speed_bps=0.0,
                eta_seconds=None,
            )

    def _on_audio(audio_p, meta_d):
        j.setdefault("opts", {})["fast_audio_path"] = str(audio_p)
        _log(
            j,
            f"Audio track ready ({audio_p.name}, {audio_p.stat().st_size / (1024*1024):.1f} MB); starting chunked Whisper ASR concurrently while video transfers.",
            stage="downloading",
        )
        # Begin incremental chunked ASR immediately in parallel before full video finishes!
        if audio_future_holder["future"] is None and audio_p.exists() and audio_p.stat().st_size > 10_000:
            lang = (j.get("opts") or {}).get("language")
            asr_model = cfg["asr"]["model"]

            def _bg_asr_cb(msg, pct):
                cur_j = job_manager.get_job(j["id"])
                if cur_j and cur_j.get("stage") == "audio":
                    _log(j, msg, stage="audio", progress=min(69, 63 + int(pct * 0.06)), last_progress_at=time.time())
                else:
                    job_manager.touch_heartbeat(j["id"], last_progress_at=time.time())

            def _bg_asr():
                return audio_mod.transcribe_full(
                    audio_p,
                    model_name=asr_model,
                    language=lang,
                    chunk_sec=300.0,
                    progress_callback=_bg_asr_cb,
                    cancel_check=lambda: job_manager.is_job_cancelled(j["id"]),
                )

            pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            audio_future_holder["pool"] = pool
            audio_future_holder["future"] = pool.submit(_bg_asr)

    try:
        res = ingestion.ingest_url(
            url,
            progress_cb=_on_prog,
            on_audio_ready=_on_audio,
            rights_confirmed=bool(j.get("opts", {}).get("rights_confirmed", True)),
            processing_mode=requested_mode,
            job_id=j["id"],
            cancel_check=lambda: job_manager.is_job_cancelled(j["id"]),
        )
        filepath = Path(res["file_path"])
        info = res.get("metadata") or {"title": filepath.stem}
        j["title"] = info.get("title") or filepath.stem
        try:
            vid_tag = ingestion.extract_canonical_source_key(url).replace(":", "_")
            tr_res = ingestion.fetch_url_transcript_segments(url, out_dir=config.SOURCES, vid_tag=vid_tag)
            if tr_res.get("ok"):
                _log(j, f"Transcript synced ({tr_res.get('language')}, {tr_res.get('segment_count', 0)} cues via {tr_res.get('source')}).")
        except Exception:
            pass
        if audio_future_holder.get("future") is not None:
            _AUDIO_FUTURES[j["id"]] = (audio_future_holder.get("pool"), audio_future_holder.get("future"))
        is_proxy_src = bool(res.get("is_proxy_stream", False))
        eff_proc_mode = res.get("processing_mode", "balanced")
        j["_is_proxy_source"] = is_proxy_src
        j["_processing_mode"] = eff_proc_mode
        mode_tag = "proxy_480p (Fast Mode)" if is_proxy_src else "native_source"
        _log(
            j,
            f"Ingestion {res['status']} ({mode_tag}) in {res['total_ingestion_s']}s: {filepath.name} ({_fmt_bytes(filepath.stat().st_size)})",
            stage="analyzing",
            progress=45,
            processing_mode=eff_proc_mode,
            analysis_source="proxy_480p" if is_proxy_src else "native_source",
            download_speed_bps=0.0,
            eta_seconds=None,
        )
        if is_proxy_src:
            _log(j, "Note: Fast Mode uses 480p proxy for analysis (MP4 chunk scan waits for moov atom); final clips fetch native HD sections on demand.")
        return filepath, info
    except ingestion.IngestionError as ie:
        j["error"] = str(ie)
        j["fallback_to_upload"] = ie.fallback_to_upload
        pool = audio_future_holder.get("pool")
        if pool:
            pool.shutdown(wait=False)
        raise ie


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")[:40] or "clip"


def _shift_window_scenes_and_segments(scenes, segments, offset_sec: float, abs_start: float, abs_end: float):
    """Shift timeline timestamps into a downloaded HD clip section's relative coordinates."""
    rel_scenes = []
    for sc in scenes:
        st, en = float(sc["start"]), float(sc["end"])
        if en < abs_start - 5.0 or st > abs_end + 5.0:
            continue
        sc_c = dict(sc)
        sc_c["start"] = round(max(0.0, st - offset_sec), 3)
        sc_c["end"] = round(max(0.0, en - offset_sec), 3)
        sc_c["keyframe_sec"] = round(max(0.0, float(sc.get("keyframe_sec", (st + en) / 2.0)) - offset_sec), 3)
        rel_scenes.append(sc_c)
    rel_segs = []
    for seg in (segments or []):
        seg_c = dict(seg)
        seg_c["start"] = round(max(0.0, float(seg["start"]) - offset_sec), 3)
        seg_c["end"] = round(max(0.0, float(seg["end"]) - offset_sec), 3)
        if seg.get("words"):
            seg_c["words"] = [
                {
                    **w,
                    "start": round(max(0.0, float(w["start"]) - offset_sec), 3),
                    "end": round(max(0.0, float(w["end"]) - offset_sec), 3),
                }
                for w in seg["words"]
            ]
        rel_segs.append(seg_c)
    return rel_scenes, rel_segs


def process(j):
    jid = j["id"]
    if job_manager.is_job_cancelled(jid) or j.get("status") == "cancelled":
        return
    cfg = config.load()
    j["status"] = "running"
    _log(j, "Starting media processing worker.", stage="starting", progress=5)
    kind, target = j["kind"], j["target"]

    if kind == "url":
        path, info = download(target, j)
    else:  # local file or live chunk
        path = Path(target)
        if not path.exists():
            raise FileNotFoundError(f"Source file not found: {path}")
        info = j["opts"].get("info", {})
        if not info:
            try:
                r = subprocess.run([
                    "ffprobe", "-v", "error", "-show_entries", "format=duration,size:format_tags=title",
                    "-of", "json", str(path)
                ], capture_output=True, text=True, timeout=10)
                probe_res = json.loads(r.stdout)
                fmt = probe_res.get("format", {})
                info = {
                    "title": fmt.get("tags", {}).get("title") or path.stem,
                    "duration": float(fmt.get("duration", 0)),
                    "filesize": int(fmt.get("size", path.stat().st_size))
                }
            except Exception:
                info = {"title": path.stem}
        j["title"] = info.get("title", path.stem)
        dur_local = float(info.get("duration") or 0.0)
        eff_mode, auto_fast = ingestion.resolve_processing_mode(j["opts"].get("processing_mode"), dur_local)
        j["_processing_mode"] = eff_mode
        j["_is_proxy_source"] = False
        if j["opts"].get("live") and (store.is_processed(path.resolve()) or any(c.get("source_file") == str(path.resolve()) for c in store.all_clips())):
            _log(j, "Chunk already processed - skipping", stage="skipped", progress=100)
            store.mark_processed(path.resolve())
            j["status"] = "done"
            return
        _log(
            j,
            f"Analyzing local video: {path.name} ({path.stat().st_size / (1024*1024):.1f} MB, {dur_local/60:.1f}m, mode={eff_mode.upper()})",
            stage="layout",
            progress=15,
            processing_mode=eff_mode,
            source_duration=dur_local,
            analysis_source="local_proxy_480p" if dur_local > 120 else "local_native",
        )

    if job_manager.is_job_cancelled(jid):
        return

    src = {
        "title": info.get("title") or j["opts"].get("title") or path.stem,
        "channel": info.get("uploader") or j["opts"].get("channel", "Local Upload"),
        "url": info.get("webpage_url") or j["opts"].get("url", "")
    }
    cfg_run = json.loads(json.dumps(cfg))
    if j["opts"].get("mode"):
        cfg_run["clip"]["mode"] = j["opts"]["mode"]

    _log(j, "Detecting video framing & face-cam layout…", stage="layout", progress=46)
    lay = layout_mod.get(path) if cfg_run["clip"]["mode"] == "shorts" else None
    _log(j, f"Face cam: {lay['cam'] if lay and lay.get('cam') else 'None (full frame mode)'}")

    if job_manager.is_job_cancelled(jid):
        return

    # Bounded-RAM streaming scene detection + proxy analysis
    _log(j, "Running streaming scene segmentation & adaptive visual analysis...", stage="vision", progress=48)
    v_res = vision.analyze_video_vision(
        path,
        progress_callback=lambda msg, pct: _log(j, msg if pct >= 50 and (pct % 15 < 5) else None, stage="vision", progress=48 + int(pct * 0.14)),
        use_proxy=(j.get("_processing_mode") != "quality"),
        heartbeat_cb=lambda cur_s, tot_s: _log(j, None, stage="vision", progress=48 + int((cur_s / max(1.0, tot_s or 1.0)) * 7)),
        cancel_check=lambda: job_manager.is_job_cancelled(jid),
    )
    _log(
        j,
        f"Vision: Detected {len(v_res['scenes'])} scenes ({v_res['classification']['type']}, proxy={v_res.get('analysis_proxy_used', False)})",
        stage="audio",
        progress=62,
    )

    if job_manager.is_job_cancelled(jid):
        return

    # Wait on concurrent early ASR future if already running, or run chunked ASR now
    a_pool, a_future = _AUDIO_FUTURES.pop(jid, (None, None))
    a_res = None
    if a_future is not None:
        _log(j, "Synchronizing concurrent chunked Faster-Whisper ASR & audio events...", stage="audio", progress=63)
        while not a_future.done():
            if job_manager.is_job_cancelled(jid):
                if a_pool:
                    a_pool.shutdown(wait=False)
                return
            job_manager.touch_heartbeat(jid, stage="audio")
            time.sleep(1.0)
        try:
            a_res = a_future.result()
        except Exception:
            a_res = None
        if a_pool:
            a_pool.shutdown(wait=False)

    if a_res is None:
        fast_aud_path = Path(j["opts"]["fast_audio_path"]) if j.get("opts", {}).get("fast_audio_path") else path
        _log(j, "Running chunked audio spectral events & Faster-Whisper transcription...", stage="audio", progress=64)
        a_res = audio_mod.transcribe_full(
            fast_aud_path,
            cfg_run["asr"]["model"],
            language=j["opts"].get("language"),
            chunk_sec=300.0,
            progress_callback=lambda msg, p: _log(j, msg, stage="audio", progress=64 + int(p * 0.05)),
            cancel_check=lambda: job_manager.is_job_cancelled(jid),
        )

    speech_detected = a_res["has_speech"]
    _log(j, f"Audio: Speech={speech_detected}, Lang={a_res.get('detected_language')}, Profile={a_res['audio_events']['audio_profile']}", progress=69)

    if job_manager.is_job_cancelled(jid):
        return

    cat_res = understanding.classify_video_category(
        v_res["scenes"], a_res, metadata=src,
        use_llm=(ai_local.get_processing_mode() == ai_local.MODE_GENUINE_AI),
    )
    detected_cat = j["opts"].get("category") or cat_res["category"]
    _log(j, f"Category classified: {detected_cat} (conf={cat_res['confidence']})")

    gaming_analysis = None
    if detected_cat == "gaming":
        gaming_analysis = gaming.analyze_gaming_content(
            v_res["scenes"], a_res, metadata=src, total_duration=v_res["duration"]
        )

    chosen_mode = j["opts"].get("content_mode") or "auto"
    if chosen_mode == "auto":
        chosen_mode = content_modes.select_best_mode(v_res["scenes"], a_res) if detected_cat == "gaming" else "auto"
        _log(j, f"AI Studio content mode: '{chosen_mode}' (category={detected_cat})")

    chosen_preset = j["opts"].get("editing_preset") or "auto_director"
    user_prefs = {}
    try:
        user_prefs = feedback.get_user_preferences()
    except Exception:
        pass
    target_aspect = str(j["opts"].get("aspect_ratio") or user_prefs.get("preferred_aspect_ratio") or "9:16")

    _log(j, f"Ranking candidate clips across 10 criteria ({detected_cat}, {target_aspect})...", stage="ranking", progress=70)
    min_dur = float(j["opts"].get("min_seconds") or cfg_run["clip"].get("min_seconds", 10))
    max_dur = float(j["opts"].get("max_seconds") or cfg_run["clip"].get("max_seconds", 90))
    tgt_dur = float(j["opts"].get("target_seconds") or cat_res["strategy"]["duration_range"]["target_s"])
    max_clips = int(j["opts"].get("max_per_source") or cfg_run["clip"].get("max_per_source", 3))
    min_score = float(j["opts"].get("min_score") or 48.0)

    ranked_wins = ranking.find_optimal_clips(
        v_res["scenes"],
        a_res,
        total_duration=v_res["duration"],
        max_clips=max_clips,
        min_duration=min_dur,
        max_duration=max_dur,
        target_duration=tgt_dur,
        min_score=min_score,
        weights=j["opts"].get("weights"),
        category=detected_cat,
        metadata=src,
        gaming_analysis=gaming_analysis,
    )

    for k_idx, w in enumerate(ranked_wins, 1):
        if job_manager.is_job_cancelled(jid):
            return
        _log(
            j,
            f"Building commentary & visual context for clip {k_idx}/{len(ranked_wins)} ({w['start']:.1f}s-{w['end']:.1f}s)...",
            stage="ranking",
            progress=min(73, 70 + k_idx),
            last_progress_at=time.time(),
        )
        w["category"] = detected_cat
        w["source_file"] = str(path.resolve())
        comm = commentary.build_commentary_script(
            w,
            v_res["scenes"],
            a_res,
            mode_id=chosen_mode,
            llm_model=j["opts"].get("llm_model"),
            category=detected_cat,
        )
        w["commentary"] = comm
        w["title"] = comm["title"]
        w["content_mode"] = chosen_mode
        w["segments"] = [
            s for s in a_res.get("segments", [])
            if not (s["end"] <= w["start"] or s["start"] >= w["end"])
        ]
        # When Pass-1 long-video ASR skipped word timestamps (>15m), compute exact word-level timings just for this selected clip
        if w["segments"] and not any(s.get("words") for s in w["segments"]):
            fast_aud_src = Path(j["opts"]["fast_audio_path"]) if j.get("opts", {}).get("fast_audio_path") else path
            refined = audio_mod.transcribe_window(fast_aud_src, w["start"], w["end"], cfg_run["asr"]["model"], language=j["opts"].get("language"))
            if refined:
                w["segments"] = refined
        w["transcript"] = " ".join(s["text"] for s in w["segments"])
        w["peak"] = int((w["start"] + w["end"]) / 2)

    wins = ranked_wins
    if not wins:
        _log(j, "Intelligent ranking threshold yielded 0 clips; falling back to audio/signal scan...", progress=73)
        wins = analyze.find_clips(path, info, cfg_run, lambda m: _log(j, m))

    if not wins:
        _log(j, "No suitable highlight segments found in video", stage="empty", progress=100)
        j["status"] = "done"
        return

    _log(j, f"Selected {len(wins)} clip(s) for editing & GPU rendering (Scores: {[w.get('score', 0) for w in wins]})", stage="rendering", progress=74)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    total_wins = len(wins)
    src_probe = vision.probe_video_stream(path)

    for i, w in enumerate(wins, 1):
        if job_manager.is_job_cancelled(jid) or j.get("status") == "cancelled":
            _log(j, "Job cancelled during rendering.")
            return
        cid = f"{stamp}_{slug(src['title'])}_{i:02d}"
        d = store.folder(cid)
        d.mkdir(parents=True, exist_ok=True)
        clip_progress = 74 + int(24 * (i / total_wins))
        dur = round(w["end"] - w["start"], 2)

        render_src = path
        render_start = float(w["start"])
        render_end = float(w["end"])
        render_scenes = v_res["scenes"]
        render_segs = w.get("segments", [])
        rendered_from_proxy = bool(j.get("_is_proxy_source", False))
        source_quality_note = f"native_{src_probe.get('height', 1080)}p" if not rendered_from_proxy else f"proxy_{src_probe.get('height', 480)}p"

        # Fast-mode URL -> fetch native <=1080p clip section for just this highlight interval
        if rendered_from_proxy and kind == "url":
            vid_tag = ingestion.extract_canonical_source_key(target).replace(":", "_")
            sec_mp4 = config.SOURCES / f"{vid_tag}_hd_{int(w['start'])}_{int(w['end'])}.mp4"
            _log(j, f"Fetching native HD section for Clip {i}/{total_wins} ({w['start']:.1f}s-{w['end']:.1f}s)...", stage="rendering", progress=clip_progress - 2)
            sec_res = ingestion.fetch_hd_clip_section(
                target,
                start_sec=w["start"],
                end_sec=w["end"],
                out_path=sec_mp4,
                vid_tag=vid_tag,
                job_id=jid,
                max_height=1080,
            )
            if sec_res.get("ok"):
                render_src = Path(sec_res["file_path"])
                offset_s = float(sec_res["section_start"])
                render_start = float(sec_res["offset_sec"])
                render_end = render_start + dur
                render_scenes, render_segs = _shift_window_scenes_and_segments(
                    v_res["scenes"], w.get("segments", []), offset_s, w["start"], w["end"]
                )
                rendered_from_proxy = False
                sec_probe = vision.probe_video_stream(render_src)
                source_quality_note = f"native_{sec_probe.get('height', 1080)}p_section"
                _log(j, f"Acquired native {sec_probe.get('height', 1080)}p HD section for Clip {i} ({render_src.stat().st_size/(1024*1024):.1f} MB).")
            else:
                _log(j, f"HD section unavailable ({sec_res.get('reason', 'unsupported')}); rendering honestly from {source_quality_note} without upscaling claim.")

        _log(j, f"Directing {target_aspect} Clip {i}/{total_wins} ({dur:.1f}s, {detected_cat}, source={source_quality_note})...", stage="rendering", progress=clip_progress)

        manual_ov = dict(j["opts"].get("editing_overrides") or {})
        manual_ov.setdefault("aspect_ratio", target_aspect)
        manual_ov.setdefault("category", detected_cat)
        manual_ov.setdefault("has_speech", speech_detected)
        manual_ov.setdefault("subtitle_mode", str(j["opts"].get("subtitle_mode") or "off"))
        if gaming_analysis:
            manual_ov.setdefault("hud_profile", gaming_analysis.get("hud_profile"))
        if user_prefs.get("profanity_filter") is not None:
            manual_ov.setdefault("profanity_filter", bool(user_prefs["profanity_filter"]))

        comm = dict(w.get("commentary") or {})
        comm["category"] = detected_cat
        edit_plan = director.create_editing_plan(
            video_path=render_src,
            clip_start=render_start,
            clip_end=render_end,
            scenes=render_scenes,
            script_data=comm,
            preset_id=chosen_preset,
            manual_overrides=manual_ov,
        )

        retention_res = quality_control.evaluate_audience_retention(edit_plan, a_res, render_scenes)

        out_video_path = d / "clip.mp4"
        with hardware.GPULockContext():
            render_advanced.render_short_advanced(
                source_path=render_src,
                editing_plan=edit_plan,
                out_path=out_video_path,
                segments=render_segs,
                codec=j["opts"].get("codec", "h264"),
                bitrate=j["opts"].get("bitrate", "12M"),
                fps=int(j["opts"].get("fps", 30)),
            )

        qc_res = quality_control.verify_rendered_short(out_video_path, expected_duration=dur)
        if not qc_res["passed"]:
            _log(j, f"QC Warning for {cid}: {'; '.join(qc_res['errors'])}")

        clip_title = w.get("title") or (comm.get("title") if comm else None) or seo.generate_title({"transcript": w.get("transcript", "")}, cfg_run)
        is_gta6_tag = bool(gaming_analysis and "Grand Theft Auto VI" in gaming_analysis["footage_classification"].get("inferred_game", ""))
        tags = ["GTA 6", "Vice City", "Gaming", "Shorts"] if is_gta6_tag else [detected_cat.replace("_", " ").title(), "Clips", "Shorts"]
        try:
            from . import trends_agent
            tp = trends_agent.get_active_trend_pack()
            if tp.get("live_feed_available"):
                for kw in tp.get("trending_keywords", [])[:4]:
                    if kw.lower() not in {t.lower() for t in tags}:
                        tags.append(kw)
        except Exception:
            pass

        meta = {
            "title": clip_title,
            "description": comm.get("full_voiceover_text", ""),
            "tags": tags,
            "thumb_text": "GTA VI" if is_gta6_tag else detected_cat.replace("_", " ").upper(),
            "id": cid,
            "category": detected_cat,
            "aspect_ratio": target_aspect,
            "duration_bucket": w.get("duration_bucket", "standard"),
            "source": src,
            "source_file": str(path.resolve()),
            "rendered_source_quality": source_quality_note,
            "rendered_from_proxy": rendered_from_proxy,
            "peak": w.get("peak", int(w["start"])),
            "ai": {
                "engine": "local_ai_brain_v4",
                "category": detected_cat,
                "category_confidence": cat_res["confidence"],
                "content_mode": w.get("content_mode", chosen_mode),
                "editing_preset": edit_plan["preset_name"],
                "score": w.get("score", 75.0),
                "score_breakdown": w.get("breakdown", {}),
                "dimensions": w.get("dimensions", {}),
                "explanation": w.get("explanation", ""),
                "is_virality_guarantee": False,
                "classification": v_res.get("classification", {}),
            },
            "script": comm.get("script", {}),
            "fact_checks": comm.get("fact_checks", []),
            "editing_plan": edit_plan,
            "retention": retention_res,
            "quality_control": qc_res,
            "has_speech": bool(len(w.get("transcript", "")) > 0),
            "stream": (j["opts"].get("title") if j["opts"].get("live") else None),
            "stream_url": (j["opts"].get("url") if j["opts"].get("live") else None),
            "status": "new",
            "approved": False,
            "generated": True,
            "star": bool(w.get("score", 0) >= 80),
            "transcript": w.get("transcript", ""),
            "start": w["start"],
            "end": w["end"],
            "score": w.get("score", 75.0),
            "duration": dur,
            "mode": cfg_run["clip"]["mode"],
            "created": datetime.datetime.now().isoformat(timespec="seconds")
        }
        store.save(cid, meta)
        j["clips"].append(cid)
        _log(j, f"Clip {i}/{total_wins} ready: {clip_title} ({edit_plan['preset_name']}, Score {w.get('score', 0)}, QC {'PASS' if qc_res['passed'] else 'WARN'})")

        if cfg["youtube"]["auto_upload"] or j["opts"].get("auto_upload"):
            try:
                youtube.upload(cid)
                _log(j, f"Uploaded {cid} to YouTube")
            except Exception as e:
                _log(j, f"Upload skipped/failed: {e}")

    if kind != "url":
        store.mark_processed(Path(path).resolve())

    _log(j, f"Completed: {len(wins)} clip(s) professionally directed and rendered", stage="completed", progress=100, download_speed_bps=0.0, eta_seconds=None)
    j["status"] = "done"


def worker():
    while True:
        jid = Q.get()
        j = JOBS.get(jid) or job_manager.get_job(jid)
        if not j:
            continue
        JOBS[jid] = j
        if job_manager.is_job_cancelled(jid) or j.get("status") == "cancelled":
            continue
        job_manager.clear_job_cancel(jid)
        persisted = job_manager.update_job_state(jid, status="running", stage="starting", increment_attempt=True)
        if persisted:
            _sync_job_dict(j, persisted)
        try:
            process(j)
            if job_manager.is_job_cancelled(jid):
                continue
            if j.get("status") == "done":
                done_p = job_manager.update_job_state(jid, status="done", stage="completed", progress=100, clips=j.get("clips"), download_speed_bps=0.0, eta_seconds=None)
                if done_p:
                    _sync_job_dict(j, done_p)
        except Exception as e:
            if job_manager.is_job_cancelled(jid):
                cancel_p = job_manager.get_job(jid)
                if cancel_p:
                    _sync_job_dict(j, cancel_p)
                continue
            err_obj = health.format_structured_error(
                j.get("stage", "pipeline"),
                e,
                recoverable=bool(getattr(e, "recoverable", True)),
            )
            j["status"] = "error"
            j["stage"] = "error"
            j["error"] = str(e)
            j["error_detail"] = err_obj
            _log(j, f"ERROR [{err_obj['error_code']}]: {e}")
            err_p = job_manager.update_job_state(jid, status="error", stage="error", error_obj=err_obj, error_message=str(e), download_speed_bps=0.0, eta_seconds=None)
            if err_p:
                _sync_job_dict(j, err_p)


def start():
    rec = job_manager.recover_interrupted_jobs(requeue_fn=lambda jid: Q.put(jid))
    for saved_j in job_manager.list_jobs(100):
        JOBS[saved_j["id"]] = saved_j
    workers = max(1, int(config.load().get("workers", 2)))
    for _ in range(workers):
        threading.Thread(target=worker, daemon=True).start()
    lim = health.get_processing_limits()
    job_manager.start_watchdog(
        requeue_fn=lambda jid: Q.put(jid),
        poll_interval_sec=5.0,
        download_stall_timeout_sec=float(lim.get("download_stall_timeout_sec", 45.0)),
        processing_stall_timeout_sec=float(lim.get("processing_stall_timeout_sec", 180.0)),
    )
    return rec
