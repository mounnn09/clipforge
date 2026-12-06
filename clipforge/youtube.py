"""ClipForge YouTube Data API v3 Engine.
Handles:
- Official Google OAuth 2.0 Desktop Authentication & Token Management
- Active Channel Profiling (Title, Handle, Avatar, Subscribers, Analytics)
- Resumable Chunked Video Uploads with Exponential Backoff & Cancellation
- Custom Thumbnail Attachment (Desktop/Tablet Player Support)
- Timezone-Aware Scheduled Publishing (RFC 3339 format)
- Quota Management (~1,600 units per upload against 10,000 daily limit)
- Real-Time Live Analytics Synchronization with SQLite
"""

import datetime
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import config, database, store

log = logging.getLogger("clipforge.youtube")

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]

CLIENT_SECRET_FILE = config.SECRETS / "client_secret.json"
TOKEN_FILE = config.SECRETS / "token.json"
QUOTA_FILE = config.DATA / "uploads.json"
DAILY_QUOTA_LIMIT = 10000
UNITS_PER_UPLOAD = 1600


def is_configured() -> bool:
    """Checks whether client_secret.json exists."""
    return CLIENT_SECRET_FILE.exists()


configured = is_configured


def is_authenticated() -> bool:
    """Checks whether a valid or refreshable token exists."""
    if not TOKEN_FILE.exists():
        return False
    try:
        from google.oauth2.credentials import Credentials
        c = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
        return bool(c.valid or (c.refresh_token and c.expired))
    except Exception:
        return False


authed = is_authenticated


def channel_name() -> str:
    """Legacy helper returning channel name or empty string."""
    info = get_channel_info()
    return info.get("title", "") if info else ""


def channel() -> str:
    return channel_name()


def logout():
    disconnect()


def get_credentials():
    """Loads and auto-refreshes OAuth 2.0 user credentials."""
    if not TOKEN_FILE.exists():
        raise FileNotFoundError(
            f"YouTube OAuth token not found at {TOKEN_FILE}. Run authentication flow first."
        )
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            log.info("Refreshing expired YouTube OAuth token...")
            creds.refresh(Request())
            TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
        else:
            raise RuntimeError("OAuth credentials invalid and cannot be refreshed. Re-authenticate.")
    return creds


def get_youtube_client():
    """Builds an authorized YouTube Data API v3 service resource."""
    from googleapiclient.discovery import build
    return build("youtube", "v3", credentials=get_credentials(), cache_discovery=False)


_OAUTH_LOCK = threading.Lock()
_OAUTH_SERVER = None
_ACTIVE_AUTH_URL = None


def _open_browser_url(url: str):
    """Best-effort open URL in default browser on host OS."""
    try:
        import os
        if hasattr(os, "startfile"):
            os.startfile(url)
            return
    except Exception as e:
        log.debug(f"os.startfile failed: {e}")
    try:
        import webbrowser
        webbrowser.open(url, new=1, autoraise=True)
    except Exception as e:
        log.debug(f"webbrowser.open failed: {e}")


def run_oauth_flow(port: int = 8765) -> str:
    """Runs the official desktop OAuth loopback flow and persists credentials.
    Returns the auth_url immediately so callers can launch or display it.
    """
    global _OAUTH_SERVER, _ACTIVE_AUTH_URL

    if not CLIENT_SECRET_FILE.exists():
        raise FileNotFoundError(
            f"Missing OAuth credentials file at {CLIENT_SECRET_FILE}. "
            "Please download Desktop OAuth 2.0 Client credentials from Google Cloud Console."
        )

    with _OAUTH_LOCK:
        if _OAUTH_SERVER is not None and _ACTIVE_AUTH_URL is not None:
            _open_browser_url(_ACTIVE_AUTH_URL)
            return _ACTIVE_AUTH_URL

        from google_auth_oauthlib import flow
        import wsgiref.simple_server

        log.info(f"Starting YouTube OAuth 2.0 desktop authorization flow on port {port}...")
        f = flow.InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET_FILE), SCOPES)
        wsgi_app = flow._RedirectWSGIApp(
            "Authentication successful! You may now close this window and return to ClipForge."
        )

        try:
            local_server = wsgiref.simple_server.make_server(
                "localhost",
                port,
                wsgi_app,
                server_class=flow._ExclusiveWSGIServer,
                handler_class=flow._WSGIRequestHandler,
            )
        except OSError as e:
            log.warning(f"Port {port} busy during make_server: {e}")
            raise RuntimeError(f"Port {port} is busy. Please wait a few seconds and try again.") from e

        _OAUTH_SERVER = local_server
        f.redirect_uri = f"http://localhost:{port}/"
        auth_url, _ = f.authorization_url(prompt="consent", access_type="offline")
        _ACTIVE_AUTH_URL = auth_url

        def _handle_request_thread():
            global _OAUTH_SERVER, _ACTIVE_AUTH_URL
            try:
                local_server.timeout = 300
                local_server.handle_request()
                if hasattr(wsgi_app, "last_request_uri") and wsgi_app.last_request_uri:
                    auth_resp = wsgi_app.last_request_uri.replace("http", "https")
                    f.fetch_token(authorization_response=auth_resp)
                    creds = f.credentials
                    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
                    TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
                    log.info("OAuth credentials successfully authorized and saved.")
                    sync_channel_info()
            except Exception as ex:
                log.error(f"OAuth flow processing error: {ex}")
            finally:
                with _OAUTH_LOCK:
                    try:
                        local_server.server_close()
                    except Exception:
                        pass
                    _OAUTH_SERVER = None
                    _ACTIVE_AUTH_URL = None

        threading.Thread(target=_handle_request_thread, daemon=True).start()
        _open_browser_url(auth_url)
        return auth_url


def sync_channel_info() -> Dict[str, Any]:
    """Fetches full profile information for the authenticated channel and persists to SQLite."""
    yt = get_youtube_client()
    res = yt.channels().list(part="snippet,statistics", mine=True).execute()
    items = res.get("items", [])
    if not items:
        raise RuntimeError("No YouTube channel found associated with this account.")

    item = items[0]
    cid = item.get("id", "")
    snip = item.get("snippet", {})
    stats = item.get("statistics", {})

    title = snip.get("title", "Unknown Channel")
    custom_url = snip.get("customUrl", "")
    thumb_url = snip.get("thumbnails", {}).get("default", {}).get("url", "")
    sub_count = int(stats.get("subscriberCount", 0))
    vid_count = int(stats.get("videoCount", 0))
    view_count = int(stats.get("viewCount", 0))

    channel_data = database.save_channel(
        channel_id=cid,
        title=title,
        custom_url=custom_url,
        avatar_url=thumb_url,
        subscriber_count=sub_count,
        video_count=vid_count,
        view_count=view_count,
        scopes=SCOPES,
    )

    # Legacy fallback file for quick name lookup
    (config.SECRETS / "channel.txt").write_text(title, encoding="utf-8")
    return channel_data


def get_channel_info() -> Optional[Dict[str, Any]]:
    """Returns the cached channel information from SQLite or attempts to sync if authed."""
    active = database.get_active_channel()
    if active:
        return active
    if is_authenticated():
        try:
            return sync_channel_info()
        except Exception as e:
            log.warning(f"Could not sync channel info: {e}")
    return None


def disconnect():
    """Disconnects the channel, revoking stored tokens and marking channel inactive."""
    if TOKEN_FILE.exists():
        TOKEN_FILE.unlink(missing_ok=True)
    legacy_file = config.SECRETS / "channel.txt"
    if legacy_file.exists():
        legacy_file.unlink(missing_ok=True)
    database.disconnect_channel()
    log.info("YouTube channel disconnected and credentials removed.")


def get_quota_status() -> Dict[str, Any]:
    """Calculates estimated remaining API quota for today based on official Google YouTube Data API v3 costs."""
    try:
        times = json.loads(QUOTA_FILE.read_text()).get("times", []) if QUOTA_FILE.exists() else []
    except Exception:
        times = []

    now = datetime.datetime.now()
    cut = now - datetime.timedelta(hours=24)
    recent_uploads = [t for t in (datetime.datetime.fromisoformat(x) for x in times) if t > cut]
    
    uploads_today = len(recent_uploads)
    units_used = uploads_today * UNITS_PER_UPLOAD
    units_remaining = max(0, DAILY_QUOTA_LIMIT - units_used)

    return {
        "uploads_past_24h": uploads_today,
        "units_used": units_used,
        "units_remaining": units_remaining,
        "daily_limit_units": DAILY_QUOTA_LIMIT,
        "max_recommended_uploads_per_day": DAILY_QUOTA_LIMIT // UNITS_PER_UPLOAD,
        "costs_breakdown": {
            "videos.insert (resumable upload)": 1600,
            "thumbnails.set (custom cover)": 50,
            "videos.list (metrics check)": 1,
            "channels.list (identity check)": 1
        },
        "scheduling_rules": "Scheduled publishing requires privacyStatus='private' and a future publishAt timestamp in RFC 3339 UTC format."
    }


def record_upload_timestamp():
    """Records upload timestamp for quota tracking."""
    try:
        times = json.loads(QUOTA_FILE.read_text()).get("times", []) if QUOTA_FILE.exists() else []
    except Exception:
        times = []
    times.append(datetime.datetime.now().isoformat(timespec="seconds"))
    QUOTA_FILE.parent.mkdir(parents=True, exist_ok=True)
    QUOTA_FILE.write_text(json.dumps({"times": times[-200:]}))


def posts_since(hours: float = 4.0) -> List[str]:
    """Returns ISO upload timestamps within the last `hours` hours (for autopost rate limiting)."""
    try:
        times = json.loads(QUOTA_FILE.read_text()).get("times", []) if QUOTA_FILE.exists() else []
    except Exception:
        times = []
    cutoff = datetime.datetime.now() - datetime.timedelta(hours=float(hours))
    recent: List[str] = []
    for t in times:
        try:
            if datetime.datetime.fromisoformat(t) >= cutoff:
                recent.append(t)
        except Exception:
            continue
    return recent


def last_post() -> Optional[datetime.datetime]:
    """Returns the most recent local upload timestamp, if any."""
    try:
        times = json.loads(QUOTA_FILE.read_text()).get("times", []) if QUOTA_FILE.exists() else []
    except Exception:
        times = []
    parsed: List[datetime.datetime] = []
    for t in times:
        try:
            parsed.append(datetime.datetime.fromisoformat(t))
        except Exception:
            continue
    return max(parsed) if parsed else None


def upload_short(
    clip_id: str,
    title: Optional[str] = None,
    description: Optional[str] = None,
    tags: Optional[List[str]] = None,
    category_id: str = "20",
    privacy_status: str = "private",
    publish_at: Optional[str] = None,  # RFC 3339 UTC string
    made_for_kids: bool = False,
    progress_callback: Optional[Callable[[int, int, int], None]] = None,
    job_id: Optional[str] = None
) -> Dict[str, Any]:
    """Performs an official resumable video upload to YouTube with retry backoff and progress tracking.
    
    Arguments:
        clip_id: Identifier of the clip in storage
        title: Video title (max 100 characters)
        description: Video description (max 5000 characters)
        tags: List of tags
        category_id: YouTube numeric category ('20' for Gaming)
        privacy_status: 'private', 'unlisted', or 'public'
        publish_at: Optional RFC 3339 UTC string for scheduled publication (forces privacy='private')
        made_for_kids: Children's privacy flag
        progress_callback: Optional callback receiving (pct, bytes_uploaded, total_bytes)
        job_id: Optional SQLite upload_job tracking ID
    """
    from googleapiclient.http import MediaFileUpload
    from googleapiclient.errors import HttpError

    if not is_authenticated():
        raise RuntimeError("YouTube account not authenticated. Please connect your channel first.")

    clip_dir = store.folder(clip_id)
    video_file = clip_dir / "clip.mp4"
    if not video_file.exists():
        raise FileNotFoundError(f"Clip video file not found at {video_file}")

    total_bytes = video_file.stat().st_size

    # Load draft or store metadata if not explicitly provided
    draft = database.get_draft(clip_id)
    meta = store.load(clip_id)

    final_title = title or (draft and draft.get("selected_title")) or meta.get("title", "GTA 6 Short")
    final_desc = description or (draft and draft.get("description")) or meta.get("description", "")
    final_tags = tags or (draft and draft.get("tags")) or meta.get("tags", [])

    # YouTube strict constraints (YouTube API rejects '<' and '>' in title/description)
    final_title = str(final_title or "GTA 6 Short").replace("<", "").replace(">", "")[:100].strip()
    final_desc = str(final_desc or "").replace("<", "").replace(">", "")[:4950].strip()

    status_dict = {
        "privacyStatus": "private" if publish_at else (privacy_status or "private"),
        "selfDeclaredMadeForKids": made_for_kids
    }
    if publish_at:
        status_dict["publishAt"] = publish_at

    body = {
        "snippet": {
            "title": final_title,
            "description": final_desc,
            "tags": final_tags,
            "categoryId": str(category_id)
        },
        "status": status_dict
    }

    # Initialize or update database upload job
    if not job_id:
        job_id = database.create_upload_job(clip_id)
    database.update_upload_job(job_id, status="uploading", total_bytes=total_bytes, progress_pct=0)

    # Resumable media with 4MB chunk size
    chunk_size = 4 * 1024 * 1024
    media = MediaFileUpload(str(video_file), chunksize=chunk_size, resumable=True)

    yt = get_youtube_client()
    request = yt.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    retries = 0
    max_retries = 5

    log.info(f"Initiating resumable upload for clip {clip_id} ({total_bytes / (1024*1024):.2f} MB)...")

    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                pct = int(status.progress() * 100)
                bytes_done = status.resumable_progress
                database.update_upload_job(job_id, progress_pct=pct, bytes_uploaded=bytes_done)
                if progress_callback:
                    progress_callback(pct, bytes_done, total_bytes)
                log.info(f"Upload progress: {pct}% ({bytes_done}/{total_bytes} bytes)")
        except HttpError as ex:
            if ex.resp.status in [500, 502, 503, 504]:
                retries += 1
                if retries > max_retries:
                    err_msg = f"Upload failed after {max_retries} retries: {ex}"
                    database.update_upload_job(job_id, status="failed", error_message=err_msg)
                    raise RuntimeError(err_msg) from ex
                sleep_sec = 2 ** retries
                log.warning(f"Transient HTTP {ex.resp.status} error during upload. Backing off for {sleep_sec}s...")
                time.sleep(sleep_sec)
            else:
                err_msg = f"Fatal YouTube API Error {ex.resp.status}: {ex}"
                database.update_upload_job(job_id, status="failed", error_message=err_msg)
                raise RuntimeError(err_msg) from ex
        except Exception as ex:
            err_msg = f"Unexpected upload exception: {ex}"
            database.update_upload_job(job_id, status="failed", error_message=err_msg)
            raise

    video_id = response.get("id")
    video_url = f"https://youtu.be/{video_id}"
    log.info(f"Upload succeeded! Video ID: {video_id} ({video_url})")

    # Set custom thumbnail if available (applies to desktop & playlists)
    thumb_err = None
    thumb_file = clip_dir / "thumbnail_16_9.jpg"
    if not thumb_file.exists():
        thumb_file = clip_dir / "thumbnail.jpg"

    if thumb_file.exists():
        try:
            log.info(f"Setting custom thumbnail from {thumb_file.name}...")
            yt.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(str(thumb_file))
            ).execute()
        except Exception as e:
            thumb_err = f"Thumbnail note: {str(e)[:180]} (Channel may require phone verification for custom thumbnails)"
            log.warning(thumb_err)

    # Record quota and update persistent state
    record_upload_timestamp()
    database.update_upload_job(
        job_id,
        status="completed",
        progress_pct=100,
        bytes_uploaded=total_bytes,
        youtube_id=video_id
    )

    store.update(
        clip_id,
        youtube_id=video_id,
        youtube_url=video_url,
        uploaded_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        status="posted",
        privacy=status_dict["privacyStatus"],
        thumb_error=thumb_err
    )

    return {
        "job_id": job_id,
        "clip_id": clip_id,
        "video_id": video_id,
        "youtube_url": video_url,
        "privacy": status_dict["privacyStatus"],
        "publish_at": publish_at,
        "thumbnail_error": thumb_err
    }


def get_video_analytics(youtube_id: str) -> Optional[Dict[str, Any]]:
    """Queries live YouTube video statistics and updates local cache.
    Distinguishes available Data API metrics (views, likes, comments) from unavailable Analytics API metrics.
    """
    if not is_authenticated():
        return None
    try:
        yt = get_youtube_client()
        res = yt.videos().list(id=youtube_id, part="snippet,statistics,status").execute()
        items = res.get("items", [])
        if not items:
            return None
        item = items[0]
        stats = item.get("statistics", {})
        status = item.get("status", {})

        views = int(stats.get("viewCount", 0))
        likes = int(stats.get("likeCount", 0))
        comments = int(stats.get("commentCount", 0))

        # Save verified snapshot to SQLite (is_test=0)
        snapshot = database.save_analytics_snapshot(
            youtube_id=youtube_id,
            view_count=views,
            like_count=likes,
            comment_count=comments,
            is_test=0
        )
        snapshot["privacy_status"] = status.get("privacyStatus")
        snapshot["upload_status"] = status.get("uploadStatus")
        snapshot["watch_time"] = None
        snapshot["watch_time_note"] = "Unavailable: Watch time and average view duration require YouTube Analytics API (yt-analytics.readonly). YouTube Data API v3 provides views, likes, and comments only."
        return snapshot
    except Exception as e:
        log.warning(f"Error fetching analytics for video {youtube_id}: {e}")
        return None


# Backward-compatibility alias
upload = upload_short
