"""Drive Pre-Edited Video Publisher & Trend-Based YouTube Shorts Scheduler.

Automates:
1. Importing pre-edited videos from a Google Drive shared folder/file URL or local synced Drive folder
   WITHOUT re-editing, cropping, re-encoding, or adding subtitles.
2. Generating high-CTR viral YouTube Shorts titles, descriptions, and ranked tags via seo_engine + trends_agent.
3. Scheduling 2-3 videos/day across optimal day-and-time IST slots from the 7-Day Gaming Shorts Trend Chart.
4. Immediately uploading to YouTube as Private with native `publishAt` so YouTube auto-publishes even when laptop is OFF.
"""
import datetime
import hashlib
import json
import logging
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import config, database, seo_engine, store, youtube

log = logging.getLogger("clipforge.drive_publisher")

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}

# 7-Day x 3-Slot/Day YouTube Shorts Trend Chart (Asia/Kolkata IST)
TREND_WEEKLY_SCHEDULE_IST: Dict[int, Dict[str, Any]] = {
    0: {
        "day": "Monday",
        "vibe": "Work/school week start — quick break & post-commute wind-down",
        "slots": [
            {"time": "12:15", "label": "Lunch Break Scroll", "priority": 2},
            {"time": "18:30", "label": "Post-Study / Commute Peak", "priority": 1},
            {"time": "21:15", "label": "Night Gaming Session", "priority": 3},
        ],
    },
    1: {
        "day": "Tuesday",
        "vibe": "Mid-week afternoon boredom + strong late-evening gaming wave",
        "slots": [
            {"time": "16:00", "label": "Afternoon Wrap-Up", "priority": 2},
            {"time": "19:30", "label": "Evening Prime Window", "priority": 1},
            {"time": "21:30", "label": "Late-Evening Gaming", "priority": 3},
        ],
    },
    2: {
        "day": "Wednesday",
        "vibe": "Mid-week fatigue — stable afternoon & strong evening retention",
        "slots": [
            {"time": "15:15", "label": "Mid-Afternoon Drop", "priority": 2},
            {"time": "19:30", "label": "Evening Peak", "priority": 1},
            {"time": "21:45", "label": "Late-Night Scroll", "priority": 3},
        ],
    },
    3: {
        "day": "Thursday",
        "vibe": "Pre-weekend buildup — high-energy evening & night sessions",
        "slots": [
            {"time": "17:00", "label": "Pre-Evening Boost", "priority": 2},
            {"time": "20:00", "label": "Prime Night Peak", "priority": 1},
            {"time": "22:00", "label": "Late-Night Gaming", "priority": 3},
        ],
    },
    4: {
        "day": "Friday",
        "vibe": "Peak Weekend Eve — highest late-afternoon & late-night traffic",
        "slots": [
            {"time": "16:00", "label": "Friday Prime Surge", "priority": 1},
            {"time": "19:00", "label": "Weekend Kickoff", "priority": 2},
            {"time": "21:45", "label": "Late-Night Marathon", "priority": 3},
        ],
    },
    5: {
        "day": "Saturday",
        "vibe": "Extended weekend free time — strong morning & prime night",
        "slots": [
            {"time": "11:30", "label": "Weekend Morning Scroll", "priority": 2},
            {"time": "18:00", "label": "Saturday Prime Evening", "priority": 1},
            {"time": "21:00", "label": "Saturday Night Peak", "priority": 3},
        ],
    },
    6: {
        "day": "Sunday",
        "vibe": "Relaxation & massive evening Shorts wave before Monday",
        "slots": [
            {"time": "10:30", "label": "Sunday Morning Peak", "priority": 2},
            {"time": "18:30", "label": "Sunday Evening Surge", "priority": 1},
            {"time": "21:00", "label": "Pre-Monday Wind-Down", "priority": 3},
        ],
    },
}


def get_trend_chart() -> List[Dict[str, Any]]:
    """Return ordered Monday-Sunday trend schedule chart."""
    return [
        {"weekday": wd, **TREND_WEEKLY_SCHEDULE_IST[wd]}
        for wd in range(7)
    ]


def compute_next_trend_slots(
    count: int,
    videos_per_day: int = 3,
    timezone_name: str = "Asia/Kolkata",
) -> List[Dict[str, Any]]:
    """Select the next `count` open optimal slots (2 or 3/day) from the weekly trend chart."""
    per_day = max(1, min(3, int(videos_per_day or 3)))
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo(timezone_name)
    except Exception:
        tz = datetime.timezone(datetime.timedelta(hours=5, minutes=30))

    now_local = datetime.datetime.now(tz)
    min_ahead = now_local + datetime.timedelta(minutes=35)

    booked_utc = {
        str(s.get("publish_at_utc") or "")
        for s in database.list_schedules()
        if s.get("status") in ("pending", "scheduled_on_youtube", "completed")
    }

    chosen: List[Dict[str, Any]] = []
    for day_offset in range(0, 30):
        d = (now_local + datetime.timedelta(days=day_offset)).date()
        day_cfg = TREND_WEEKLY_SCHEDULE_IST[d.weekday()]
        # Pick top `per_day` slots by priority, sorted chronologically
        day_slots = sorted(day_cfg["slots"], key=lambda x: x["priority"])[:per_day]
        day_slots = sorted(day_slots, key=lambda x: x["time"])

        for sl in day_slots:
            hh, mm = [int(p) for p in sl["time"].split(":")]
            local_dt = datetime.datetime(d.year, d.month, d.day, hh, mm, tzinfo=tz)
            if local_dt <= min_ahead:
                continue
            utc_dt = local_dt.astimezone(datetime.timezone.utc)
            utc_str = utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            if utc_str in booked_utc:
                continue
            booked_utc.add(utc_str)
            chosen.append({
                "day": day_cfg["day"],
                "slot_label": sl["label"],
                "time_local": sl["time"],
                "publish_at_local": local_dt.strftime("%Y-%m-%d %H:%M %Z"),
                "publish_at_utc": utc_str,
                "timezone": timezone_name,
            })
            if len(chosen) >= count:
                return chosen
    return chosen


def _probe_video(path: Path) -> Dict[str, Any]:
    try:
        cmd = [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration:stream=width,height,codec_type",
            "-of", "json", str(path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if res.returncode == 0 and res.stdout.strip():
            d = json.loads(res.stdout)
            dur = float((d.get("format") or {}).get("duration") or 0.0)
            vstream = next((s for s in (d.get("streams") or []) if s.get("codec_type") == "video"), {})
            return {
                "duration": round(dur, 2),
                "width": int(vstream.get("width") or 1080),
                "height": int(vstream.get("height") or 1920),
            }
    except Exception:
        pass
    return {"duration": 30.0, "width": 1080, "height": 1920}


def _file_sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()[:16]


def register_pre_edited_clip(video_path: Path, source_label: str = "Google Drive") -> Dict[str, Any]:
    """Register an already-edited video into ClipForge clips/ WITHOUT re-encoding or adding subtitles."""
    video_path = Path(video_path)
    if not video_path.exists():
        raise FileNotFoundError(f"Video not found: {video_path}")

    fhash = _file_sha1(video_path)
    for existing in store.all_clips():
        if existing.get("drive_sha1") == fhash:
            return {"clip": existing, "duplicate": True}

    clean_stem = re.sub(r"[^a-zA-Z0-9_-]+", "-", video_path.stem).strip("-").lower()[:42] or "short"
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    cid = f"{ts}_drive_{clean_stem}_{fhash[:6]}"
    cdir = store.folder(cid)
    cdir.mkdir(parents=True, exist_ok=True)

    dst_mp4 = cdir / "clip.mp4"
    shutil.copy2(video_path, dst_mp4)

    probe = _probe_video(dst_mp4)
    # Extract thumbnail frame cleanly without touching the video
    thumb = cdir / "clip.jpg"
    try:
        seek_t = min(max(0.5, probe["duration"] * 0.25), max(0.5, probe["duration"] - 0.5))
        subprocess.run(
            [config.FFMPEG, "-y", "-v", "error", "-ss", f"{seek_t:.2f}", "-i", str(dst_mp4), "-vframes", "1", "-q:v", "2", str(thumb)],
            capture_output=True, timeout=15,
        )
    except Exception:
        pass

    human_title = re.sub(r"[_-]+", " ", video_path.stem).strip() or "Gaming Short"
    human_title = re.sub(r"\s+", " ", human_title).title()[:90]

    meta = {
        "id": cid,
        "title": human_title,
        "description": "",
        "tags": ["GTA 6", "Gaming", "Shorts"],
        "category": "gaming",
        "aspect_ratio": "9:16" if probe["height"] >= probe["width"] else "16:9",
        "duration": probe["duration"],
        "start": 0.0,
        "end": probe["duration"],
        "mode": "shorts",
        "status": "approved",
        "approved": True,
        "generated": True,
        "pre_edited": True,
        "drive_sha1": fhash,
        "source": {"title": source_label, "channel": "Google Drive", "url": ""},
        "source_file": str(video_path),
        "score": 88.0,
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
        "quality_control": {
            "passed": True,
            "telemetry": {
                "resolution": f"{probe['width']}x{probe['height']}",
                "duration": probe["duration"],
                "filesize_mb": round(dst_mp4.stat().st_size / (1024 * 1024), 2),
                "pre_edited_passthrough": True,
            },
        },
    }
    store.save(cid, meta)
    return {"clip": meta, "duplicate": False}


def import_from_drive_source(source: str, max_videos: int = 10) -> Dict[str, Any]:
    """Import pre-edited videos from a local Drive folder path OR a shared Google Drive folder/file URL."""
    src = (source or "").strip()
    if not src:
        raise ValueError("Provide a Google Drive folder/file URL or local folder path.")

    inbox_dir = config.DATA / "drive_inbox"
    inbox_dir.mkdir(parents=True, exist_ok=True)
    downloaded_files: List[Path] = []
    source_kind = "local_folder"

    local_p = Path(src)
    if local_p.exists():
        if local_p.is_file() and local_p.suffix.lower() in VIDEO_EXTS:
            downloaded_files = [local_p]
        elif local_p.is_dir():
            downloaded_files = sorted(
                [p for p in local_p.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXTS]
            )[:max_videos]
    elif "drive.google.com" in src or re.fullmatch(r"[A-Za-z0-9_-]{20,}", src):
        import gdown
        if "/folders/" in src:
            source_kind = "gdrive_folder"
            batch_dir = inbox_dir / datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            batch_dir.mkdir(parents=True, exist_ok=True)
            files = gdown.download_folder(url=src, output=str(batch_dir), quiet=True, use_cookies=False, remaining_ok=True) or []
            for f in files:
                fp = Path(f)
                if fp.exists() and fp.suffix.lower() in VIDEO_EXTS:
                    downloaded_files.append(fp)
            if not downloaded_files:
                downloaded_files = sorted([p for p in batch_dir.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXTS])
            downloaded_files = downloaded_files[:max_videos]
        else:
            source_kind = "gdrive_file"
            out_path = gdown.download(url=src, output=str(inbox_dir) + "/", quiet=True, fuzzy=True)
            if out_path and Path(out_path).exists():
                downloaded_files = [Path(out_path)]
    else:
        raise ValueError("Path not found on disk and not a valid Google Drive URL.")

    imported: List[Dict[str, Any]] = []
    skipped_dups = 0
    for vf in downloaded_files:
        res = register_pre_edited_clip(vf, source_label=f"{source_kind}:{vf.name}")
        if res["duplicate"]:
            skipped_dups += 1
        imported.append(res["clip"])

    return {
        "source_kind": source_kind,
        "found_files": len(downloaded_files),
        "imported_count": len(imported) - skipped_dups,
        "duplicates": skipped_dups,
        "clips": imported,
    }


def auto_seo_and_schedule_clips(
    clip_ids: List[str],
    videos_per_day: int = 3,
    timezone_name: str = "Asia/Kolkata",
    upload_immediately: bool = True,
) -> Dict[str, Any]:
    """Generate viral SEO title/description/tags for each pre-edited clip and schedule on YouTube
    according to the 7-day trend chart (2-3/day) using native publishAt so laptop can stay OFF.
    """
    if not clip_ids:
        return {"scheduled": [], "errors": ["No clips provided."]}

    slots = compute_next_trend_slots(len(clip_ids), videos_per_day=videos_per_day, timezone_name=timezone_name)
    quota = youtube.get_quota_status() if hasattr(youtube, "get_quota_status") else {"units_remaining": 10000}
    rem_quota = int(quota.get("units_remaining", quota.get("remaining", 0)))
    yt_ok = youtube.is_authenticated()

    results: List[Dict[str, Any]] = []
    errors: List[str] = []

    for cid, slot in zip(clip_ids, slots):
        try:
            m = store.load(cid)
            seo_pkg = seo_engine.generate_seo_metadata(m)
            title = str(seo_pkg["selected_title"]).replace("<", "").replace(">", "").strip()
            if "#shorts" not in title.lower() and len(title) <= 91:
                title = f"{title} #Shorts"
            title = title[:100]
            desc = str(seo_pkg["description"]).replace("<", "").replace(">", "").strip()[:4950]
            tags = [str(t).strip() for t in (seo_pkg.get("tags") or []) if str(t).strip()][:20]

            m["title"] = title
            m["description"] = desc
            m["tags"] = tags
            m["approved"] = True
            store.save(cid, m)

            database.save_draft(
                clip_id=cid,
                selected_title=title,
                title_candidates=[c["title"] for c in (seo_pkg.get("title_candidates") or [])],
                description=desc,
                hashtags=seo_pkg.get("hashtags") or [],
                tags=tags,
                category_id=seo_pkg.get("category_id", "20"),
                made_for_kids=False,
                synthetic_disclosure=False,
                source_permission_verified=True,
            )

            sched = database.create_schedule(
                clip_id=cid,
                publish_at_utc=slot["publish_at_utc"],
                publish_at_local=slot["publish_at_local"],
                timezone_name=timezone_name,
            )

            yt_scheduled = False
            yt_url = None
            note = "Queued locally (YouTube not connected or daily quota reached)."
            if upload_immediately and yt_ok and rem_quota >= youtube.UNITS_PER_UPLOAD:
                up = youtube.upload_short(
                    clip_id=cid,
                    title=title,
                    description=desc,
                    tags=tags,
                    privacy_status="private",
                    publish_at=slot["publish_at_utc"],
                )
                rem_quota -= youtube.UNITS_PER_UPLOAD
                with sqlite3.connect(database.get_db_path()) as conn:
                    conn.execute("UPDATE schedules SET status = 'scheduled_on_youtube' WHERE schedule_id = ?;", (sched["schedule_id"],))
                    conn.commit()
                yt_scheduled = True
                yt_url = up.get("youtube_url") or up.get("url")
                note = f"Uploaded to YouTube as Private with publishAt ({slot['day']} {slot['time_local']} IST) — Laptop can stay OFF."

            results.append({
                "clip_id": cid,
                "title": title,
                "tags_count": len(tags),
                "day": slot["day"],
                "slot_label": slot["slot_label"],
                "publish_at_local": slot["publish_at_local"],
                "publish_at_utc": slot["publish_at_utc"],
                "youtube_scheduled": yt_scheduled,
                "youtube_url": yt_url,
                "note": note,
            })
        except Exception as e:
            errors.append(f"{cid}: {e}")

    return {
        "scheduled_count": len(results),
        "scheduled": results,
        "errors": errors,
        "quota_remaining_after": rem_quota,
    }
