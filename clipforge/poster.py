"""Post one clip: thumbnail & SEO prep -> YouTube upload, with status the UI can poll. One post at a time."""
import threading
from . import config, store, youtube, seo_engine, thumbnail_designer, database

_lock = threading.Lock()


def post(cid, auto=False, privacy_override=None):
    if not _lock.acquire(blocking=False):
        raise RuntimeError("Another upload is in progress")
    try:
        cfg = config.load()
        m = store.load(cid)
        if m.get("status") == "posted":
            raise RuntimeError("Already posted")
        if m.get("archived"):
            raise RuntimeError("Archived test clips are excluded from YouTube publishing")
        store.update(cid, post={"state": "preparing", "pct": 0, "auto": auto})

        draft = database.get_draft(cid)
        if not draft:
            perm = database.get_permission(cid) or {}
            seo_pkg = seo_engine.generate_seo_metadata(
                m,
                source_permission_verified=bool(perm.get("rights_confirmed", False)),
            )
            database.save_draft(
                clip_id=cid,
                selected_title=seo_pkg["selected_title"],
                title_candidates=[c["title"] for c in seo_pkg["title_candidates"]],
                description=seo_pkg["description"],
                hashtags=seo_pkg["hashtags"],
                tags=seo_pkg["tags"],
                category_id=seo_pkg["category_id"],
                made_for_kids=seo_pkg["made_for_kids"],
                synthetic_disclosure=seo_pkg["synthetic_disclosure"],
                source_permission_verified=bool(perm.get("rights_confirmed", False)),
            )

        clip_dir = store.folder(cid)
        thumb_16_9 = clip_dir / "thumbnail_16_9.jpg"
        vid_p = clip_dir / "clip.mp4"
        if not thumb_16_9.exists() and vid_p.exists():
            try:
                thumbnail_designer.design_clip_thumbnails(
                    clip_id=cid,
                    video_path=vid_p,
                    output_dir=clip_dir,
                    headline=(m.get("thumb_text") or m.get("title") or "SHORT BREAKDOWN")[:36],
                    subheadline=str(m.get("category") or "GAMING").upper(),
                    preset="tech_telemetry" if m.get("category") == "gaming" else "bold_punch",
                )
            except Exception:
                pass

        privacy = privacy_override or m.get("privacy") or cfg.get("youtube", {}).get("privacy", "private")
        category_id = str(cfg.get("youtube", {}).get("category_id", "20"))
        made_for_kids = bool(cfg.get("youtube", {}).get("made_for_kids", False))

        store.update(cid, post={"state": "uploading", "pct": 0, "auto": auto})
        res = youtube.upload_short(
            clip_id=cid,
            category_id=category_id,
            privacy_status=privacy,
            made_for_kids=made_for_kids,
            progress_callback=lambda p, _b, _tot: store.update(cid, post={"state": "uploading", "pct": p, "auto": auto}),
        )
        store.update(cid, post={"state": "done", "pct": 100, "auto": auto, "youtube_url": res.get("youtube_url")})
        return res
    except Exception as e:
        store.update(cid, post={"state": "error", "error": str(e)[:300], "pct": 0, "auto": auto})
        raise
    finally:
        _lock.release()


def post_async(cid, auto=False):
    if _lock.locked():
        raise RuntimeError("Another upload is in progress")
    def run():
        try:
            post(cid, auto)
        except Exception as e:
            print("post failed:", e)
    threading.Thread(target=run, daemon=True).start()
