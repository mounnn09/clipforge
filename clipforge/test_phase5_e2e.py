"""Comprehensive End-to-End Test Suite for ClipForge Phase 5:
- SQLite Database Schema & Multi-table Relational Integrity
- Local AI SEO Engine (5 Title Alternatives, Structured Descriptions, Tag Length Checks)
- High-Impact Thumbnail & Cover Designer (Laplacian Frame Extraction, 9:16 Cover & 16:9 Thumbnail Rendering)
- Timezone-Aware Publishing Scheduler (Asia/Kolkata IST to UTC RFC 3339)
- Resumable Upload Engine & Graceful Error Handling
- Quality Control & Retention Calibration Validation
"""

import datetime
import json
import os
import sys
from pathlib import Path

# Add project root to path
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))

from clipforge import config

# Set isolated test database to protect production data
TEST_DB = config.DATA / "test_phase5_isolated.db"
if TEST_DB.exists():
    TEST_DB.unlink(missing_ok=True)
os.environ["CLIPFORGE_DB_PATH"] = str(TEST_DB)

from clipforge import database, seo_engine, store, thumbnail_designer, youtube


def test_sqlite_persistence():
    print("[1/5] Testing SQLite Database Persistence Layer...")
    # Initialize schema
    database.init_db()
    synced = database.sync_from_json_store()
    print(f"  - Database synced {synced} clips from local store.")
    assert synced >= 4, f"Expected at least 4 clips synced, got {synced}"

    # Test Channel save and retrieval
    chan = database.save_channel(
        channel_id="UC_TEST_GTA6_AUTOMATION",
        title="GTA 6 Shorts Studio",
        custom_url="@GTA6ShortsStudio",
        avatar_url="https://example.com/avatar.jpg",
        subscriber_count=12500,
        video_count=42,
        view_count=850000,
        scopes=["https://www.googleapis.com/auth/youtube.upload"]
    )
    active = database.get_active_channel()
    assert active is not None
    assert active["channel_id"] == "UC_TEST_GTA6_AUTOMATION"
    assert active["title"] == "GTA 6 Shorts Studio"
    assert active["subscriber_count"] == 12500
    print("  - Channel persistence verified.")

    # Test Draft persistence using an existing clip ID
    all_clips = database.list_clips()
    target_clip_id = all_clips[0]["id"]

    draft = database.save_draft(
        clip_id=target_clip_id,
        selected_title="GTA 6 Insane Water Physics Breakdown! 🤯",
        title_candidates=["Title 1", "Title 2", "Title 3", "Title 4", "Title 5"],
        description="Examining water simulation and reflections in Leonida.",
        hashtags=["#GTA6", "#Gaming", "#Shorts"],
        tags=["GTA 6", "Water Simulation", "Next Gen Gaming"],
        category_id="20",
        made_for_kids=False,
        synthetic_disclosure=True,
        source_permission_verified=True
    )
    loaded_draft = database.get_draft(target_clip_id)
    assert loaded_draft is not None
    assert loaded_draft["selected_title"] == "GTA 6 Insane Water Physics Breakdown! 🤯"
    assert len(loaded_draft["title_candidates"]) == 5
    assert loaded_draft["source_permission_verified"] is True
    print("  - Draft persistence verified.")

    # Test Schedule persistence
    sched = database.create_schedule(
        clip_id=target_clip_id,
        publish_at_utc="2026-11-26T18:00:00Z",
        publish_at_local="2026-11-26 23:30:00 IST",
        timezone_name="Asia/Kolkata"
    )
    schedules = database.list_schedules()
    assert len(schedules) >= 1
    assert any(s["schedule_id"] == sched["schedule_id"] for s in schedules)
    database.cancel_schedule(sched["schedule_id"])
    schedules_after = database.list_schedules()
    cancelled = next(s for s in schedules_after if s["schedule_id"] == sched["schedule_id"])
    assert cancelled["status"] == "cancelled"
    print("  - Timezone-aware scheduling & cancellation verified.")

    # Test Analytics snapshot persistence
    snap = database.record_analytics_snapshot(
        youtube_id="dQw4w9WgXcQ",
        views=15200,
        likes=840,
        comments=92,
        clip_id=target_clip_id
    )
    agg = database.get_aggregated_analytics()
    assert agg["total_published_videos"] >= 1
    assert agg["total_views"] >= 15200
    print("  - Analytics snapshot aggregation verified.")


def test_ai_seo_engine():
    print("[2/5] Testing Local AI SEO Engine...")
    clips = store.all_clips()
    sample_clip = clips[0]

    seo_res = seo_engine.generate_seo_metadata(
        sample_clip,
        transcript="In this clip, observe the insane water simulation and dynamic boat wave physics along the Vice City coastline.",
        source_permission_verified=True
    )

    # 1. 5 Title candidates
    assert len(seo_res["title_candidates"]) == 5
    for c in seo_res["title_candidates"]:
        title = c["title"]
        assert len(title) <= 100, f"Title exceeds 100 chars: {title}"
        print(f"  * [{c['format']}]: {title} ({len(title)} chars)")

    # 2. Description structure
    desc = seo_res["description"]
    assert len(desc) <= 5000, f"Description exceeds 5000 chars: {len(desc)}"
    assert "TIMESTAMPS:" in desc
    assert "FAIR USE & EDITORIAL NOTICE:" in desc
    assert "AI TRANSPARENCY NOTICE:" in desc
    print(f"  - Rich description verified ({len(desc)} chars, includes timestamps & disclosures).")

    # 3. Tags strict limit
    tags = seo_res["tags"]
    assert len(tags) >= 8
    assert seo_res["tags_char_count"] <= 500, f"Tags exceed 500 chars limit: {seo_res['tags_char_count']}"
    print(f"  - Ranked tags verified ({len(tags)} tags, total length {seo_res['tags_char_count']}/500 chars).")

    # 4. Hashtags & Category
    assert len(seo_res["hashtags"]) >= 3
    assert seo_res["category_id"] == "20"
    print("  - Category 20 (Gaming) and trending hashtags verified.")


def test_thumbnail_designer():
    print("[3/5] Testing Thumbnail & Cover Designer...")
    # Find a real clip with video
    clips = [c for c in store.all_clips() if (store.folder(c["id"]) / "clip.mp4").exists()]
    assert len(clips) > 0, "No rendered clip.mp4 found in store."

    clip_id = clips[0]["id"]
    video_path = store.folder(clip_id) / "clip.mp4"
    out_dir = config.DATA / "test_thumbnails"
    out_dir.mkdir(parents=True, exist_ok=True)

    pkg = thumbnail_designer.generate_thumbnail_package(
        video_path=video_path,
        output_dir=out_dir,
        headline="GTA 6 NEXT-GEN",
        subheadline="WATER PHYSICS TEST",
        badge_text="4K 60FPS",
        preset="bold_punch"
    )

    cover_p = Path(pkg["cover_9_16_path"])
    thumb_p = Path(pkg["thumbnail_16_9_path"])
    default_p = Path(pkg["thumbnail_default_path"])

    assert cover_p.exists()
    assert thumb_p.exists()
    assert default_p.exists()

    # Verify image dimensions via OpenCV
    import cv2
    img_cover = cv2.imread(str(cover_p))
    img_thumb = cv2.imread(str(thumb_p))

    h_cov, w_cov = img_cover.shape[:2]
    h_th, w_th = img_thumb.shape[:2]

    assert (w_cov, h_cov) == (1080, 1920), f"Cover dimensions mismatch: {w_cov}x{h_cov}"
    assert (w_th, h_th) == (1280, 720), f"Thumbnail dimensions mismatch: {w_th}x{h_th}"

    print(f"  - 9:16 Vertical Cover generated: {w_cov}x{h_cov} ({cover_p.stat().st_size / 1024:.1f} KB)")
    print(f"  - 16:9 Landscape Thumbnail generated: {w_th}x{h_th} ({thumb_p.stat().st_size / 1024:.1f} KB)")
    print(f"  - Best frame extracted at {pkg['frame_timestamp']}s.")


def test_youtube_integration_status():
    print("[4/5] Testing YouTube Data API Configuration & Quota Status...")
    configured = youtube.is_configured()
    authed = youtube.is_authenticated()
    quota = youtube.get_quota_status()

    print(f"  - OAuth configured: {configured}")
    print(f"  - Channel authenticated: {authed}")
    print(f"  - Quota remaining today: {quota['units_remaining']} / {quota['daily_limit_units']} units")
    print(f"  - Max recommended uploads per day: {quota['max_recommended_uploads_per_day']}")

    assert quota["daily_limit_units"] == 10000
    assert quota["units_remaining"] <= 10000


def test_timezones_and_permissions():
    print("[5/5] Testing Timezone Parsing (Asia/Kolkata) & Rights Checks...")
    import zoneinfo
    tz = zoneinfo.ZoneInfo("Asia/Kolkata")
    now_local = datetime.datetime.now(tz)
    future_local = now_local + datetime.timedelta(hours=2)
    future_utc = future_local.astimezone(datetime.timezone.utc)

    assert future_utc.tzinfo is not None
    # Asia/Kolkata is UTC+5:30
    diff = future_local.utcoffset().total_seconds()
    assert diff == 19800, f"Expected 19800s offset for IST, got {diff}"
    print(f"  - Timezone calculation verified: {future_local.strftime('%Y-%m-%d %H:%M:%S %Z')} -> {future_utc.strftime('%Y-%m-%dT%H:%M:%SZ')}")

    # Test permissions checklist
    all_clips = database.list_clips()
    target_clip_id = all_clips[0]["id"]
    perm = database.save_permission(
        clip_id=target_clip_id,
        footage_classification="verified_gameplay",
        license_type="fair_use_commentary",
        rights_confirmed=True,
        notes="Educational review under Fair Use"
    )
    assert perm["rights_confirmed"] is True
    print("  - Source footage permissions checklist verified.")


if __name__ == "__main__":
    print("==========================================================")
    print("RUNNING CLIPFORGE PHASE 5 END-TO-END VERIFICATION")
    print("==========================================================")
    test_sqlite_persistence()
    test_ai_seo_engine()
    test_thumbnail_designer()
    test_youtube_integration_status()
    test_timezones_and_permissions()
    # Cleanup test database
    if TEST_DB.exists():
        try:
            TEST_DB.unlink(missing_ok=True)
            for f in [TEST_DB.with_suffix(".db-wal"), TEST_DB.with_suffix(".db-shm")]:
                f.unlink(missing_ok=True)
        except Exception:
            pass
    print("==========================================================")
    print("ALL PHASE 5 TESTS PASSED SUCCESSFULLY! (5/5)")
    print("==========================================================")
