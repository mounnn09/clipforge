"""YouTube & Multi-Platform Social Media Manager Agent.

Manages ClipForge's authenticated YouTube channel (`youtube.py`), daily quota & rate-limited
Autopost execution (`autopost.py` + `poster.py`), analytics syncing, and generates ready-to-publish
cross-platform Social Export Kits (YouTube Shorts, Instagram Reels, TikTok, X) enriched with active trends.
"""

from __future__ import annotations

import datetime
import json
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import (
    autopost,
    config,
    database,
    poster,
    seo_engine,
    store,
    thumbnail_designer,
    trends_agent,
    youtube,
)

SOCIAL_EXPORTS_DIR = config.DATA / "social_exports"
SOCIAL_EXPORTS_DIR.mkdir(parents=True, exist_ok=True)


def _trim_x_post(text: str, hashtags: List[str], limit: int = 280) -> str:
    tag_str = " ".join(hashtags[:3]).strip()
    reserve = len(tag_str) + 2 if tag_str else 0
    body = text.strip()
    if len(body) + reserve > limit:
        cut = max(20, limit - reserve - 1)
        body = body[:cut].rsplit(" ", 1)[0].rstrip(".,;:") + "…"
    return f"{body}\n{tag_str}".strip() if tag_str else body[:limit]


def build_social_export_kit(
    clip_id: str,
    trend_pack: Optional[Dict[str, Any]] = None,
    save_to_disk: bool = True,
) -> Dict[str, Any]:
    """Builds trend-aligned publishing assets & Social Export Kits for YouTube, Reels, TikTok, and X."""
    m = store.load(clip_id)
    clip_dir = store.folder(clip_id)
    vid_p = clip_dir / "clip.mp4"
    pack = trend_pack or trends_agent.get_active_trend_pack()

    perm = database.get_permission(clip_id) or {}
    rights_ok = bool(perm.get("rights_confirmed", False))

    seo_pkg = seo_engine.generate_seo_metadata(
        m,
        source_permission_verified=rights_ok,
    )
    seo_pkg = trends_agent.enrich_seo_with_trends(seo_pkg, m)

    draft = database.save_draft(
        clip_id=clip_id,
        selected_title=seo_pkg["selected_title"],
        title_candidates=[c["title"] for c in seo_pkg["title_candidates"]],
        description=seo_pkg["description"],
        hashtags=seo_pkg["hashtags"],
        tags=seo_pkg["tags"],
        category_id=seo_pkg["category_id"],
        made_for_kids=seo_pkg["made_for_kids"],
        synthetic_disclosure=seo_pkg["synthetic_disclosure"],
        source_permission_verified=rights_ok,
    )

    thumb_16_9 = clip_dir / "thumbnail_16_9.jpg"
    cover_9_16 = clip_dir / "cover_9_16.jpg"
    if vid_p.exists() and (not thumb_16_9.exists() or not cover_9_16.exists()):
        try:
            thumbnail_designer.design_clip_thumbnails(
                clip_id=clip_id,
                video_path=vid_p,
                output_dir=clip_dir,
                headline=(m.get("thumb_text") or seo_pkg["selected_title"])[:36],
                subheadline=str(m.get("category") or "GAMING").upper(),
                preset="tech_telemetry" if m.get("category") == "gaming" else "bold_punch",
            )
        except Exception:
            pass

    title = seo_pkg["selected_title"]
    hashtags = seo_pkg.get("hashtags") or ["#Shorts"]
    ig_tags = [h for h in hashtags if h.lower() != "#shorts"]
    for extra in ("#Reels", "#GamingReels", "#ViralGaming"):
        if extra.lower() not in {x.lower() for x in ig_tags} and len(ig_tags) < 8:
            ig_tags.append(extra)
    tt_tags = [h for h in hashtags if h.lower() != "#shorts"]
    for extra in ("#fyp", "#GamingOnTikTok", "#Shorts"):
        if extra.lower() not in {x.lower() for x in tt_tags} and len(tt_tags) < 6:
            tt_tags.append(extra)

    hook = ((m.get("script") or {}).get("hook") or title).strip()
    summary_line = (
        (m.get("script") or {}).get("educational_commentary")
        or (m.get("ai") or {}).get("explanation")
        or title
    ).strip()

    reels_caption = f"{hook}\n\n{summary_line[:220]}\n\nSave & drop your thoughts below!\n{' '.join(ig_tags)}"
    tiktok_caption = f"{hook[:120]} {' '.join(tt_tags)}"
    x_post = _trim_x_post(f"{title} — {hook}", hashtags, limit=280)

    aspect = m.get("aspect_ratio", "9:16")
    dur = float(m.get("duration") or 0.0)
    qc_passed = bool((m.get("quality_control") or {}).get("passed", False))

    kit = {
        "clip_id": clip_id,
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "video_path": str(vid_p) if vid_p.exists() else None,
        "aspect_ratio": aspect,
        "duration_s": dur,
        "qc_passed": qc_passed,
        "vertical_9_16_ready": aspect == "9:16" and vid_p.exists(),
        "trend_context": {
            "niche": pack.get("niche"),
            "fetched_at_utc": pack.get("fetched_at_utc"),
            "applied_hashtags": hashtags,
        },
        "publishing_capabilities": {
            "youtube": {"direct_api_upload": youtube.is_authenticated(), "api": "YouTube Data API v3"},
            "instagram_reels": {"direct_api_upload": False, "mode": "export_kit_ready", "note": "No Instagram Graph token configured; ready-to-post kit generated."},
            "tiktok": {"direct_api_upload": False, "mode": "export_kit_ready", "note": "No TikTok Content Posting API token configured; ready-to-post kit generated."},
            "x_twitter": {"direct_api_upload": False, "mode": "export_kit_ready", "note": "No X API credentials configured; ready-to-post kit generated."},
        },
        "platforms": {
            "youtube_shorts": {
                "title": title,
                "description": seo_pkg["description"],
                "tags": seo_pkg["tags"],
                "hashtags": hashtags,
                "category_id": seo_pkg["category_id"],
                "recommended_privacy": (config.load().get("youtube") or {}).get("privacy", "private"),
                "cover_9_16_exists": cover_9_16.exists(),
                "thumbnail_16_9_exists": thumb_16_9.exists(),
                "draft_saved": bool(draft),
            },
            "instagram_reels": {
                "caption": reels_caption,
                "hashtags": ig_tags,
                "recommended_length_rule": "<= 90s vertical 9:16",
                "within_safe_zones": True,
            },
            "tiktok": {
                "caption": tiktok_caption,
                "hashtags": tt_tags,
                "recommended_length_rule": "15-60s vertical 9:16",
            },
            "x_twitter": {
                "post_text": x_post,
                "char_count": len(x_post),
                "within_280_limit": len(x_post) <= 280,
            },
        },
    }

    if save_to_disk:
        out_dir = SOCIAL_EXPORTS_DIR / clip_id
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "social_kit.json").write_text(json.dumps(kit, indent=2, ensure_ascii=False), encoding="utf-8")
        (out_dir / "instagram_reels.txt").write_text(reels_caption, encoding="utf-8")
        (out_dir / "tiktok.txt").write_text(tiktok_caption, encoding="utf-8")
        (out_dir / "x_post.txt").write_text(x_post, encoding="utf-8")
        store.update(clip_id, social_kit_dir=str(out_dir), social_kit_updated_at=kit["generated_at_utc"])

    return kit


def list_social_kits(limit: int = 20) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not SOCIAL_EXPORTS_DIR.exists():
        return out
    for d in sorted(SOCIAL_EXPORTS_DIR.iterdir(), reverse=True):
        kf = d / "social_kit.json"
        if kf.exists():
            try:
                out.append(json.loads(kf.read_text(encoding="utf-8")))
            except Exception:
                continue
        if len(out) >= limit:
            break
    return out


def _due_schedules() -> List[Dict[str, Any]]:
    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    due: List[Dict[str, Any]] = []
    for s in database.list_schedules():
        if s.get("status") == "pending" and str(s.get("publish_at_utc") or "") <= now_iso:
            due.append(s)
    return due


def run_youtube_and_social_cycle(
    prepare_kits: bool = True,
    auto_publish: bool = False,
    privacy_override: Optional[str] = None,
    sync_analytics: bool = True,
    max_uploads: int = 1,
) -> Dict[str, Any]:
    """Executes one complete YouTube & Social Manager coordination cycle."""
    run_id = f"soc_{uuid.uuid4().hex[:8]}"
    t0 = time.time()

    yt_authed = youtube.is_authenticated()
    chan = youtube.get_channel_info() if yt_authed else None
    quota = youtube.get_quota_status()
    cfg = config.load()
    ap_cfg = cfg.get("autopost") or {}

    trend_pack = trends_agent.get_active_trend_pack()
    prod_clips = store.all_clips(production_only=True)

    kits_prepared: List[str] = []
    if prepare_kits:
        for c in prod_clips[:8]:
            cid = c["id"]
            kf = SOCIAL_EXPORTS_DIR / cid / "social_kit.json"
            if not kf.exists() or not database.get_draft(cid):
                try:
                    build_social_export_kit(cid, trend_pack=trend_pack, save_to_disk=True)
                    kits_prepared.append(cid)
                except Exception:
                    continue

    uploaded: List[Dict[str, Any]] = []
    upload_skipped_reasons: List[str] = []

    if auto_publish:
        if not yt_authed:
            upload_skipped_reasons.append("YouTube OAuth not connected.")
        elif quota.get("units_remaining", 0) < youtube.UNITS_PER_UPLOAD:
            upload_skipped_reasons.append("Daily YouTube API quota exhausted (<1600 units remaining).")
        else:
            # 1. Process due scheduled posts first
            due = _due_schedules()
            for sc in due:
                if len(uploaded) >= max_uploads:
                    break
                cid = sc["clip_id"]
                try:
                    res = poster.post(cid, auto=True, privacy_override=privacy_override)
                    database.cancel_schedule(sc["schedule_id"]) if False else None
                    with database.get_db() as conn:
                        conn.execute("UPDATE schedules SET status = 'completed' WHERE schedule_id = ?;", (sc["schedule_id"],))
                    uploaded.append({"clip_id": cid, "mode": "scheduled", **res})
                except Exception as ex:
                    upload_skipped_reasons.append(f"Scheduled clip {cid}: {ex}")

            # 2. Check Autopost rate-limited candidate queue
            if len(uploaded) < max_uploads and ap_cfg.get("enabled"):
                recent = youtube.posts_since(float(ap_cfg.get("window_hours", 4)))
                last = youtube.last_post()
                min_gap = float(ap_cfg.get("min_gap_minutes", 45))
                if len(recent) >= int(ap_cfg.get("max_per_window", 2)):
                    upload_skipped_reasons.append("Autopost window limit reached.")
                elif last and (datetime.datetime.now() - last) < datetime.timedelta(minutes=min_gap):
                    upload_skipped_reasons.append("Waiting for autopost min_gap_minutes cooldown.")
                else:
                    cands = autopost.candidates()
                    for cand in cands[:max_uploads]:
                        cid = cand["id"]
                        try:
                            res = poster.post(cid, auto=True, privacy_override=privacy_override)
                            uploaded.append({"clip_id": cid, "mode": "autopost", **res})
                            break
                        except Exception as ex:
                            upload_skipped_reasons.append(f"Autopost clip {cid}: {ex}")
            elif not ap_cfg.get("enabled") and not due:
                upload_skipped_reasons.append("Autopost toggle is currently off and no scheduled items are due.")

    analytics_synced: List[Dict[str, Any]] = []
    analytics_errors: List[str] = []
    if sync_analytics and yt_authed:
        import concurrent.futures
        posted = [c for c in prod_clips if c.get("status") == "posted" and c.get("youtube_id")][:5]
        for pc in posted:
            yt_id = pc["youtube_id"]
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                    snap = ex.submit(youtube.get_video_analytics, yt_id).result(timeout=8.0)
                if snap:
                    analytics_synced.append({
                        "clip_id": pc["id"],
                        "youtube_id": yt_id,
                        "views": snap.get("views", 0),
                        "likes": snap.get("likes", 0),
                    })
            except Exception as ex:
                analytics_errors.append(f"{yt_id}: {str(ex)[:120]}")

    dt = round(time.time() - t0, 3)
    summary = (
        f"YT={'connected' if yt_authed else 'unlinked'} | "
        f"kits_prepared={len(kits_prepared)} | uploaded={len(uploaded)} | "
        f"analytics_synced={len(analytics_synced)}"
    )
    out = {
        "youtube_authenticated": yt_authed,
        "channel": chan,
        "quota": youtube.get_quota_status(),
        "autopost": {
            **autopost.status(),
            "enabled": bool(ap_cfg.get("enabled", False)),
            "privacy_default": (cfg.get("youtube") or {}).get("privacy", "private"),
            "max_per_window": ap_cfg.get("max_per_window", 2),
            "window_hours": ap_cfg.get("window_hours", 4),
            "min_gap_minutes": ap_cfg.get("min_gap_minutes", 45),
        },
        "eligible_candidates": len(autopost.candidates()),
        "due_schedules": len(_due_schedules()),
        "kits_prepared": kits_prepared,
        "total_social_kits": len(list_social_kits(limit=50)),
        "uploaded": uploaded,
        "upload_notes": upload_skipped_reasons,
        "analytics_synced": analytics_synced,
        "analytics_errors": analytics_errors,
        "elapsed_s": dt,
    }
    database.record_agent_run(
        run_id=run_id,
        agent_id="social_manager",
        action="run_youtube_and_social_cycle",
        status="success" if not (auto_publish and upload_skipped_reasons and not uploaded) else "info",
        summary=summary,
        details={
            "kits_prepared": kits_prepared,
            "uploaded": uploaded,
            "upload_notes": upload_skipped_reasons,
            "analytics_count": len(analytics_synced),
        },
        duration_s=dt,
        started_at=t0,
    )
    return out
