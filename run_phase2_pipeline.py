import time
import requests
from pathlib import Path

SAMPLE_VIDEO = Path("data/real_sample/gta6_trailer_official.mp4")
BASE_URL = "http://127.0.0.1:8800"

print(f"Uploading {SAMPLE_VIDEO.name} ({SAMPLE_VIDEO.stat().st_size / (1024*1024):.1f} MB) with AI Brain...")
with open(SAMPLE_VIDEO, "rb") as f:
    r = requests.post(
        f"{BASE_URL}/api/upload",
        files={"file": (SAMPLE_VIDEO.name, f, "video/mp4")},
        data={
            "mode": "shorts",
            "content_mode": "graphics_analysis",
            "min_seconds": "15",
            "max_seconds": "60",
            "target_seconds": "30",
            "min_score": "45",
            "max_clips": "3"
        },
        timeout=60
    )

if r.status_code != 200:
    print(f"Upload failed: {r.status_code} - {r.text}")
    exit(1)

data = r.json()
job_id = data["job_id"]
print(f"Job queued successfully! Job ID: {job_id}")

last_stage = None
while True:
    time.sleep(3)
    sr = requests.get(f"{BASE_URL}/api/state", timeout=10)
    if sr.status_code != 200:
        continue
    st = sr.json()
    job = next((j for j in st["jobs"] if j["id"] == job_id), None)
    if not job:
        print("Job not found in state list.")
        break
    stage = job.get("stage")
    pct = job.get("progress", 0)
    status = job.get("status")

    if stage != last_stage:
        print(f"[{status.upper()}] Stage: {stage} ({pct}%) - Last log: {job['log'][-1] if job['log'] else ''}")
        last_stage = stage

    if status in ("done", "error", "cancelled"):
        print(f"\nJob finished with status: {status}")
        if status == "error":
            print(f"Error details: {job.get('error')}")
        print(f"Generated clips count: {len(job.get('clips', []))}")
        for cid in job.get("clips", []):
            print(f"  Clip: {cid}")
        break
