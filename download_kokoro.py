"""Download Kokoro-82M ONNX model and voice profiles with progress reporting."""
import os
import sys
import time
import urllib.request
from pathlib import Path

MODELS_DIR = Path("data/models/kokoro")
MODELS_DIR.mkdir(parents=True, exist_ok=True)

FILES = [
    {
        "name": "kokoro-v1.0.onnx",
        "url": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx",
        "expected_min_bytes": 300_000_000,
    },
    {
        "name": "voices-v1.0.bin",
        "url": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
        "expected_min_bytes": 25_000_000,
    },
]

def download_file(url: str, dest_path: Path, expected_min_bytes: int):
    if dest_path.exists() and dest_path.stat().st_size >= expected_min_bytes:
        print(f"[SKIP] {dest_path.name} already exists ({dest_path.stat().st_size / (1024*1024):.1f} MB)")
        return

    tmp_path = dest_path.with_suffix(".tmp")
    print(f"[DOWNLOADING] {dest_path.name} from {url}...")
    t0 = time.time()

    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    )

    with urllib.request.urlopen(req, timeout=60) as resp, open(tmp_path, "wb") as f:
        total_size = int(resp.headers.get("content-length", 0))
        downloaded = 0
        last_log = time.time()
        chunk_size = 1024 * 512  # 512 KB chunks

        while True:
            chunk = resp.read(chunk_size)
            if not chunk:
                break
            f.write(chunk)
            downloaded += len(chunk)
            if time.time() - last_log > 3.0:
                pct = (downloaded / total_size * 100) if total_size else 0
                speed = downloaded / (time.time() - t0) / (1024 * 1024)
                print(f"  {dest_path.name}: {downloaded / (1024*1024):.1f} MB / {total_size / (1024*1024):.1f} MB ({pct:.1f}%) at {speed:.2f} MB/s")
                last_log = time.time()

    if tmp_path.stat().st_size < expected_min_bytes:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError(f"Download incomplete: {tmp_path.stat().st_size} bytes received.")

    tmp_path.replace(dest_path)
    total_time = time.time() - t0
    print(f"[SUCCESS] {dest_path.name} downloaded in {total_time:.1f}s ({dest_path.stat().st_size / (1024*1024):.1f} MB)")

if __name__ == "__main__":
    for item in FILES:
        p = MODELS_DIR / item["name"]
        download_file(item["url"], p, item["expected_min_bytes"])
    print("[ALL COMPLETE] Kokoro-82M model files are ready!")
