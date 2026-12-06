"""Phase 7 Verification Tests: Fast & Compliant URL Ingestion."""
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clipforge import config, ingestion


def test_url_validation_and_authorization_guard():
    print("[1/5] Testing URL validation, canonical keys, and rights enforcement...")
    assert ingestion.extract_canonical_source_key("https://www.youtube.com/watch?v=GMZzFJsf844&t=12s") == "youtube:GMZzFJsf844"
    assert ingestion.extract_canonical_source_key("https://youtu.be/GMZzFJsf844") == "youtube:GMZzFJsf844"
    assert ingestion.extract_canonical_source_key("https://youtube.com/shorts/abc123XYZ") == "youtube:abc123XYZ"

    # Reject empty, non-HTTP scheme, or missing user authorization
    for bad_url, auth in [("", True), ("ftp://example.com/v.mp4", True), ("https://youtube.com/watch?v=GMZzFJsf844", False)]:
        blocked = False
        try:
            ingestion.validate_url(bad_url, rights_confirmed=auth)
        except ingestion.IngestionError as ie:
            blocked = ie.fallback_to_upload
        assert blocked is True, f"Failed to block unsafe/unauthorized URL ({bad_url}, auth={auth})"


def test_drm_and_private_failure_diagnosis():
    print("[2/5] Testing DRM/auth refusal & direct-upload fallback diagnostics...")
    msg_drm, fb_drm = ingestion.classify_ytdlp_failure("ERROR: This video is DRM protected")
    msg_priv, fb_priv = ingestion.classify_ytdlp_failure("ERROR: Private video. Sign in if you've been granted access")
    assert "never bypass drm" in msg_drm.lower() and fb_drm is True
    assert "direct upload" in msg_priv.lower() and fb_priv is True


def test_cached_youtube_metadata_fast_path():
    print("[3/5] Testing cached metadata-first lookup on existing source GMZzFJsf844...")
    # Local repo contains data/sources/GMZzFJsf844.mp4
    t0 = time.time()
    meta = ingestion.fetch_url_metadata("https://www.youtube.com/watch?v=GMZzFJsf844", rights_confirmed=True)
    dt = time.time() - t0
    print(f"  Cache metadata lookup: {dt*1000:.2f}ms | hit={meta['cache_hit']} | path={meta['file_path']}")
    assert meta["cache_hit"] is True
    assert dt < 2.5

    # Full ingest_url should also return immediately from cache without downloading twice
    events = []
    t1 = time.time()
    res = ingestion.ingest_url(
        "https://www.youtube.com/watch?v=GMZzFJsf844",
        progress_cb=lambda st, p, d: events.append((st, p)),
        on_audio_ready=lambda ap, m: events.append(("audio_ready", ap.name)),
    )
    dt_ingest = time.time() - t1
    print(f"  ingest_url cache return: {dt_ingest*1000:.2f}ms | status={res['status']} | events={events}")
    assert res["cache_hit"] is True
    assert res["status"] == "cached"
    assert ("metadata_ready", 15) in events


def test_upload_dedup_sha256():
    print("[4/5] Testing direct upload & duplicate content SHA-256 detection...")
    src_real = ROOT / "data" / "uploads" / "a7666149_gta6_trailer_official.mp4"
    dup_identical = ROOT / "data" / "uploads" / "41f2a3e7_gta6_real_gameplay.mp4"
    res1 = ingestion.ingest_uploaded_file(src_real, rights_confirmed=True)
    res2 = ingestion.ingest_uploaded_file(dup_identical, rights_confirmed=True)
    print(f"  First hash={res1['content_hash']} status={res1['status']} -> Duplicate hash={res2['content_hash']} dup={res2['duplicate_detected']}")
    assert res1["content_hash"] == res2["content_hash"]
    assert res2["duplicate_detected"] is True


def test_partial_temp_cleanup():
    print("[5/5] Testing abandoned partial/fragment temp cleanup...")
    part_f = config.SOURCES / "_test_stale_download.mp4.part"
    part_f.write_bytes(b"partial-bytes" * 100)
    # Age modification time back 24 hours
    old_t = time.time() - 86400
    import os
    os.utime(part_f, (old_t, old_t))
    rep = ingestion.cleanup_partial_downloads(max_age_hours=12.0)
    print(f"  Cleanup report: {rep}")
    assert rep["removed_files"] >= 1
    assert not part_f.exists()


if __name__ == "__main__":
    test_url_validation_and_authorization_guard()
    test_drm_and_private_failure_diagnosis()
    test_cached_youtube_metadata_fast_path()
    test_upload_dedup_sha256()
    test_partial_temp_cleanup()
    print("\nALL PHASE 7 FAST URL INGESTION TESTS PASSED!")
