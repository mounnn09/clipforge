"""Test real video upload and end-to-end pipeline processing."""
import requests, time, sys, json
from pathlib import Path

url = 'http://127.0.0.1:8800/api/upload'
src = Path('data/real_sample/gta6_trailer_official.mp4')

print(f"[1] Uploading real footage: {src} ({src.stat().st_size / (1024*1024):.1f} MB)...")
with open(src, 'rb') as f:
    files = {'file': ('gta6_real_gameplay.mp4', f, 'video/mp4')}
    data = {'mode': 'shorts', 'auto_upload': 'false'}
    r = requests.post(url, files=files, data=data)

print(f"[2] Upload status: {r.status_code}")
res = r.json()
print("    Response:", json.dumps(res, indent=2))
jid = res['job_id']

print(f"[3] Monitoring job {jid}...")
start_t = time.time()
job = {}
while time.time() - start_t < 180:
    st = requests.get('http://127.0.0.1:8800/api/state').json()
    job = next((j for j in st.get('jobs', []) if j['id'] == jid), None)
    if job:
        elapsed = int(time.time() - start_t)
        stage = job.get('stage', '')
        prog = job.get('progress', 0)
        status = job.get('status', '')
        last_log = job.get('log', [''])[-1] if job.get('log') else ''
        print(f"    [{elapsed:3d}s] status={status:<8} stage={stage:<14} {prog:3d}% | {last_log}")
        if status in ('done', 'error', 'cancelled'):
            break
    time.sleep(3)

print()
print("[4] Job Result Summary:")
print("    Status:", job.get('status'))
print("    Clips:", job.get('clips'))
print("    Error:", job.get('error'))
print("    Full Logs:")
for l in job.get('log', []):
    print("      *", l)
