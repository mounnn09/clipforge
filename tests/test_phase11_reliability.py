"""Phase 11 Verification Tests: Persistence, Crash Recovery, Cancellation, Health, Limits & API."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient
from clipforge import database, health, job_manager, server


def test_persistent_queue_and_crash_recovery():
    print("[1/5] Testing SQLite persistent queue & crash recovery...")
    with tempfile.TemporaryDirectory() as td:
        os.environ["CLIPFORGE_DB_PATH"] = str(Path(td) / "p11_jobs.db")
        database.init_db()
        try:
            j1 = job_manager.create_job("file", "/tmp/video1.mp4", title="Interrupted Running Job")
            job_manager.update_job_state(j1["id"], status="running", stage="rendering", progress=70, increment_attempt=True)

            # Second job already exhausted retries
            j2 = job_manager.create_job("file", "/tmp/video2.mp4", title="Retry Exhausted Job", max_retries=0)
            job_manager.update_job_state(j2["id"], status="running", stage="vision", progress=30, increment_attempt=True)

            requeued = []
            rec = job_manager.recover_interrupted_jobs(requeue_fn=lambda jid: requeued.append(jid))
            print(f"  Recovery result: {rec}")
            assert j1["id"] in rec["recovered_job_ids"]
            assert j2["id"] in rec["failed_exhausted_ids"]
            assert requeued == [j1["id"]]

            j1_after = job_manager.get_job(j1["id"])
            j2_after = job_manager.get_job(j2["id"])
            assert j1_after["status"] == "queued"
            assert j2_after["status"] == "error"
            assert j2_after["error_detail"]["error_code"].endswith("runtimeerror")
        finally:
            os.environ.pop("CLIPFORGE_DB_PATH", None)


def test_subprocess_job_cancellation():
    print("[2/5] Testing clean job cancellation & tracked subprocess termination...")
    with tempfile.TemporaryDirectory() as td:
        os.environ["CLIPFORGE_DB_PATH"] = str(Path(td) / "p11_cancel.db")
        database.init_db()
        try:
            j = job_manager.create_job("url", "https://youtube.com/watch?v=test_cancel")
            proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            job_manager.register_job_subprocess(j["id"], proc)
            ok = job_manager.cancel_job(j["id"])
            proc.wait(timeout=5)
            j_after = job_manager.get_job(j["id"])
            print(f"  Cancel ok={ok}, proc returncode={proc.returncode}, job status={j_after['status']}")
            assert ok is True
            assert proc.returncode is not None
            assert j_after["status"] == "cancelled"
        finally:
            os.environ.pop("CLIPFORGE_DB_PATH", None)


def test_model_health_limits_and_cleanup():
    print("[3/5] Testing model health, configurable processing limits & cleanup...")
    snap = health.get_full_health_snapshot()
    print(f"  Health status={snap['models']['overall_status']} gpu={snap['system']['gpu']['name']} degraded={snap['models']['degraded_components']}")
    assert snap["models"]["components"]["ffmpeg_nvenc"]["healthy"] is True
    assert snap["models"]["components"]["whisper_cuda"]["healthy"] is True

    # Configurable processing limits
    ok_lim = health.check_processing_limits(duration_sec=120, active_jobs_count=0)
    bad_conc = health.check_processing_limits(active_jobs_count=5, limits={"max_concurrent_jobs": 2})
    bad_dur = health.check_processing_limits(duration_sec=99999, limits={"max_video_duration_sec": 3600})
    assert ok_lim["allowed"] is True
    assert bad_conc["allowed"] is False and bad_dur["allowed"] is False

    cl = health.run_storage_cleanup(max_temp_age_hours=24.0)
    print(f"  Storage cleanup: {cl}")
    assert "reclaimed_mb" in cl


def test_structured_error_format():
    print("[4/5] Testing structured error reporting...")
    err = health.format_structured_error("vision", ValueError("Corrupt stream header"), recoverable=False, hint="Re-encode source")
    print(f"  Structured error: {err}")
    assert err["error_code"] == "vision_valueerror"
    assert err["stage"] == "vision"
    assert err["recoverable"] is False


def test_fastapi_endpoints():
    print("[5/5] Verifying upgraded FastAPI routes via TestClient...")
    with tempfile.TemporaryDirectory() as td:
        os.environ["CLIPFORGE_DB_PATH"] = str(Path(td) / "p11_api.db")
        database.init_db()
        try:
            client = TestClient(server.app)

            r_state = client.get("/api/state")
            assert r_state.status_code == 200

            r_health = client.get("/api/health/full")
            assert r_health.status_code == 200
            assert r_health.json()["models"]["components"]["ffmpeg_nvenc"]["healthy"] is True

            r_cats = client.get("/api/categories")
            assert r_cats.status_code == 200
            assert len(r_cats.json()["categories"]) == 10
            assert len(r_cats.json()["subtitle_presets"]) == 6

            r_meta = client.post("/api/ingest/metadata", json={"url": "https://www.youtube.com/watch?v=GMZzFJsf844", "rights_confirmed": True})
            assert r_meta.status_code == 200
            assert r_meta.json()["cache_hit"] is True

            r_unauth = client.post("/api/ingest/metadata", json={"url": "https://youtube.com/watch?v=x", "rights_confirmed": False})
            assert r_unauth.status_code == 400
            assert r_unauth.json()["detail"]["fallback_to_upload"] is True

            r_fb_no = client.post("/api/feedback", json={"clip_id": "c1", "action": "accept", "consent_given": False})
            assert r_fb_no.status_code == 200 and r_fb_no.json()["saved"] is False

            r_fb_ok = client.post("/api/feedback", json={
                "clip_id": "c1", "action": "accept", "consent_given": True, "rating": 5,
                "preferred_styles": {"preferred_aspect_ratio": "4:5"},
            })
            assert r_fb_ok.status_code == 200 and r_fb_ok.json()["saved"] is True

            r_prefs = client.get("/api/preferences")
            assert r_prefs.status_code == 200 and r_prefs.json()["preferred_aspect_ratio"] == "4:5"

            r_jobs = client.get("/api/jobs/persistent")
            assert r_jobs.status_code == 200
        finally:
            os.environ.pop("CLIPFORGE_DB_PATH", None)


if __name__ == "__main__":
    test_persistent_queue_and_crash_recovery()
    test_subprocess_job_cancellation()
    test_model_health_limits_and_cleanup()
    test_structured_error_format()
    test_fastapi_endpoints()
    print("\nALL PHASE 11 PRODUCTION RELIABILITY TESTS PASSED!")
