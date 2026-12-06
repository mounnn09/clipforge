"""ClipForge SQLite Database & Persistent State Engine.
Provides persistent relational storage for:
- Connected YouTube Channels & OAuth Metadata
- Clips, Video Drafts, & AI SEO Candidates
- Resumable Upload Jobs & Progress Tracking
- Publication Calendars & Timezone-Aware Schedules (including Asia/Kolkata)
- Historical Analytics Snapshots & Performance Aggregations
- Source Footage Copyright & Editorial Permission Checklists
"""
import contextlib
import datetime
import json
import logging
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import config

log = logging.getLogger("clipforge.database")


def get_db_path() -> Path:
    """Returns database path with environment variable override for test isolation."""
    env_path = os.environ.get("CLIPFORGE_DB_PATH")
    if env_path:
        return Path(env_path)
    return config.DATA / "clipforge.db"


@contextlib.contextmanager
def get_db():
    """Thread-safe context manager for SQLite connection with WAL mode."""
    db_p = get_db_path()
    db_p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_p), timeout=20.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """Creates database schema if tables do not exist."""
    with get_db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS channels (
            channel_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            custom_url TEXT,
            avatar_url TEXT,
            subscriber_count INTEGER DEFAULT 0,
            video_count INTEGER DEFAULT 0,
            view_count INTEGER DEFAULT 0,
            connected_at TEXT NOT NULL,
            last_sync_at TEXT,
            scopes TEXT,
            is_active INTEGER DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS clips (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT,
            tags TEXT,
            category_id TEXT DEFAULT '20',
            source TEXT,
            source_file TEXT,
            start_sec REAL DEFAULT 0.0,
            end_sec REAL DEFAULT 0.0,
            duration REAL DEFAULT 0.0,
            status TEXT DEFAULT 'new',
            score REAL DEFAULT 75.0,
            retention_index REAL DEFAULT 75.0,
            approved INTEGER DEFAULT 0,
            star INTEGER DEFAULT 0,
            privacy TEXT DEFAULT 'private',
            youtube_id TEXT,
            youtube_url TEXT,
            uploaded_at TEXT,
            scheduled_at TEXT,
            raw_metadata TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS drafts (
            draft_id TEXT PRIMARY KEY,
            clip_id TEXT NOT NULL,
            title_candidates TEXT,
            selected_title TEXT NOT NULL,
            description TEXT,
            hashtags TEXT,
            tags TEXT,
            category_id TEXT DEFAULT '20',
            thumbnail_path TEXT,
            made_for_kids INTEGER DEFAULT 0,
            synthetic_disclosure INTEGER DEFAULT 1,
            source_permission_verified INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (clip_id) REFERENCES clips (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS upload_jobs (
            job_id TEXT PRIMARY KEY,
            clip_id TEXT NOT NULL,
            status TEXT DEFAULT 'queued',
            progress_pct INTEGER DEFAULT 0,
            bytes_uploaded INTEGER DEFAULT 0,
            total_bytes INTEGER DEFAULT 0,
            retry_count INTEGER DEFAULT 0,
            error_message TEXT,
            youtube_id TEXT,
            created_at TEXT NOT NULL,
            started_at TEXT,
            completed_at TEXT,
            FOREIGN KEY (clip_id) REFERENCES clips (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS schedules (
            schedule_id TEXT PRIMARY KEY,
            clip_id TEXT NOT NULL,
            publish_at_utc TEXT NOT NULL,
            publish_at_local TEXT NOT NULL,
            timezone TEXT DEFAULT 'Asia/Kolkata',
            status TEXT DEFAULT 'pending',
            created_at TEXT NOT NULL,
            FOREIGN KEY (clip_id) REFERENCES clips (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS analytics_snapshots (
            snapshot_id TEXT PRIMARY KEY,
            clip_id TEXT,
            youtube_id TEXT NOT NULL,
            views INTEGER DEFAULT 0,
            likes INTEGER DEFAULT 0,
            comments INTEGER DEFAULT 0,
            estimated_minutes_watched REAL DEFAULT 0.0,
            average_view_duration_sec REAL DEFAULT 0.0,
            subscribers_gained INTEGER DEFAULT 0,
            captured_at TEXT NOT NULL,
            source_type TEXT DEFAULT 'youtube_api_actual',
            is_test INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS permissions (
            permission_id TEXT PRIMARY KEY,
            clip_id TEXT NOT NULL UNIQUE,
            source_file TEXT,
            source_hash TEXT,
            footage_classification TEXT DEFAULT 'verified_gameplay',
            license_type TEXT DEFAULT 'fair_use_commentary',
            rights_confirmed INTEGER DEFAULT 0,
            notes TEXT,
            verified_at TEXT NOT NULL,
            FOREIGN KEY (clip_id) REFERENCES clips (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS workflow_jobs (
            job_id TEXT PRIMARY KEY,
            source_file TEXT NOT NULL,
            profile_id TEXT NOT NULL DEFAULT 'auto',
            status TEXT NOT NULL DEFAULT 'pending',
            current_stage TEXT NOT NULL DEFAULT 'source_validation',
            progress_pct INTEGER DEFAULT 0,
            total_stages INTEGER DEFAULT 20,
            completed_stages INTEGER DEFAULT 0,
            config_json TEXT,
            result_json TEXT,
            error_message TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS workflow_stages (
            stage_id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL,
            stage_number INTEGER NOT NULL,
            stage_name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            progress_pct INTEGER DEFAULT 0,
            checkpoint_data TEXT,
            duration_sec REAL DEFAULT 0.0,
            error_message TEXT,
            started_at TEXT,
            completed_at TEXT,
            FOREIGN KEY (job_id) REFERENCES workflow_jobs (job_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS production_profiles (
            profile_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            content_mode TEXT NOT NULL,
            editing_preset TEXT NOT NULL,
            voice_id TEXT NOT NULL,
            caption_preset TEXT NOT NULL,
            target_duration REAL DEFAULT 30.0,
            min_score REAL DEFAULT 45.0,
            max_overlap_pct REAL DEFAULT 30.0,
            is_built_in INTEGER DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS system_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS qa_reports (
            report_id TEXT PRIMARY KEY,
            clip_id TEXT NOT NULL,
            classification TEXT NOT NULL,
            overall_score REAL NOT NULL,
            passed_checks INTEGER NOT NULL,
            total_checks INTEGER NOT NULL,
            checks_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (clip_id) REFERENCES clips (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS user_feedback (
            feedback_id TEXT PRIMARY KEY,
            clip_id TEXT NOT NULL,
            category TEXT DEFAULT 'general',
            action TEXT NOT NULL,
            rating INTEGER,
            orig_start REAL,
            orig_end REAL,
            adjusted_start REAL,
            adjusted_end REAL,
            subtitle_corrections_json TEXT,
            preferred_styles_json TEXT,
            feature_vector_json TEXT,
            consent_given INTEGER NOT NULL DEFAULT 0,
            human_reviewed INTEGER NOT NULL DEFAULT 1,
            license_verified INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS user_preferences (
            pref_key TEXT PRIMARY KEY,
            value_json TEXT NOT NULL,
            consent_given INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS training_datasets (
            dataset_version TEXT PRIMARY KEY,
            sample_count INTEGER NOT NULL,
            train_count INTEGER NOT NULL,
            val_count INTEGER NOT NULL,
            test_count INTEGER NOT NULL,
            dataset_hash TEXT NOT NULL,
            manifest_path TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS model_registry (
            model_version TEXT PRIMARY KEY,
            model_type TEXT NOT NULL,
            category TEXT DEFAULT 'global',
            dataset_version TEXT,
            weights_json TEXT NOT NULL,
            metrics_json TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS pipeline_jobs (
            job_id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            target TEXT NOT NULL,
            title TEXT,
            status TEXT NOT NULL DEFAULT 'queued',
            stage TEXT NOT NULL DEFAULT 'queued',
            progress INTEGER NOT NULL DEFAULT 0,
            opts_json TEXT,
            log_json TEXT,
            clips_json TEXT,
            error_json TEXT,
            error_message TEXT,
            attempt_count INTEGER NOT NULL DEFAULT 0,
            max_retries INTEGER NOT NULL DEFAULT 1,
            processing_mode TEXT DEFAULT 'balanced',
            downloaded_bytes INTEGER DEFAULT 0,
            total_bytes INTEGER DEFAULT 0,
            download_speed_bps REAL DEFAULT 0.0,
            eta_seconds REAL,
            elapsed_s REAL DEFAULT 0.0,
            last_progress_at REAL,
            heartbeat_at REAL,
            retry_count INTEGER DEFAULT 0,
            stall_count INTEGER DEFAULT 0,
            analysis_source TEXT,
            source_duration REAL DEFAULT 0.0,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        """)
        existing_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(pipeline_jobs)").fetchall()
        }
        migrations = [
            ("processing_mode", "TEXT DEFAULT 'balanced'"),
            ("downloaded_bytes", "INTEGER DEFAULT 0"),
            ("total_bytes", "INTEGER DEFAULT 0"),
            ("download_speed_bps", "REAL DEFAULT 0.0"),
            ("eta_seconds", "REAL"),
            ("elapsed_s", "REAL DEFAULT 0.0"),
            ("last_progress_at", "REAL"),
            ("heartbeat_at", "REAL"),
            ("retry_count", "INTEGER DEFAULT 0"),
            ("stall_count", "INTEGER DEFAULT 0"),
            ("analysis_source", "TEXT"),
            ("source_duration", "REAL DEFAULT 0.0"),
        ]
        for col, ddl in migrations:
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE pipeline_jobs ADD COLUMN {col} {ddl}")

        conn.execute("""
        CREATE TABLE IF NOT EXISTS agent_runs (
            run_id TEXT PRIMARY KEY,
            agent_id TEXT NOT NULL,
            action TEXT NOT NULL,
            status TEXT NOT NULL,
            summary TEXT,
            details_json TEXT,
            duration_s REAL DEFAULT 0.0,
            started_at REAL NOT NULL,
            finished_at REAL
        );
        """)
    log.info(f"SQLite database initialized at {get_db_path()}")


def sync_from_json_store():
    """Migrates existing clips from clips/<id>/meta.json into SQLite."""
    init_db()
    clips_dir = config.clips_dir()
    if not clips_dir.exists():
        return 0

    imported_count = 0
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()

    with get_db() as conn:
        for d in clips_dir.iterdir():
            meta_file = d / "meta.json"
            if not meta_file.exists():
                continue
            try:
                m = json.loads(meta_file.read_text(encoding="utf-8"))
                cid = str(m.get("id") or d.name)
                title = str(m.get("title") or "Untitled Clip")
                desc = str(m.get("description") or "")
                tags = json.dumps(m.get("tags") or [])
                raw_src = m.get("source")
                src = json.dumps(raw_src) if isinstance(raw_src, (dict, list)) else str(raw_src or "")
                src_file = str(m.get("source_file") or "")
                start_sec = float(m.get("start") or 0.0)
                end_sec = float(m.get("end") or 0.0)
                duration = float(m.get("duration") or max(0.1, end_sec - start_sec))
                status = m.get("status") or "new"
                score = float(m.get("score") or 75.0)
                ret_idx = float(m.get("retention", {}).get("retention_index") or score)
                approved = 1 if m.get("approved") else 0
                star = 1 if m.get("star") else 0
                privacy = m.get("privacy") or "private"
                yt_id = m.get("youtube_id")
                yt_url = m.get("youtube_url")
                uploaded_at = m.get("uploaded_at")

                conn.execute("""
                INSERT INTO clips (
                    id, title, description, tags, source, source_file,
                    start_sec, end_sec, duration, status, score, retention_index,
                    approved, star, privacy, youtube_id, youtube_url, uploaded_at,
                    raw_metadata, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title,
                    description=excluded.description,
                    tags=excluded.tags,
                    status=excluded.status,
                    score=excluded.score,
                    retention_index=excluded.retention_index,
                    approved=excluded.approved,
                    star=excluded.star,
                    privacy=excluded.privacy,
                    youtube_id=excluded.youtube_id,
                    youtube_url=excluded.youtube_url,
                    uploaded_at=excluded.uploaded_at,
                    raw_metadata=excluded.raw_metadata,
                    updated_at=excluded.updated_at;
                """, (
                    cid, title, desc, tags, src, src_file,
                    start_sec, end_sec, duration, status, score, ret_idx,
                    approved, star, privacy, yt_id, yt_url, uploaded_at,
                    json.dumps(m, ensure_ascii=False), now, now
                ))
                imported_count += 1
            except Exception as e:
                log.warning(f"Error migrating clip {d.name} to SQLite: {e}")

    log.info(f"SQLite sync complete: {imported_count} clips synced from disk.")
    return imported_count


# ---------------------------------------------------------------------------
# Channel Operations
# ---------------------------------------------------------------------------

def save_channel(
    channel_id: str,
    title: str,
    custom_url: Optional[str] = None,
    avatar_url: Optional[str] = None,
    subscriber_count: int = 0,
    video_count: int = 0,
    view_count: int = 0,
    scopes: Optional[List[str]] = None,
) -> Dict[str, Any]:
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with get_db() as conn:
        conn.execute("UPDATE channels SET is_active = 0;")  # Mark any previous channel inactive
        conn.execute("""
        INSERT INTO channels (
            channel_id, title, custom_url, avatar_url, subscriber_count,
            video_count, view_count, connected_at, last_sync_at, scopes, is_active
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
        ON CONFLICT(channel_id) DO UPDATE SET
            title=excluded.title,
            custom_url=excluded.custom_url,
            avatar_url=excluded.avatar_url,
            subscriber_count=excluded.subscriber_count,
            video_count=excluded.video_count,
            view_count=excluded.view_count,
            last_sync_at=excluded.last_sync_at,
            scopes=excluded.scopes,
            is_active=1;
        """, (
            channel_id, title, custom_url, avatar_url, subscriber_count,
            video_count, view_count, now, now, json.dumps(scopes or [])
        ))
    return get_active_channel()


def get_active_channel() -> Optional[Dict[str, Any]]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM channels WHERE is_active = 1 LIMIT 1;").fetchone()
        if not row:
            return None
        d = dict(row)
        if d.get("scopes"):
            try:
                d["scopes"] = json.loads(d["scopes"])
            except Exception:
                pass
        return d


def disconnect_channel():
    with get_db() as conn:
        conn.execute("UPDATE channels SET is_active = 0;")


# ---------------------------------------------------------------------------
# Clip & Draft Operations
# ---------------------------------------------------------------------------

def get_clip(cid: str) -> Optional[Dict[str, Any]]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM clips WHERE id = ?;", (cid,)).fetchone()
        if not row:
            return None
        d = dict(row)
        if d.get("raw_metadata"):
            try:
                meta = json.loads(d["raw_metadata"])
                meta["id"] = d["id"]
                meta["title"] = d["title"]
                meta["description"] = d["description"]
                meta["status"] = d["status"]
                meta["approved"] = bool(d["approved"])
                meta["star"] = bool(d["star"])
                meta["privacy"] = d["privacy"]
                meta["youtube_id"] = d["youtube_id"]
                meta["youtube_url"] = d["youtube_url"]
                return meta
            except Exception:
                pass
        return d


def list_clips() -> List[Dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM clips ORDER BY created_at DESC;").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("raw_metadata"):
                try:
                    meta = json.loads(d["raw_metadata"])
                    meta["id"] = d["id"]
                    meta["title"] = d["title"]
                    meta["description"] = d["description"]
                    meta["status"] = d["status"]
                    meta["approved"] = bool(d["approved"])
                    meta["star"] = bool(d["star"])
                    meta["privacy"] = d["privacy"]
                    meta["youtube_id"] = d["youtube_id"]
                    meta["youtube_url"] = d["youtube_url"]
                    out.append(meta)
                    continue
                except Exception:
                    pass
            out.append(d)
        return out


def save_draft(
    clip_id: str,
    selected_title: str,
    title_candidates: List[str],
    description: str,
    hashtags: List[str],
    tags: List[str],
    category_id: str = "20",
    thumbnail_path: Optional[str] = None,
    made_for_kids: bool = False,
    synthetic_disclosure: bool = True,
    source_permission_verified: bool = False,
) -> Dict[str, Any]:
    draft_id = f"draft_{clip_id}"
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with get_db() as conn:
        conn.execute("""
        INSERT INTO drafts (
            draft_id, clip_id, title_candidates, selected_title, description,
            hashtags, tags, category_id, thumbnail_path, made_for_kids,
            synthetic_disclosure, source_permission_verified, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(draft_id) DO UPDATE SET
            selected_title=excluded.selected_title,
            title_candidates=excluded.title_candidates,
            description=excluded.description,
            hashtags=excluded.hashtags,
            tags=excluded.tags,
            category_id=excluded.category_id,
            thumbnail_path=excluded.thumbnail_path,
            made_for_kids=excluded.made_for_kids,
            synthetic_disclosure=excluded.synthetic_disclosure,
            source_permission_verified=excluded.source_permission_verified,
            updated_at=excluded.updated_at;
        """, (
            draft_id, clip_id, json.dumps(title_candidates), selected_title, description,
            json.dumps(hashtags), json.dumps(tags), category_id, thumbnail_path,
            1 if made_for_kids else 0, 1 if synthetic_disclosure else 0,
            1 if source_permission_verified else 0, now, now
        ))
    return get_draft(clip_id)


def get_draft(clip_id: str) -> Optional[Dict[str, Any]]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM drafts WHERE clip_id = ?;", (clip_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        for field in ["title_candidates", "hashtags", "tags"]:
            if d.get(field):
                try:
                    d[field] = json.loads(d[field])
                except Exception:
                    pass
        d["made_for_kids"] = bool(d.get("made_for_kids"))
        d["synthetic_disclosure"] = bool(d.get("synthetic_disclosure"))
        d["source_permission_verified"] = bool(d.get("source_permission_verified"))
        return d


# ---------------------------------------------------------------------------
# Upload Job Tracking
# ---------------------------------------------------------------------------

def create_upload_job(clip_id: str) -> str:
    job_id = f"up_{uuid.uuid4().hex[:12]}"
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with get_db() as conn:
        conn.execute("""
        INSERT INTO upload_jobs (job_id, clip_id, status, progress_pct, created_at)
        VALUES (?, ?, 'queued', 0, ?);
        """, (job_id, clip_id, now))
    return job_id


def update_upload_job(
    job_id: str,
    status: Optional[str] = None,
    progress_pct: Optional[int] = None,
    bytes_uploaded: Optional[int] = None,
    total_bytes: Optional[int] = None,
    error_message: Optional[str] = None,
    youtube_id: Optional[str] = None,
):
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    updates = []
    params = []
    if status is not None:
        updates.append("status = ?")
        params.append(status)
        if status == "uploading":
            updates.append("started_at = COALESCE(started_at, ?)")
            params.append(now)
        elif status in ("completed", "failed", "cancelled"):
            updates.append("completed_at = ?")
            params.append(now)
    if progress_pct is not None:
        updates.append("progress_pct = ?")
        params.append(progress_pct)
    if bytes_uploaded is not None:
        updates.append("bytes_uploaded = ?")
        params.append(bytes_uploaded)
    if total_bytes is not None:
        updates.append("total_bytes = ?")
        params.append(total_bytes)
    if error_message is not None:
        updates.append("error_message = ?")
        params.append(error_message)
    if youtube_id is not None:
        updates.append("youtube_id = ?")
        params.append(youtube_id)

    if not updates:
        return

    query = f"UPDATE upload_jobs SET {', '.join(updates)} WHERE job_id = ?;"
    params.append(job_id)
    with get_db() as conn:
        conn.execute(query, params)


def get_upload_jobs(limit: int = 20) -> List[Dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute("""
        SELECT j.*, c.title AS clip_title
        FROM upload_jobs j
        LEFT JOIN clips c ON j.clip_id = c.id
        ORDER BY j.created_at DESC LIMIT ?;
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Scheduling Operations
# ---------------------------------------------------------------------------

def create_schedule(
    clip_id: str,
    publish_at_utc: str,
    publish_at_local: str,
    timezone_name: str = "Asia/Kolkata",
) -> Dict[str, Any]:
    schedule_id = f"sched_{uuid.uuid4().hex[:10]}"
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with get_db() as conn:
        conn.execute("""
        INSERT INTO schedules (schedule_id, clip_id, publish_at_utc, publish_at_local, timezone, status, created_at)
        VALUES (?, ?, ?, ?, ?, 'pending', ?);
        """, (schedule_id, clip_id, publish_at_utc, publish_at_local, timezone_name, now))
        conn.execute("UPDATE clips SET scheduled_at = ?, status = 'scheduled' WHERE id = ?;", (publish_at_utc, clip_id))
    return {
        "schedule_id": schedule_id,
        "clip_id": clip_id,
        "publish_at_utc": publish_at_utc,
        "publish_at_local": publish_at_local,
        "timezone": timezone_name,
        "status": "pending",
    }


def list_schedules() -> List[Dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute("""
        SELECT s.*, c.title AS clip_title, c.duration
        FROM schedules s
        LEFT JOIN clips c ON s.clip_id = c.id
        ORDER BY s.publish_at_utc ASC;
        """).fetchall()
        return [dict(r) for r in rows]


def cancel_schedule(schedule_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT clip_id FROM schedules WHERE schedule_id = ?;", (schedule_id,)).fetchone()
        if row:
            cid = row["clip_id"]
            conn.execute("UPDATE schedules SET status = 'cancelled' WHERE schedule_id = ?;", (schedule_id,))
            conn.execute("UPDATE clips SET scheduled_at = NULL, status = 'approved' WHERE id = ?;", (cid,))


# ---------------------------------------------------------------------------
# Analytics Operations
# ---------------------------------------------------------------------------

def record_analytics_snapshot(
    youtube_id: str,
    views: int = 0,
    likes: int = 0,
    comments: int = 0,
    clip_id: Optional[str] = None,
    estimated_minutes: float = 0.0,
    avg_view_duration_sec: float = 0.0,
    subscribers_gained: int = 0,
    source_type: str = "youtube_api_actual",
    view_count: Optional[int] = None,
    like_count: Optional[int] = None,
    comment_count: Optional[int] = None,
    is_test: int = 0,
) -> Dict[str, Any]:
    snapshot_id = f"snap_{uuid.uuid4().hex[:12]}"
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    v = view_count if view_count is not None else views
    l = like_count if like_count is not None else likes
    c = comment_count if comment_count is not None else comments
    with get_db() as conn:
        conn.execute("""
        INSERT INTO analytics_snapshots (
            snapshot_id, clip_id, youtube_id, views, likes, comments,
            estimated_minutes_watched, average_view_duration_sec,
            subscribers_gained, captured_at, source_type, is_test
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """, (
            snapshot_id, clip_id, youtube_id, v, l, c,
            estimated_minutes, avg_view_duration_sec, subscribers_gained,
            now, source_type, is_test
        ))
    return {
        "snapshot_id": snapshot_id,
        "youtube_id": youtube_id,
        "views": v,
        "likes": l,
        "comments": c,
        "captured_at": now,
        "is_test": is_test
    }


save_analytics_snapshot = record_analytics_snapshot


def get_latest_analytics(clip_id: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_db() as conn:
        if clip_id:
            rows = conn.execute("""
            SELECT * FROM analytics_snapshots
            WHERE clip_id = ? AND is_test = 0 AND youtube_id NOT LIKE '%test%'
            ORDER BY captured_at DESC LIMIT 10;
            """, (clip_id,)).fetchall()
        else:
            rows = conn.execute("""
            SELECT s.*, c.title AS clip_title
            FROM analytics_snapshots s
            LEFT JOIN clips c ON s.clip_id = c.id
            WHERE s.is_test = 0 AND s.youtube_id NOT LIKE '%test%'
            ORDER BY s.captured_at DESC LIMIT 30;
            """).fetchall()
        return [dict(r) for r in rows]


def get_aggregated_analytics() -> Dict[str, Any]:
    with get_db() as conn:
        active_chan = conn.execute("SELECT * FROM channels WHERE is_active = 1 LIMIT 1;").fetchone()
        row = conn.execute("""
        SELECT
            COUNT(DISTINCT youtube_id) AS total_published_videos,
            COALESCE(SUM(views), 0) AS total_views,
            COALESCE(SUM(likes), 0) AS total_likes,
            COALESCE(SUM(comments), 0) AS total_comments
        FROM (
            SELECT youtube_id, MAX(views) as views, MAX(likes) as likes, MAX(comments) as comments
            FROM analytics_snapshots
            WHERE is_test = 0 AND youtube_id NOT LIKE '%test%'
            GROUP BY youtube_id
        );
        """).fetchone()

        has_chan = active_chan is not None
        vids = row["total_published_videos"] if (row and has_chan) else 0

        return {
            "status": "connected" if has_chan else "unconnected",
            "channel_title": active_chan["title"] if has_chan else None,
            "total_published_videos": vids if has_chan else None,
            "total_views": row["total_views"] if (has_chan and row and vids > 0) else None,
            "total_likes": row["total_likes"] if (has_chan and row and vids > 0) else None,
            "total_comments": row["total_comments"] if (has_chan and row and vids > 0) else None,
            "total_watch_minutes": None,  # Clearly None - YouTube Data API v3 does not report watch time!
            "watch_time_status": "unavailable",
            "watch_time_note": "Watch time and average view duration require the YouTube Analytics API (yt-analytics.readonly). YouTube Data API v3 provides views, likes, and comments only.",
            "display_note": "Analytics unavailable until an official YouTube channel is connected." if not has_chan else "Live YouTube Data API v3 channel metrics."
        }


# ---------------------------------------------------------------------------
# Source Footage Permissions
# ---------------------------------------------------------------------------

def save_permission(
    clip_id: str,
    footage_classification: str = "verified_gameplay",
    license_type: str = "fair_use_commentary",
    rights_confirmed: bool = False,
    notes: Optional[str] = None,
    source_file: Optional[str] = None,
    source_hash: Optional[str] = None,
) -> Dict[str, Any]:
    permission_id = f"perm_{clip_id}"
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with get_db() as conn:
        conn.execute("""
        INSERT INTO permissions (
            permission_id, clip_id, source_file, source_hash, footage_classification,
            license_type, rights_confirmed, notes, verified_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(clip_id) DO UPDATE SET
            source_file=COALESCE(excluded.source_file, permissions.source_file),
            source_hash=COALESCE(excluded.source_hash, permissions.source_hash),
            footage_classification=excluded.footage_classification,
            license_type=excluded.license_type,
            rights_confirmed=excluded.rights_confirmed,
            notes=excluded.notes,
            verified_at=excluded.verified_at;
        """, (
            permission_id, clip_id, source_file or "", source_hash or "",
            footage_classification, license_type,
            1 if rights_confirmed else 0, notes or "", now
        ))
    return get_permission(clip_id)


def get_permission(clip_id: str) -> Optional[Dict[str, Any]]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM permissions WHERE clip_id = ?;", (clip_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["rights_confirmed"] = bool(d.get("rights_confirmed"))
        return d


# ---------------------------------------------------------------------------
# Workflow Orchestration Operations (Phase 6 20-Stage Engine)
# ---------------------------------------------------------------------------

def create_workflow_job(
    source_file: str,
    profile_id: str = "auto",
    config_dict: Optional[Dict[str, Any]] = None,
    total_stages: int = 20,
) -> Dict[str, Any]:
    job_id = f"wf_{uuid.uuid4().hex[:12]}"
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    cfg_json = json.dumps(config_dict or {})
    with get_db() as conn:
        conn.execute("""
        INSERT INTO workflow_jobs (
            job_id, source_file, profile_id, status, current_stage,
            progress_pct, total_stages, completed_stages, config_json,
            created_at, updated_at
        ) VALUES (?, ?, ?, 'pending', 'source_validation', 0, ?, 0, ?, ?, ?);
        """, (job_id, source_file, profile_id, total_stages, cfg_json, now, now))
    return get_workflow_job(job_id)


def update_workflow_job(
    job_id: str,
    status: Optional[str] = None,
    current_stage: Optional[str] = None,
    progress_pct: Optional[int] = None,
    completed_stages: Optional[int] = None,
    result_dict: Optional[Dict[str, Any]] = None,
    error_message: Optional[str] = None,
):
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    updates = ["updated_at = ?"]
    params = [now]
    if status is not None:
        updates.append("status = ?")
        params.append(status)
    if current_stage is not None:
        updates.append("current_stage = ?")
        params.append(current_stage)
    if progress_pct is not None:
        updates.append("progress_pct = ?")
        params.append(progress_pct)
    if completed_stages is not None:
        updates.append("completed_stages = ?")
        params.append(completed_stages)
    if result_dict is not None:
        updates.append("result_json = ?")
        params.append(json.dumps(result_dict))
    if error_message is not None:
        updates.append("error_message = ?")
        params.append(error_message)

    query = f"UPDATE workflow_jobs SET {', '.join(updates)} WHERE job_id = ?;"
    params.append(job_id)
    with get_db() as conn:
        conn.execute(query, params)


def get_workflow_job(job_id: str) -> Optional[Dict[str, Any]]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM workflow_jobs WHERE job_id = ?;", (job_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        if d.get("config_json"):
            try:
                d["config"] = json.loads(d["config_json"])
            except Exception:
                d["config"] = {}
        if d.get("result_json"):
            try:
                d["result"] = json.loads(d["result_json"])
            except Exception:
                d["result"] = {}
        d["stages"] = get_workflow_stages(job_id)
        return d


def list_workflow_jobs(limit: int = 30) -> List[Dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM workflow_jobs ORDER BY created_at DESC LIMIT ?;", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("config_json"):
                try:
                    d["config"] = json.loads(d["config_json"])
                except Exception:
                    d["config"] = {}
            if d.get("result_json"):
                try:
                    d["result"] = json.loads(d["result_json"])
                except Exception:
                    d["result"] = {}
            out.append(d)
        return out


def save_workflow_stage(
    job_id: str,
    stage_number: int,
    stage_name: str,
    status: str = "running",
    progress_pct: int = 0,
    checkpoint_data: Optional[Dict[str, Any]] = None,
    duration_sec: float = 0.0,
    error_message: Optional[str] = None,
):
    stage_id = f"{job_id}_s{stage_number:02d}"
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    chk_json = json.dumps(checkpoint_data) if checkpoint_data else None

    with get_db() as conn:
        conn.execute("""
        INSERT INTO workflow_stages (
            stage_id, job_id, stage_number, stage_name, status,
            progress_pct, checkpoint_data, duration_sec, error_message, started_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(stage_id) DO UPDATE SET
            status=excluded.status,
            progress_pct=excluded.progress_pct,
            checkpoint_data=COALESCE(excluded.checkpoint_data, workflow_stages.checkpoint_data),
            duration_sec=excluded.duration_sec,
            error_message=excluded.error_message,
            completed_at=CASE WHEN excluded.status IN ('completed', 'failed', 'skipped') THEN ? ELSE workflow_stages.completed_at END;
        """, (
            stage_id, job_id, stage_number, stage_name, status,
            progress_pct, chk_json, duration_sec, error_message, now, now
        ))


def get_workflow_stages(job_id: str) -> List[Dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute("""
        SELECT * FROM workflow_stages WHERE job_id = ? ORDER BY stage_number ASC;
        """, (job_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("checkpoint_data"):
                try:
                    d["checkpoint"] = json.loads(d["checkpoint_data"])
                except Exception:
                    d["checkpoint"] = {}
            out.append(d)
        return out


# ---------------------------------------------------------------------------
# Production Profiles & Application Settings Operations
# ---------------------------------------------------------------------------

def save_production_profile(
    profile_id: str,
    name: str,
    description: str,
    content_mode: str,
    editing_preset: str,
    voice_id: str,
    caption_preset: str,
    target_duration: float = 30.0,
    min_score: float = 45.0,
    max_overlap_pct: float = 30.0,
    is_built_in: bool = False,
) -> Dict[str, Any]:
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with get_db() as conn:
        conn.execute("""
        INSERT INTO production_profiles (
            profile_id, name, description, content_mode, editing_preset,
            voice_id, caption_preset, target_duration, min_score,
            max_overlap_pct, is_built_in, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(profile_id) DO UPDATE SET
            name=excluded.name,
            description=excluded.description,
            content_mode=excluded.content_mode,
            editing_preset=excluded.editing_preset,
            voice_id=excluded.voice_id,
            caption_preset=excluded.caption_preset,
            target_duration=excluded.target_duration,
            min_score=excluded.min_score,
            max_overlap_pct=excluded.max_overlap_pct,
            updated_at=excluded.updated_at;
        """, (
            profile_id, name, description, content_mode, editing_preset,
            voice_id, caption_preset, target_duration, min_score,
            max_overlap_pct, 1 if is_built_in else 0, now, now
        ))
    return get_production_profile(profile_id)


def get_production_profile(profile_id: str) -> Optional[Dict[str, Any]]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM production_profiles WHERE profile_id = ?;", (profile_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["is_built_in"] = bool(d.get("is_built_in"))
        return d


def list_production_profiles() -> List[Dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM production_profiles ORDER BY is_built_in DESC, name ASC;").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["is_built_in"] = bool(d.get("is_built_in"))
            out.append(d)
        return out


def delete_production_profile(profile_id: str) -> bool:
    with get_db() as conn:
        cur = conn.execute("DELETE FROM production_profiles WHERE profile_id = ? AND is_built_in = 0;", (profile_id,))
        return cur.rowcount > 0


def set_setting(key: str, value: Any):
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    val_str = json.dumps(value) if isinstance(value, (dict, list)) else str(value)
    with get_db() as conn:
        conn.execute("""
        INSERT INTO system_settings (key, value, updated_at) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at;
        """, (key, val_str, now))


def get_setting(key: str, default: Any = None) -> Any:
    with get_db() as conn:
        row = conn.execute("SELECT value FROM system_settings WHERE key = ?;", (key,)).fetchone()
        if not row:
            return default
        raw = row["value"]
        try:
            return json.loads(raw)
        except Exception:
            return raw


def get_all_settings() -> Dict[str, Any]:
    with get_db() as conn:
        rows = conn.execute("SELECT key, value FROM system_settings;").fetchall()
        out = {}
        for r in rows:
            k = r["key"]
            v = r["value"]
            try:
                out[k] = json.loads(v)
            except Exception:
                out[k] = v
        return out


# ---------------------------------------------------------------------------
# Quality Assurance Engine (14-Point Validation Gate)
# ---------------------------------------------------------------------------

def save_qa_report(
    clip_id: str,
    classification: str,
    overall_score: float,
    passed_checks: int,
    total_checks: int,
    checks_dict: Dict[str, Any],
) -> Dict[str, Any]:
    report_id = f"qa_{clip_id}_{uuid.uuid4().hex[:6]}"
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    chk_str = json.dumps(checks_dict)
    with get_db() as conn:
        conn.execute("""
        INSERT INTO qa_reports (
            report_id, clip_id, classification, overall_score,
            passed_checks, total_checks, checks_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """, (
            report_id, clip_id, classification, overall_score,
            passed_checks, total_checks, chk_str, now
        ))
    return {
        "report_id": report_id,
        "clip_id": clip_id,
        "classification": classification,
        "overall_score": overall_score,
        "passed_checks": passed_checks,
        "total_checks": total_checks,
        "checks": checks_dict,
        "created_at": now
    }


def get_latest_qa_report(clip_id: str) -> Optional[Dict[str, Any]]:
    with get_db() as conn:
        row = conn.execute("""
        SELECT * FROM qa_reports WHERE clip_id = ? ORDER BY created_at DESC LIMIT 1;
        """, (clip_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        if d.get("checks_json"):
            try:
                d["checks"] = json.loads(d["checks_json"])
            except Exception:
                d["checks"] = {}
        return d


def record_agent_run(
    run_id: str,
    agent_id: str,
    action: str,
    status: str,
    summary: str = "",
    details: Optional[Dict[str, Any]] = None,
    duration_s: float = 0.0,
    started_at: Optional[float] = None,
    finished_at: Optional[float] = None,
) -> Dict[str, Any]:
    init_db()
    now = time.time()
    st = started_at or now
    fin = finished_at if finished_at is not None else now
    det_str = json.dumps(details or {}, ensure_ascii=False)
    with get_db() as conn:
        conn.execute("""
        INSERT INTO agent_runs (
            run_id, agent_id, action, status, summary, details_json, duration_s, started_at, finished_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(run_id) DO UPDATE SET
            status=excluded.status,
            summary=excluded.summary,
            details_json=excluded.details_json,
            duration_s=excluded.duration_s,
            finished_at=excluded.finished_at;
        """, (run_id, agent_id, action, status, summary[:500], det_str, round(float(duration_s), 3), st, fin))
    return {
        "run_id": run_id,
        "agent_id": agent_id,
        "action": action,
        "status": status,
        "summary": summary,
        "details": details or {},
        "duration_s": round(float(duration_s), 3),
        "started_at": st,
        "finished_at": fin,
    }


def list_agent_runs(agent_id: Optional[str] = None, limit: int = 30) -> List[Dict[str, Any]]:
    init_db()
    with get_db() as conn:
        if agent_id:
            rows = conn.execute(
                "SELECT * FROM agent_runs WHERE agent_id = ? ORDER BY started_at DESC LIMIT ?;",
                (agent_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM agent_runs ORDER BY started_at DESC LIMIT ?;",
                (limit,),
            ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["details"] = json.loads(d.pop("details_json") or "{}")
        except Exception:
            d.pop("details_json", None)
            d["details"] = {}
        out.append(d)
    return out
