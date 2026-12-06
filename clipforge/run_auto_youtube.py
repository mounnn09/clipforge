"""ClipForge Auto Pipeline:
From YouTube Video / Live Stream URL -> AI Highlight Detection -> 9:16 Edit -> Voiceover & Captions -> YouTube Auto-Publish.

Usage:
    python run_auto_youtube.py <YOUTUBE_URL> [--privacy private|public|unlisted] [--no-publish] [--clip-duration 30]
"""

import argparse
import datetime
import json
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path

# Setup logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("clipforge.autopipeline")

# Add clipforge to path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from clipforge import config, database, orchestrator, source_validator, store, youtube


def sanitize_filename(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_\-]+", "_", name)[:40].strip("_")


def download_youtube_source(url: str, is_live_chunk_sec: int = 120) -> Path:
    """Downloads a YouTube video or captures a live stream segment using yt-dlp."""
    uploads_dir = config.DATA / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    log.info(f"Checking YouTube URL metadata: {url}")
    # Probe metadata
    probe_cmd = [
        sys.executable, "-m", "yt_dlp",
        "--skip-download",
        "--print", "%(title)s",
        "--print", "%(is_live)s",
        "--print", "%(duration)s",
        "--no-playlist",
        url
    ]
    r = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=60)
    lines = [line.strip() for line in r.stdout.splitlines() if line.strip()]

    title = lines[0] if lines else "youtube_video"
    is_live = (len(lines) > 1 and lines[1].lower() in ("true", "live"))
    safe_title = sanitize_filename(title)
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

    output_path = uploads_dir / f"{timestamp}_{safe_title}.mp4"

    if is_live:
        log.info(f"Detected live stream. Capturing {is_live_chunk_sec}s window...")
        # Get live stream direct URL
        g_cmd = [
            sys.executable, "-m", "yt_dlp",
            "-g",
            "-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
            "--no-playlist",
            url
        ]
        gr = subprocess.run(g_cmd, capture_output=True, text=True, timeout=60)
        direct_urls = [u.strip() for u in gr.stdout.splitlines() if u.strip()]
        if not direct_urls:
            raise RuntimeError("Could not resolve direct live stream stream URL.")

        ffmpeg_cmd = [
            config.FFMPEG, "-y", "-v", "warning",
            "-i", direct_urls[0],
            *(["-i", direct_urls[1]] if len(direct_urls) > 1 else []),
            "-t", str(is_live_chunk_sec),
            "-c:v", "copy", "-c:a", "aac",
            str(output_path)
        ]
        subprocess.run(ffmpeg_cmd, check=True)
    else:
        log.info(f"Downloading standard YouTube video: {title}...")
        dl_cmd = [
            sys.executable, "-m", "yt_dlp",
            "-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
            "--merge-output-format", "mp4",
            "-o", str(output_path),
            "--no-playlist",
            url
        ]
        res = subprocess.run(dl_cmd, capture_output=True, text=True)
        if res.returncode != 0:
            log.warning(f"yt-dlp primary format failed, falling back to best: {res.stderr}")
            fallback_cmd = [
                sys.executable, "-m", "yt_dlp",
                "-f", "best",
                "--recode-video", "mp4",
                "-o", str(output_path),
                "--no-playlist",
                url
            ]
            subprocess.run(fallback_cmd, check=True)

    if not output_path.exists() or output_path.stat().st_size < 1000:
        raise FileNotFoundError(f"Failed to download video from {url}")

    log.info(f"Successfully downloaded source: {output_path} ({output_path.stat().st_size / (1024*1024):.1f} MB)")
    return output_path


def run_pipeline(
    url: str,
    privacy: str = "private",
    auto_publish: bool = True,
    duration: int = 30,
    live_window: int = 120
) -> dict:
    """Executes the full automated pipeline from URL to published YouTube Short."""
    start_time = time.time()
    log.info("==================================================")
    log.info("  Starting Automated YouTube -> Shorts Pipeline   ")
    log.info("==================================================")

    # 1. Download
    source_path = download_youtube_source(url, is_live_chunk_sec=live_window)

    # 2. Check channel authentication if publishing is requested
    if auto_publish:
        if not youtube.is_authenticated():
            raise RuntimeError("YouTube channel is not authenticated. Authenticate via Publishing Studio first.")
        chan_info = youtube.get_channel_info()
        chan_name = chan_info.get("title") if chan_info else "Connected Channel"
        log.info(f"Target YouTube Channel: {chan_name} (Privacy: {privacy})")

    # 3. Create and execute Orchestrator workflow job
    log.info("Initializing 20-Stage AI Workflow Orchestrator...")
    job = orchestrator.create_orchestration_job(
        source_path=source_path,
        profile_id="auto",
        overrides={
            "gta6_exclusive_mode": True,
            "target_duration": duration,
            "narration_first": True,
            "source_audio_mode": "duck"
        }
    )
    job_id = job["job_id"]
    log.info(f"Workflow Job Created: {job_id}")

    # Run state machine directly
    orchestrator._run_orchestration_thread(job_id)

    # Verify result
    job_status = database.get_workflow_job(job_id) or {}
    if job_status.get("status") in ("failed", "error"):
        err_msg = job_status.get("error_message", "Unknown error in orchestration pipeline.")
        raise RuntimeError(f"Pipeline execution failed: {err_msg}")

    # Match newly produced clip from job result (fallback to newest clip)
    result_clip_id = (job_status.get("result") or {}).get("clip_id")
    if result_clip_id:
        new_clip = store.load(result_clip_id)
    else:
        clips = store.all_clips()
        if not clips:
            raise RuntimeError("No clip was produced by the orchestration pipeline.")
        new_clip = clips[0]
    clip_id = new_clip["id"]
    log.info(f"Generated Clip ID: {clip_id}")
    log.info(f"Title: {new_clip.get('title')}")
    log.info(f"Duration: {new_clip.get('duration', 30):.1f}s")
    log.info(f"QC Status: {new_clip.get('quality_control', {}).get('passed')}")

    out_url = None
    if auto_publish:
        log.info(f"Publishing Short '{new_clip.get('title')}' to YouTube ({privacy})...")
        res = youtube.upload_short(
            clip_id=clip_id,
            title=new_clip.get("title"),
            description=new_clip.get("description"),
            tags=new_clip.get("tags"),
            privacy_status=privacy,
            category_id="20"
        )
        yt_id = res.get("video_id")
        out_url = res.get("youtube_url") or (f"https://youtube.com/shorts/{yt_id}" if yt_id else None)
        log.info("==================================================")
        log.info(f"🎉 SUCCESS! Published YouTube Short: {out_url}")
        log.info(f"Channel: {chan_name} | Video ID: {yt_id}")
        log.info(f"Elapsed Time: {time.time() - start_time:.1f}s")
        log.info("==================================================")
    else:
        log.info(f"Clip rendered and ready in Publishing Studio: {clip_id}")

    return {
        "clip_id": clip_id,
        "title": new_clip.get("title"),
        "duration": new_clip.get("duration"),
        "video_path": str(store.folder(clip_id) / "clip.mp4"),
        "youtube_url": out_url,
        "privacy": privacy
    }


def main():
    parser = argparse.ArgumentParser(description="ClipForge Auto YouTube Pipeline")
    parser.add_argument("url", help="YouTube video or live stream URL")
    parser.add_argument("--privacy", choices=["private", "unlisted", "public"], default="private", help="Upload privacy (default: private)")
    parser.add_argument("--no-publish", action="store_true", help="Do not upload, only generate and edit")
    parser.add_argument("--duration", type=int, default=30, help="Target clip duration in seconds (default: 30)")
    parser.add_argument("--live-window", type=int, default=120, help="Live stream capture duration in seconds (default: 120)")

    args = parser.parse_args()
    try:
        run_pipeline(
            url=args.url,
            privacy=args.privacy,
            auto_publish=not args.no_publish,
            duration=args.duration,
            live_window=args.live_window
        )
    except Exception as e:
        log.error(f"Pipeline error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
