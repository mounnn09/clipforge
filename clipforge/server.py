"""ClipForge - web UI + API with Editing Studio and AI Director endpoints.
Run: ./run.bat  then open http://localhost:8800
"""
import asyncio
import json
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import (
    agents_hub,
    ai,
    ai_local,
    audio,
    audio_mixer,
    autopost,
    captions,
    commentary,
    config,
    content_modes,
    database,
    director,
    drive_publisher,
    feedback,
    gaming,
    generate,
    hardware,
    health,
    ingestion,
    job_manager,
    live,
    optimizer,
    orchestrator,
    pipeline,
    poster,
    presets,
    profiles,
    qa_engine,
    quality_control,
    ranking,
    reframing,
    render_advanced,
    scripting,
    seo,
    seo_engine,
    shorts_agent,
    social_agent,
    source_validator,
    store,
    subtitles,
    thumbnail_designer,
    thumbnails,
    trends_agent,
    tts,
    understanding,
    usage,
    vision,
    website_agent,
    youtube,
)

WEB = Path(__file__).parent / "web"
app = FastAPI(title="ClipForge AI")

ALLOWED_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm"}
MAX_UPLOAD_SIZE = 2 * 1024 * 1024 * 1024  # 2 GB limit

VISION_CACHE = config.DATA / "vision_cache"
VISION_CACHE.mkdir(parents=True, exist_ok=True)


class JobIn(BaseModel):
    url: str
    mode: str | None = None
    processing_mode: str | None = "auto"
    content_mode: str | None = "auto"
    editing_preset: str | None = "auto_director"
    auto_upload: bool = False
    min_seconds: float = 10.0
    max_seconds: float = 90.0
    min_score: float = 48.0
    max_clips: int = 3
    aspect_ratio: str = "9:16"
    category: str | None = None
    profanity_filter: bool = False
    subtitle_mode: str | None = "off"
    rights_confirmed: bool = True


class LiveIn(BaseModel):
    url: str
    name: str = ""


class ClipEdit(BaseModel):
    title: str
    description: str
    tags: list[str]


class ScriptIn(BaseModel):
    mode: str = "auto"
    model: str | None = None


class RerankIn(BaseModel):
    weights: dict[str, float]


class PromptIn(BaseModel):
    text: str


class RerenderIn(BaseModel):
    preset_id: str = "auto_director"
    manual_pan_offset: int = 0
    zoom_intensity: float = 1.08
    reframing_mode: str = "smart_tracking"
    hook_text: str | None = None
    codec: str = "h264"
    bitrate: str = "12M"
    fps: int = 30
    subtitle_mode: str = "off"


class TTSPreviewIn(BaseModel):
    voice_id: str = "tech_analyst"
    text: str = "This is a real-time neural speech synthesis test."
    speed: float = 1.0


class NarrationGenerateIn(BaseModel):
    script_mode: str = "graphics_analysis"
    language: str = "en"
    speaker_mode: str = "single"
    voice_id: str = "tech_analyst"
    voice_id_b: str | None = "curious_storyteller"
    speed: float = 1.05
    custom_script: str | None = None
    caption_preset: str = "dynamic_keywords"


class RenderNarratedIn(BaseModel):
    preset_id: str = "auto_director"
    voice_id: str = "tech_analyst"
    voice_id_b: str | None = "curious_storyteller"
    speaker_mode: str = "single"
    script_mode: str = "graphics_analysis"
    language: str = "en"
    custom_script: str | None = None
    caption_preset: str = "dynamic_keywords"
    ducking_ratio: float = 4.0
    narration_vol: float = 1.25
    source_vol: float = 0.85
    reframing_mode: str = "smart_tracking"
    bg_style: str = "blur"
    hook_text: str | None = None
    codec: str = "h264"
    bitrate: str = "12M"
    fps: int = 30
    subtitle_mode: str = "off"


class SeoGenerateIn(BaseModel):
    source_permission_verified: bool = False


class ThumbnailDesignerIn(BaseModel):
    headline: str = "GTA 6 NEXT-GEN"
    subheadline: str | None = "GRAPHICS DEEP DIVE"
    badge_text: str | None = "4K 60FPS"
    preset: str = "bold_punch"
    timestamp: float | None = None


class DraftSaveIn(BaseModel):
    selected_title: str
    title_candidates: list[str] = []
    description: str = ""
    hashtags: list[str] = []
    tags: list[str] = []
    category_id: str = "20"
    thumbnail_path: str | None = None
    made_for_kids: bool = False
    synthetic_disclosure: bool = True
    source_permission_verified: bool = False


class PublishIn(BaseModel):
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    category_id: str = "20"
    privacy_status: str = "private"
    publish_at: str | None = None
    made_for_kids: bool = False


class ScheduleIn(BaseModel):
    publish_at_local: str = "auto"  # e.g. "2026-11-26T18:00" or "auto"
    timezone: str = "Asia/Kolkata"
    upload_immediately: bool = True


class PermissionIn(BaseModel):
    footage_classification: str = "verified_gameplay"
    license_type: str = "fair_use_commentary"
    rights_confirmed: bool = False
    notes: str | None = None


class WorkflowJobCreateIn(BaseModel):
    source_video: str
    profile_id: str = "auto"
    content_mode: str = "auto"
    editing_preset: str = "auto_director"
    voice_id: str = "tech_analyst"
    voice_id_b: str | None = "curious_storyteller"
    speaker_mode: str = "single"
    language: str = "en"
    caption_preset: str = "dynamic_keywords"
    max_shorts: int = 1
    duration_target: float = 30.0
    reframing_mode: str = "smart_tracking"
    bg_style: str = "blur"
    rights_confirmed: bool = False
    license_type: str = "fair_use_commentary"


class ProfileIn(BaseModel):
    profile_id: str
    name: str
    description: str = ""
    content_mode: str = "auto"
    editing_preset: str = "auto_director"
    voice_id: str = "tech_analyst"
    caption_preset: str = "dynamic_keywords"
    target_duration: float = 30.0
    min_score: float = 45.0
    max_overlap_pct: float = 30.0


class ProfileImportIn(BaseModel):
    json_data: str


class SettingsUpdateIn(BaseModel):
    settings: dict[str, Any]


class AgentRunIn(BaseModel):
    action: str = "run"
    params: dict[str, Any] = {}


class AgentsConfigIn(BaseModel):
    autonomous_cycle_enabled: bool | None = None
    cycle_interval_sec: int | None = None
    trend_refresh_hours: float | None = None
    default_niche: str | None = None
    default_geo: str | None = None
    auto_prepare_social_kits: bool | None = None
    auto_publish_when_autopost_on: bool | None = None
    autopost_enabled: bool | None = None
    youtube_privacy: str | None = None


class TrendRefreshIn(BaseModel):
    niche: str = "gaming"
    geo: str = "IN"
    custom_queries: list[str] | None = None
    include_llm: bool = True


class AgentsCycleIn(BaseModel):
    auto_publish: bool | None = None
    rerender_failed_qc: bool = False


@app.on_event("startup")
def _start():
    try:
        database.init_db()
        store.archive_gta5_test_clips()
        database.sync_from_json_store()
        profiles.init_built_in_profiles()
    except Exception as e:
        print(f"Database init warning: {e}")
    pipeline.start()
    live.start()
    autopost.start()
    agents_hub.start_scheduler()


@app.get("/")
def index():
    resp = FileResponse(WEB / "index.html")
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


@app.get("/YOUTUBE_SETUP.md")
def youtube_setup_doc():
    doc = config.ROOT / "YOUTUBE_SETUP.md"
    if not doc.exists():
        raise HTTPException(404, "YOUTUBE_SETUP.md not found")
    return FileResponse(doc, media_type="text/markdown; charset=utf-8")


def _serialize_jobs_for_ui(limit: int = 30):
    persisted = job_manager.list_jobs(limit=limit)
    seen = {j["id"] for j in persisted}
    out = [{k: v for k, v in j.items() if k != "opts" and not k.startswith("_")} for j in persisted]
    for j in reversed(list(pipeline.JOBS.values())[-limit:]):
        if j.get("id") and j["id"] not in seen:
            out.append({k: v for k, v in j.items() if k != "opts" and not k.startswith("_")})
    return out[:limit]


@app.get("/api/state")
def state():
    cfg = config.load()
    hw = ai_local.detect_hardware()
    return {
        "content_category": cfg.get("content_category", "GTA 6"),
        "gta6_exclusive_mode": cfg.get("gta6_exclusive_mode", True),
        "jobs": _serialize_jobs_for_ui(30),
        "live": [{**s, "state": live.status().get(s["url"], "idle")} for s in cfg["live"].get("streams", [])],
        "clips": store.all_clips(),
        "youtube": {
            "configured": youtube.configured(),
            "authed": youtube.authed(),
            "channel": youtube.channel_name(),
            "privacy": cfg["youtube"]["privacy"],
        },
        "autopost": {
            **autopost.status(),
            "enabled": cfg["autopost"]["enabled"],
            "max": cfg["autopost"]["max_per_window"],
            "hours": cfg["autopost"]["window_hours"],
        },
        "keys": {"gemini": False, "local_mode": True},
        "budget": usage.summary(),
        "hardware": hw,
        "content_modes": content_modes.list_content_modes(),
        "editing_presets": presets.list_presets(),
        "local_ai_mode": True,
        "mode": cfg["clip"]["mode"],
        "folder": str(config.clips_dir()),
    }


@app.get("/api/ai/status")
def get_ai_status():
    return {
        "mode": ai_local.get_processing_mode(),
        "ollama_available": ai_local.is_ollama_available(),
        "hardware": ai_local.detect_hardware(),
        "vram": ai_local.get_vram_telemetry(),
        "models": ai_local.list_local_models()
    }


class ModeUpdateIn(BaseModel):
    mode: str


@app.post("/api/ai/mode")
def set_ai_mode(b: ModeUpdateIn):
    try:
        new_mode = ai_local.set_processing_mode(b.mode)
        return {"status": "ok", "mode": new_mode}
    except ValueError as ex:
        raise HTTPException(400, str(ex))


@app.get("/api/ai/hardware")
def get_hardware():
    return ai_local.detect_hardware()


@app.get("/api/ai/models")
def get_models():
    return {
        "hardware": ai_local.detect_hardware(),
        "catalog": ai_local.list_local_models(),
    }


@app.get("/api/ai/modes")
def get_modes():
    return content_modes.list_content_modes()


@app.get("/api/editing/presets")
def get_presets():
    return presets.list_presets()


@app.get("/api/clips/{cid}/plan")
def get_plan(cid: str):
    m = store.load(cid)
    plan = m.get("editing_plan")
    if not plan:
        # Generate on-demand
        source_file = Path(m.get("source_file", ""))
        v_dir = config.DATA / "vision_cache" / source_file.stem
        manifest = v_dir / "vision_analysis.json"
        scenes = []
        if manifest.exists():
            try:
                scenes = json.loads(manifest.read_text()).get("scenes", [])
            except Exception:
                pass
        plan = director.create_editing_plan(
            source_file,
            m["start"],
            m["end"],
            scenes,
            script_data=m.get("script"),
            preset_id=m.get("ai", {}).get("editing_preset", "auto_director"),
        )
        m["editing_plan"] = plan
        store.save(cid, m)
    return plan


@app.post("/api/clips/{cid}/rerender")
def rerender_clip(cid: str, b: RerenderIn):
    m = store.load(cid)
    source_file = Path(m.get("source_file", ""))
    if not source_file.exists():
        raise HTTPException(404, f"Source video not found: {source_file}")

    v_dir = config.DATA / "vision_cache" / source_file.stem
    manifest = v_dir / "vision_analysis.json"
    scenes = []
    if manifest.exists():
        try:
            scenes = json.loads(manifest.read_text()).get("scenes", [])
        except Exception:
            pass

    # Assemble plan with user overrides
    edit_plan = director.create_editing_plan(
        video_path=source_file,
        clip_start=m["start"],
        clip_end=m["end"],
        scenes=scenes,
        script_data=m,
        preset_id=b.preset_id,
        manual_overrides={
            "manual_pan_offset": b.manual_pan_offset,
            "zoom_intensity": b.zoom_intensity,
            "reframing_mode": b.reframing_mode,
            "hook_text": b.hook_text,
            "subtitle_mode": b.subtitle_mode,
        },
    )

    # Refresh segments from cached/platform transcript when available (fixes stale Whisper gibberish)
    segs = m.get("segments") or []
    has_platform_tr = bool(audio.load_platform_transcript(source_file))
    stale_tr = "hohohoho" in str(m.get("transcript") or "").lower()
    if has_platform_tr or not segs or stale_tr:
        try:
            fresh_segs = audio.transcribe_window(source_file, float(m["start"]), float(m["end"]))
            if fresh_segs:
                segs = fresh_segs
                m["segments"] = fresh_segs
                m["transcript"] = " ".join(str(s.get("text") or "").strip() for s in fresh_segs).strip()
        except Exception:
            pass

    out_folder = store.folder(cid)
    out_video = out_folder / "clip.mp4"

    # Execute NVENC Render
    render_advanced.render_short_advanced(
        source_path=source_file,
        editing_plan=edit_plan,
        out_path=out_video,
        segments=segs,
        codec=b.codec,
        bitrate=b.bitrate,
        fps=b.fps,
    )

    # Post-render Quality Control
    qc_res = quality_control.verify_rendered_short(out_video, expected_duration=m["duration"])

    # Update metadata
    m["editing_plan"] = edit_plan
    m["quality_control"] = qc_res
    m["subtitle_mode"] = b.subtitle_mode
    m["ai"] = m.get("ai") or {}
    m["ai"]["editing_preset"] = edit_plan["preset_name"]
    store.save(cid, m)

    return {
        "status": "success",
        "clip_id": cid,
        "preset": edit_plan["preset_name"],
        "qc": qc_res,
    }


@app.post("/api/clips/{cid}/qc")
def run_qc(cid: str):
    m = store.load(cid)
    clip_video = store.folder(cid) / "clip.mp4"
    qc_res = quality_control.verify_rendered_short(clip_video, expected_duration=m["duration"])
    m["quality_control"] = qc_res
    store.save(cid, m)
    return qc_res


@app.post("/api/ai/analyze")
def direct_analyze(path_str: str = Form(...), content_mode: str = Form("auto")):
    p = Path(path_str)
    if not p.exists():
        raise HTTPException(404, f"Video file not found: {path_str}")
    v_res = vision.analyze_video_vision(p)
    return {
        "file": str(p),
        "duration": v_res["duration"],
        "scenes_count": len(v_res["scenes"]),
        "classification": v_res["classification"],
        "scenes": v_res["scenes"][:15],
        "content_mode": content_mode,
    }


@app.post("/api/jobs")
def add_job(b: JobIn):
    try:
        return pipeline.new_job(
            "url",
            b.url.strip(),
            mode=b.mode,
            processing_mode=b.processing_mode or "auto",
            content_mode=b.content_mode or "auto",
            editing_preset=b.editing_preset or "auto_director",
            auto_upload=b.auto_upload,
            min_seconds=b.min_seconds,
            max_seconds=b.max_seconds,
            min_score=b.min_score,
            max_per_source=b.max_clips,
            aspect_ratio=b.aspect_ratio or "9:16",
            category=b.category,
            profanity_filter=b.profanity_filter,
            subtitle_mode=b.subtitle_mode or "off",
            rights_confirmed=b.rights_confirmed,
        )["id"]
    except RuntimeError as re:
        raise HTTPException(429, str(re))


@app.post("/api/upload")
def upload_local_video(
    file: UploadFile = File(...),
    mode: str = Form("shorts"),
    processing_mode: str = Form("auto"),
    content_mode: str = Form("auto"),
    editing_preset: str = Form("auto_director"),
    auto_upload: bool = Form(False),
    min_seconds: float = Form(15.0),
    max_seconds: float = Form(60.0),
    target_seconds: float = Form(30.0),
    min_score: float = Form(45.0),
    max_clips: int = Form(3),
):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(400, f"Unsupported file type: {ext}. Supported: {', '.join(sorted(ALLOWED_EXTENSIONS))}")

    raw_name = Path(file.filename or "video").stem
    safe_name = re.sub(r"[^a-zA-Z0-9_\-\.]+", "_", raw_name)[:60] or "video"
    dest_filename = f"{uuid.uuid4().hex[:8]}_{safe_name}{ext}"
    dest_path = config.UPLOADS / dest_filename

    try:
        with dest_path.open("wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
    except Exception as e:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(500, f"Failed to save upload: {e}")
    finally:
        file.file.close()

    size = dest_path.stat().st_size
    if size > MAX_UPLOAD_SIZE:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(413, "Uploaded video exceeds the 2 GB maximum size limit")
    if size < 1000:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(400, "Uploaded file is too small or empty")

    # Validate video stream via ffprobe
    try:
        r = subprocess.run([
            "ffprobe", "-v", "error", "-show_entries", "format=duration,size:stream=codec_type,width,height",
            "-of", "json", str(dest_path)
        ], capture_output=True, text=True, timeout=15)
        probe_data = json.loads(r.stdout)
        has_video = any(s.get("codec_type") == "video" for s in probe_data.get("streams", []))
        if not has_video:
            dest_path.unlink(missing_ok=True)
            raise HTTPException(400, "Uploaded file does not contain a valid video stream")
    except Exception as e:
        dest_path.unlink(missing_ok=True)
        if isinstance(e, HTTPException):
            raise
        raise HTTPException(400, f"Video verification failed: {e}")

    job = pipeline.new_job(
        "file",
        str(dest_path),
        title=safe_name.replace("_", " "),
        channel="Local Upload",
        mode=mode,
        processing_mode=processing_mode,
        content_mode=content_mode,
        editing_preset=editing_preset,
        auto_upload=auto_upload,
        min_seconds=min_seconds,
        max_seconds=max_seconds,
        target_seconds=target_seconds,
        min_score=min_score,
        max_per_source=max_clips,
    )
    return {
        "job_id": job["id"],
        "filename": dest_filename,
        "title": job.get("title"),
        "size_mb": round(size / (1024 * 1024), 2),
        "content_mode": content_mode,
        "editing_preset": editing_preset,
    }


@app.post("/api/jobs/{jid}/cancel")
def cancel_job(jid: str):
    res = pipeline.cancel_job(jid)
    if not res:
        raise HTTPException(404, "Job not found or already completed")
    return "cancelled"


@app.post("/api/jobs/{jid}/retry")
def retry_job(jid: str):
    new_j = pipeline.retry_job(jid)
    if not new_j:
        raise HTTPException(404, "Job not found")
    return {"job_id": new_j["id"], "status": new_j["status"]}


@app.post("/api/jobs/{jid}/resume")
def resume_job(jid: str):
    resumed = pipeline.resume_job(jid)
    if not resumed:
        raise HTTPException(404, "Job not found")
    return {"job_id": resumed["id"], "status": resumed["status"], "stage": resumed["stage"]}


@app.post("/api/live")
def add_live(b: LiveIn):
    cfg = config.load()
    cfg["live"].setdefault("streams", []).append({"url": b.url.strip(), "name": b.name, "enabled": True})
    config.save(cfg)
    return "ok"


@app.post("/api/live/agent")
def live_agent(url: str, enabled: bool):
    cfg = config.load()
    for s in cfg["live"].get("streams", []):
        if s["url"] == url:
            s["star_agent"] = enabled
    config.save(cfg)
    return "ok"


@app.get("/api/usage")
def get_usage():
    return usage.summary()


@app.delete("/api/live")
def del_live(url: str):
    cfg = config.load()
    cfg["live"]["streams"] = [s for s in cfg["live"].get("streams", []) if s["url"] != url]
    config.save(cfg)
    return "ok"


@app.post("/api/settings/{key}")
def setting(key: str, value: str):
    cfg = config.load()
    if key == "mode" and value in ("shorts", "landscape"):
        cfg["clip"]["mode"] = value
    elif key == "privacy" and value in ("private", "unlisted", "public"):
        cfg["youtube"]["privacy"] = value
    elif key == "auto_upload":
        cfg["youtube"]["auto_upload"] = value == "true"
    else:
        raise HTTPException(400)
    config.save(cfg)
    return "ok"


@app.put("/api/clips/{cid}")
def edit(cid: str, b: ClipEdit):
    m = store.load(cid)
    m.update(title=b.title[:100], description=b.description, tags=b.tags)
    store.save(cid, m)
    return m


@app.post("/api/clips/{cid}/script")
def regen_script(cid: str, b: ScriptIn):
    m = store.load(cid)
    source_file = Path(m.get("source_file", ""))
    v_dir = config.DATA / "vision_cache" / source_file.stem
    manifest = v_dir / "vision_analysis.json"
    scenes = []
    if manifest.exists():
        try:
            scenes = json.loads(manifest.read_text()).get("scenes", [])
        except Exception:
            pass

    script_data = commentary.build_commentary_script(
        m,
        scenes,
        audio_data={"segments": []},
        mode_id=b.mode,
        llm_model=b.model,
    )
    m["script"] = script_data["script"]
    m["title"] = script_data["title"]
    m["description"] = script_data["full_voiceover_text"]
    m["fact_checks"] = script_data["fact_checks"]
    m["ai_content_mode"] = b.mode
    store.save(cid, m)
    return m


@app.post("/api/clips/{cid}/rerank")
def rerank_clip(cid: str, b: RerankIn):
    m = store.load(cid)
    source_file = Path(m.get("source_file", ""))
    v_dir = config.DATA / "vision_cache" / source_file.stem
    manifest = v_dir / "vision_analysis.json"
    scenes = []
    if manifest.exists():
        try:
            scenes = json.loads(manifest.read_text()).get("scenes", [])
        except Exception:
            pass

    score_res = ranking.score_candidate_window(
        m["start"],
        m["end"],
        scenes,
        audio_data={"segments": []},
        weights=b.weights,
    )
    m["score"] = score_res["score"]
    m["ai"] = m.get("ai") or {}
    m["ai"]["score"] = score_res["score"]
    m["ai"]["score_breakdown"] = score_res["breakdown"]
    m["ai"]["explanation"] = score_res["explanation"]
    store.save(cid, m)
    return m


@app.post("/api/clips/{cid}/seo")
def generate_seo(cid: str, b: SeoGenerateIn = None):
    m = store.load(cid)
    scenes = []
    src_file = Path(m.get("source_file", ""))
    if src_file.exists():
        v_dir = config.DATA / "vision_cache" / src_file.stem
        manifest = v_dir / "vision_analysis.json"
        if manifest.exists():
            try:
                scenes = json.loads(manifest.read_text()).get("scenes", [])
            except Exception:
                pass
    perm_verified = b.source_permission_verified if b else False
    seo_pkg = seo_engine.generate_seo_metadata(m, scenes=scenes, source_permission_verified=perm_verified)
    draft = database.save_draft(
        clip_id=cid,
        selected_title=seo_pkg["selected_title"],
        title_candidates=[c["title"] for c in seo_pkg["title_candidates"]],
        description=seo_pkg["description"],
        hashtags=seo_pkg["hashtags"],
        tags=seo_pkg["tags"],
        category_id=seo_pkg["category_id"],
        made_for_kids=seo_pkg["made_for_kids"],
        synthetic_disclosure=seo_pkg["synthetic_disclosure"],
        source_permission_verified=perm_verified,
    )
    return {
        "clip_id": cid,
        "seo": seo_pkg,
        "draft": draft,
    }


@app.get("/api/clips/{cid}/draft")
def get_clip_draft(cid: str):
    draft = database.get_draft(cid)
    if draft:
        return draft
    m = store.load(cid)
    return {
        "clip_id": cid,
        "selected_title": m.get("title", "GTA 6 Short"),
        "title_candidates": [m.get("title", "GTA 6 Short")],
        "description": m.get("description", ""),
        "hashtags": ["#GTA6", "#Gaming", "#Shorts"],
        "tags": m.get("tags", ["GTA 6", "Gaming"]),
        "category_id": "20",
        "thumbnail_path": str(store.folder(cid) / "thumbnail_16_9.jpg"),
        "made_for_kids": False,
        "synthetic_disclosure": True,
        "source_permission_verified": False,
    }


@app.post("/api/clips/{cid}/draft")
def save_clip_draft(cid: str, b: DraftSaveIn):
    draft = database.save_draft(
        clip_id=cid,
        selected_title=b.selected_title,
        title_candidates=b.title_candidates,
        description=b.description,
        hashtags=b.hashtags,
        tags=b.tags,
        category_id=b.category_id,
        thumbnail_path=b.thumbnail_path,
        made_for_kids=b.made_for_kids,
        synthetic_disclosure=b.synthetic_disclosure,
        source_permission_verified=b.source_permission_verified,
    )
    store.update(cid, title=b.selected_title[:100], description=b.description, tags=b.tags)
    return draft


@app.post("/api/clips/{cid}/thumbnail_designer")
def design_thumbnail(cid: str, b: ThumbnailDesignerIn):
    folder = store.folder(cid)
    video_path = folder / "clip.mp4"
    if not video_path.exists():
        raise HTTPException(404, f"Rendered clip not found at {video_path}")
    res = thumbnail_designer.generate_thumbnail_package(
        video_path=video_path,
        output_dir=folder,
        headline=b.headline,
        subheadline=b.subheadline,
        badge_text=b.badge_text,
        preset=b.preset,
        timestamp=b.timestamp,
    )
    t_now = int(time.time())
    res["cover_9_16_url"] = f"/media/{cid}/cover_9_16.jpg?v={t_now}"
    res["thumbnail_16_9_url"] = f"/media/{cid}/thumbnail_16_9.jpg?v={t_now}"
    res["thumbnail_default_url"] = f"/media/{cid}/thumbnail.jpg?v={t_now}"
    return res


@app.post("/api/clips/{cid}/upload")
def upload(cid: str):
    if not youtube.authed():
        raise HTTPException(400, "Connect YouTube first (external YouTube OAuth required)")
    try:
        poster.post_async(cid)
    except Exception as e:
        raise HTTPException(409, str(e))
    return "started"


@app.post("/api/clips/{cid}/generate")
def gen(cid: str):
    try:
        return generate.generate_all(cid)
    except Exception as e:
        raise HTTPException(500, str(e))


class ThumbIn(BaseModel):
    prompt: str | None = None


@app.post("/api/clips/{cid}/thumbnail")
def thumb(cid: str, b: ThumbIn | None = None):
    try:
        return {"by": thumbnails.make(cid, (b.prompt.strip() or None) if b and b.prompt else None)}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/prompts/thumbnail_director")
def get_director():
    mine = config.DATA / "prompts" / "thumbnail_director.md"
    return {"text": config.prompt("thumbnail_director"), "custom": mine.exists(), "has_placeholder": True}


@app.put("/api/prompts/thumbnail_director")
def put_director(b: PromptIn):
    if "{format_spec}" not in b.text:
        raise HTTPException(400, "Keep the {format_spec} placeholder - it is replaced by the portrait/landscape rules")
    (config.DATA / "prompts" / "thumbnail_director.md").write_text(b.text)
    return "saved"


@app.delete("/api/prompts/thumbnail_director")
def reset_director():
    (config.DATA / "prompts" / "thumbnail_director.md").unlink(missing_ok=True)
    return {"text": config.prompt("thumbnail_director")}


@app.post("/api/clips/{cid}/star")
def star(cid: str, value: bool = True):
    return store.update(cid, star=value, starred_by="user" if value else None)


@app.post("/api/clips/{cid}/approve")
def approve(cid: str, value: bool = True):
    return store.update(cid, approved=value, status="approved" if value else "new")


@app.post("/api/clips/{cid}/reject")
def reject(cid: str):
    return store.update(cid, approved=False, status="rejected")


@app.post("/api/clips/{cid}/privacy")
def clip_privacy(cid: str, value: str):
    if value not in ("private", "unlisted", "public"):
        raise HTTPException(400)
    return store.update(cid, privacy=value)


@app.get("/api/youtube/status")
def yt_status():
    cfg = youtube.is_configured()
    auth = youtube.is_authenticated()
    chan = youtube.get_channel_info() if auth else None
    quota = youtube.get_quota_status()
    return {
        "configured": cfg,
        "authenticated": auth,
        "channel": chan,
        "quota": quota,
        "setup_guide": "/YOUTUBE_SETUP.md",
    }


@app.post("/api/youtube/connect")
def yt_connect():
    if not youtube.is_configured():
        raise HTTPException(
            400,
            "YouTube OAuth client credentials not found. "
            "Please download Desktop OAuth client credentials from Google Cloud Console "
            "and place them in clipforge/secrets/client_secret.json.",
        )

    try:
        auth_url = youtube.run_oauth_flow(port=8765)
        return {
            "status": "auth_started",
            "auth_url": auth_url,
            "message": "Google sign-in opened in your browser. If a new tab did not appear, click the direct sign-in button below.",
        }
    except Exception as e:
        raise HTTPException(500, f"Failed to start OAuth authorization: {e}")


@app.post("/api/youtube/disconnect")
def yt_disconnect():
    youtube.disconnect()
    return {"status": "disconnected"}


@app.post("/api/youtube/auth")
def yt_auth():
    return yt_connect()


@app.post("/api/youtube/logout")
def yt_logout():
    return yt_disconnect()


@app.post("/api/clips/{cid}/publish")
def publish_clip(cid: str, b: PublishIn):
    if not youtube.is_authenticated():
        raise HTTPException(400, "YouTube channel is not connected. Authenticate in Publishing Studio first.")
    job_id = database.create_upload_job(cid)

    def do_upload():
        try:
            youtube.upload_short(
                clip_id=cid,
                title=b.title,
                description=b.description,
                tags=b.tags,
                category_id=b.category_id,
                privacy_status=b.privacy_status,
                publish_at=b.publish_at,
                made_for_kids=b.made_for_kids,
                job_id=job_id,
            )
        except Exception as e:
            print(f"Publish error for {cid}: {e}")

    threading.Thread(target=do_upload, daemon=True).start()
    return {"status": "queued", "job_id": job_id, "clip_id": cid}


@app.get("/api/publishing/jobs")
def get_publishing_jobs():
    return database.get_upload_jobs(limit=25)


@app.post("/api/clips/{cid}/schedule")
def schedule_clip(cid: str, b: ScheduleIn):
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo(b.timezone)
    except Exception:
        # Fallback to IST (+5:30)
        tz = datetime.timezone(datetime.timedelta(hours=5, minutes=30))

    now_local = datetime.datetime.now(tz)
    raw_local = (b.publish_at_local or "").strip()
    if not raw_local or raw_local.lower() == "auto":
        # Pick next free prime Shorts slot (12:00, 16:00, 19:00, 21:30 local) >= 30 mins ahead
        existing_utc = {s.get("publish_at_utc") for s in database.list_schedules() if s.get("status") in ("pending", "scheduled_on_youtube")}
        slot_hours = [(12, 0), (16, 0), (19, 0), (21, 30)]
        chosen_local = None
        for day_offset in range(0, 14):
            d = (now_local + datetime.timedelta(days=day_offset)).date()
            for hh, mm in slot_hours:
                cand = datetime.datetime(d.year, d.month, d.day, hh, mm, tzinfo=tz)
                if cand > now_local + datetime.timedelta(minutes=30):
                    cand_utc = cand.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    if cand_utc not in existing_utc:
                        chosen_local = cand
                        break
            if chosen_local:
                break
        local_dt = chosen_local or (now_local + datetime.timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
    else:
        clean_str = raw_local.replace("T", " ")
        try:
            local_dt = datetime.datetime.fromisoformat(raw_local)
        except Exception:
            try:
                local_dt = datetime.datetime.strptime(clean_str, "%Y-%m-%d %H:%M")
            except Exception as e:
                raise HTTPException(400, f"Invalid datetime format: {e}. Use YYYY-MM-DDTHH:MM or 'auto'")

    if local_dt.tzinfo is None:
        local_dt = local_dt.replace(tzinfo=tz)
    utc_dt = local_dt.astimezone(datetime.timezone.utc)

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    if utc_dt <= now_utc:
        raise HTTPException(400, "Scheduled publication time must be in the future.")

    publish_at_utc = utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    publish_at_local = local_dt.strftime("%Y-%m-%d %H:%M %Z")

    sched = database.create_schedule(
        clip_id=cid,
        publish_at_utc=publish_at_utc,
        publish_at_local=publish_at_local,
        timezone_name=b.timezone,
    )

    # Upload immediately to YouTube with native publishAt so YouTube publishes automatically even when laptop is OFF
    sched["offline_ready"] = False
    sched["youtube_scheduled"] = False
    if b.upload_immediately and youtube.is_authenticated():
        try:
            m = store.load(cid)
            if m.get("archived"):
                sched["note"] = "Clip is archived; saved to local schedule only."
                return sched
            draft = database.get_draft(cid) or {}
            title = (draft.get("title") or m.get("title") or "Gaming Short")[:100]
            desc = draft.get("description") or m.get("description") or ""
            tags = draft.get("tags") or m.get("tags") or []
            up_res = youtube.upload_short(
                clip_id=cid,
                title=title,
                description=desc,
                tags=tags,
                privacy_status="private",
                publish_at=publish_at_utc,
            )
            import sqlite3 as _sq
            with _sq.connect(database.get_db_path()) as conn:
                conn.execute("UPDATE schedules SET status = 'scheduled_on_youtube' WHERE schedule_id = ?;", (sched["schedule_id"],))
                conn.commit()
            sched["status"] = "scheduled_on_youtube"
            sched["youtube_scheduled"] = True
            sched["offline_ready"] = True
            sched["youtube_id"] = up_res.get("youtube_id") or up_res.get("id")
            sched["youtube_url"] = up_res.get("url")
            sched["note"] = "Uploaded to YouTube as Private with publishAt. YouTube will auto-publish at the scheduled time even if your laptop is OFF."
        except Exception as e:
            sched["note"] = f"Saved to local queue (immediate YouTube publishAt upload failed: {e})."
    else:
        sched["note"] = "Saved to local queue. Connect YouTube (or enable immediate upload) so YouTube publishes while your laptop is OFF."
    return sched


@app.get("/api/publishing/schedules")
def list_publishing_schedules():
    return database.list_schedules()


class DriveImportIn(BaseModel):
    source: str
    max_videos: int = 10


class DriveScheduleIn(BaseModel):
    clip_ids: list[str] = []
    videos_per_day: int = 3
    timezone: str = "Asia/Kolkata"
    upload_immediately: bool = True


@app.get("/api/publishing/trend-chart")
def get_publishing_trend_chart(videos_per_day: int = 3):
    return {
        "timezone": "Asia/Kolkata",
        "videos_per_day": videos_per_day,
        "weekly_chart": drive_publisher.get_trend_chart(),
        "next_slots_preview": drive_publisher.compute_next_trend_slots(
            count=max(3, videos_per_day * 3),
            videos_per_day=videos_per_day,
        ),
    }


@app.post("/api/drive/import")
def drive_import_videos(b: DriveImportIn):
    try:
        return drive_publisher.import_from_drive_source(b.source, max_videos=b.max_videos)
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/drive/auto-schedule")
def drive_auto_schedule(b: DriveScheduleIn):
    cids = b.clip_ids or [c["id"] for c in store.all_clips() if c.get("status") != "posted" and not c.get("archived")]
    if not cids:
        raise HTTPException(400, "No unposted pre-edited clips found to schedule.")
    return drive_publisher.auto_seo_and_schedule_clips(
        clip_ids=cids,
        videos_per_day=b.videos_per_day,
        timezone_name=b.timezone,
        upload_immediately=b.upload_immediately,
    )


@app.post("/api/publishing/schedules/{schedule_id}/cancel")
def cancel_publishing_schedule(schedule_id: str):
    database.cancel_schedule(schedule_id)
    return {"status": "cancelled", "schedule_id": schedule_id}


@app.get("/api/publishing/analytics")
def get_publishing_analytics():
    agg = database.get_aggregated_analytics()
    recent = database.get_latest_analytics()
    channel = youtube.get_channel_info()
    quota = youtube.get_quota_status()
    return {
        "channel": channel,
        "quota": quota,
        "aggregated": agg,
        "recent_snapshots": recent,
    }


@app.post("/api/clips/{cid}/permission")
def set_permission(cid: str, b: PermissionIn):
    return database.save_permission(
        clip_id=cid,
        footage_classification=b.footage_classification,
        license_type=b.license_type,
        rights_confirmed=b.rights_confirmed,
        notes=b.notes,
    )


@app.get("/api/clips/{cid}/permission")
def get_permission(cid: str):
    perm = database.get_permission(cid)
    return perm or {
        "clip_id": cid,
        "footage_classification": "verified_gameplay",
        "license_type": "fair_use_commentary",
        "rights_confirmed": False,
        "notes": "",
    }


@app.post("/api/autopost")
def autopost_toggle(enabled: bool):
    cfg = config.load()
    cfg["autopost"]["enabled"] = enabled
    config.save(cfg)
    return "ok"


@app.delete("/api/clips/{cid}")
def delete(cid: str):
    store.delete(cid)
    return "ok"


@app.get("/api/tts/voices")
def get_voices():
    return {
        "voices": tts.get_voice_catalog(),
        "script_modes": scripting.list_script_modes(),
        "caption_presets": captions.list_caption_presets(),
        "languages": [
            {"code": "en", "name": "English (US / Global)", "voices": ["tech_analyst", "energetic_commentator", "curious_storyteller", "documentary_narrator", "cinematic_narrator", "conversational_male", "conversational_female"]},
            {"code": "hi", "name": "Hindi (Hinglish Accent - Experimental)", "voices": ["tech_analyst", "curious_storyteller"], "note": "Hinglish commentary synthesized via English-trained Kokoro model."}
        ]
    }


@app.post("/api/tts/preview")
def preview_voice(b: TTSPreviewIn):
    try:
        out_wav = config.DATA / "tts_cache" / f"preview_{b.voice_id}.wav"
        synth_res = tts.synthesize_speech(b.text, voice_key=b.voice_id, output_path=out_wav, speed=b.speed)
        res_path = Path(synth_res["audio_path"])
        return {
            "status": "success",
            "voice_id": b.voice_id,
            "url": f"/tts_cache/{res_path.name}?t={int(res_path.stat().st_mtime)}"
        }
    except Exception as e:
        raise HTTPException(500, f"TTS synthesis error: {e}")


@app.post("/api/clips/{cid}/narration/generate")
def generate_clip_narration(cid: str, b: NarrationGenerateIn):
    m = store.load(cid)
    source_file = Path(m.get("source_file", ""))
    if not source_file.exists():
        for folder in [config.UPLOADS, config.SOURCES]:
            cand = folder / Path(source_file).name
            if cand.exists():
                source_file = cand
                break

    scenes = []
    if source_file.exists():
        v_dir = config.DATA / "vision_cache" / source_file.stem
        manifest = v_dir / "vision_analysis.json"
        if manifest.exists():
            try:
                scenes = json.loads(manifest.read_text()).get("scenes", [])
            except Exception:
                pass

    clip_start = m.get("start", 0.0)
    clip_end = m.get("end", clip_start + m.get("duration", 30.0))
    clip_dur = m.get("duration", clip_end - clip_start)

    # 1. Script Generation
    if b.custom_script and b.custom_script.strip():
        script_data = {
            "mode": b.script_mode,
            "title": m.get("title", "GTA 6 Analysis"),
            "language": b.language,
            "speaker_mode": b.speaker_mode,
            "spoken_text": b.custom_script.strip(),
            "target_duration_sec": clip_dur,
            "hook": b.custom_script.strip().split(".")[0],
            "visual_observation": "",
            "technical_insight": "",
            "ending_cta": "",
            "fact_checks": [{"claim": "User Custom Narration", "status": "user_authored"}]
        }
    else:
        script_data = scripting.generate_script(
            scenes=scenes,
            clip_start=clip_start,
            clip_end=clip_end,
            clip_duration=clip_dur,
            mode=b.script_mode,
            language=b.language,
            speaker_mode=b.speaker_mode,
        )

    # 2. TTS Voiceover Synthesis
    narr_wav = config.DATA / "tts_cache" / f"narration_{cid}.wav"
    if b.speaker_mode == "dual" and script_data.get("speaker_turns"):
        synth_res = tts.synthesize_multi_speaker(
            script_turns=script_data["speaker_turns"],
            primary_voice=b.voice_id,
            secondary_voice=b.voice_id_b or "curious_storyteller",
            output_path=narr_wav,
            speed=b.speed,
        )
    else:
        synth_res = tts.synthesize_speech(
            text=script_data["spoken_text"],
            voice_key=b.voice_id,
            output_path=narr_wav,
            speed=b.speed,
        )

    words = synth_res.get("word_timings", [])

    # 3. Save Narration Data
    narration_info = {
        "script": script_data,
        "audio_path": str(narr_wav),
        "words": words,
        "voice_id": b.voice_id,
        "voice_id_b": b.voice_id_b,
        "speaker_mode": b.speaker_mode,
        "caption_preset": b.caption_preset,
        "language": b.language,
        "generated_at": time.time(),
    }
    m["narration"] = narration_info
    store.save(cid, m)

    # 4. Overlap detection
    other_clips = [c for c in store.all_clips() if c.get("id") != cid]
    overlap = quality_control.detect_source_footage_overlap(m, other_clips)

    return {
        "status": "success",
        "clip_id": cid,
        "script": script_data,
        "audio_url": f"/tts_cache/{narr_wav.name}?t={int(narr_wav.stat().st_mtime)}",
        "words_count": len(words),
        "overlap": overlap,
    }


@app.post("/api/clips/{cid}/render_narrated")
def render_narrated_short(cid: str, b: RenderNarratedIn):
    m = store.load(cid)
    source_file = Path(m.get("source_file", ""))
    if not source_file.exists():
        for folder in [config.UPLOADS, config.SOURCES]:
            cand = folder / Path(source_file).name
            if cand.exists():
                source_file = cand
                break
    if not source_file.exists():
        raise HTTPException(404, f"Source video file not found: {source_file}")

    scenes = []
    v_dir = config.DATA / "vision_cache" / source_file.stem
    manifest = v_dir / "vision_analysis.json"
    if manifest.exists():
        try:
            scenes = json.loads(manifest.read_text()).get("scenes", [])
        except Exception:
            pass

    clip_start = m.get("start", 0.0)
    clip_end = m.get("end", clip_start + m.get("duration", 30.0))
    clip_dur = m.get("duration", clip_end - clip_start)

    narr = m.get("narration")
    narr_wav = config.DATA / "tts_cache" / f"narration_{cid}.wav"

    need_synth = (
        not narr
        or not narr_wav.exists()
        or (b.custom_script and b.custom_script.strip() != narr.get("script", {}).get("spoken_text"))
        or (b.voice_id != narr.get("voice_id"))
    )

    if need_synth:
        if b.custom_script and b.custom_script.strip():
            script_data = {
                "mode": b.script_mode,
                "title": m.get("title", "GTA 6 Analysis"),
                "language": b.language,
                "speaker_mode": b.speaker_mode,
                "spoken_text": b.custom_script.strip(),
                "target_duration_sec": clip_dur,
                "hook": b.custom_script.strip().split(".")[0],
                "visual_observation": "",
                "technical_insight": "",
                "ending_cta": "",
                "fact_checks": [{"claim": "Custom Narration", "status": "user_authored"}]
            }
        else:
            script_data = scripting.generate_script(
                scenes=scenes,
                clip_start=clip_start,
                clip_end=clip_end,
                clip_duration=clip_dur,
                mode=b.script_mode,
                language=b.language,
                speaker_mode=b.speaker_mode,
            )

        if b.speaker_mode == "dual" and script_data.get("speaker_turns"):
            synth_res = tts.synthesize_multi_speaker(
                script_turns=script_data["speaker_turns"],
                primary_voice=b.voice_id,
                secondary_voice=b.voice_id_b or "curious_storyteller",
                output_path=narr_wav,
            )
        else:
            synth_res = tts.synthesize_speech(
                text=script_data["spoken_text"],
                voice_key=b.voice_id,
                output_path=narr_wav,
            )

        words = synth_res.get("word_timings", [])
        narr = {
            "script": script_data,
            "audio_path": str(narr_wav),
            "words": words,
            "voice_id": b.voice_id,
            "speaker_mode": b.speaker_mode,
            "caption_preset": b.caption_preset,
        }
        m["narration"] = narr

    # Build advanced editing plan
    edit_plan = director.create_editing_plan(
        video_path=source_file,
        clip_start=clip_start,
        clip_end=clip_end,
        scenes=scenes,
        script_data=m,
        preset_id=b.preset_id,
        manual_overrides={
            "reframing_mode": b.reframing_mode,
            "hook_text": b.hook_text or narr.get("script", {}).get("hook"),
        },
    )

    # Inject Narration Studio specifics
    edit_plan["narration_audio"] = str(narr_wav)
    edit_plan["narration_words"] = narr.get("words", [])
    edit_plan["caption_preset"] = b.caption_preset
    edit_plan["ducking_ratio"] = b.ducking_ratio
    edit_plan["narration_vol"] = b.narration_vol
    edit_plan["source_vol"] = b.source_vol
    if "reframing" in edit_plan:
        edit_plan["reframing"]["bg_style"] = b.bg_style

    out_folder = store.folder(cid)
    out_video = out_folder / "clip.mp4"

    # Render Short via advanced renderer
    render_advanced.render_short_advanced(
        source_path=source_file,
        editing_plan=edit_plan,
        out_path=out_video,
        segments=m.get("segments", []),
        codec=b.codec,
        bitrate=b.bitrate,
        fps=b.fps,
    )

    # Post-render Quality Control
    qc_res = quality_control.verify_rendered_short(out_video, expected_duration=clip_dur)

    # Evaluate Audience Retention
    retention_res = quality_control.evaluate_audience_retention(edit_plan, qc_res, scenes=scenes)

    # Check footage overlap
    other_clips = [c for c in store.all_clips() if c.get("id") != cid]
    overlap = quality_control.detect_source_footage_overlap(m, other_clips)

    # Save to store
    m["editing_plan"] = edit_plan
    m["quality_control"] = qc_res
    m["retention"] = retention_res
    m["overlap"] = overlap
    m["ai"] = m.get("ai") or {}
    m["ai"]["narration_voice"] = b.voice_id
    m["ai"]["caption_preset"] = b.caption_preset
    m["ai"]["script_mode"] = b.script_mode
    m["ai"]["retention_index"] = retention_res.get("retention_index")
    store.save(cid, m)

    return {
        "status": "success",
        "clip_id": cid,
        "video_url": f"/media/{cid}/clip.mp4?v={int(time.time())}",
        "qc": qc_res,
        "retention": retention_res,
        "overlap": overlap,
    }


# -------------------------------------------------------------------------
# Phase 6: Unified AI Automation, Hardware Telemetry & QA Gate Endpoints
# -------------------------------------------------------------------------

@app.get("/api/overview")
def get_overview():
    """Aggregates unified system metrics, real hardware status, and pipeline statistics."""
    sources = []
    for folder in [config.SOURCES, config.UPLOADS]:
        if folder.exists():
            for p in folder.glob("*.*"):
                if p.suffix.lower() in ALLOWED_EXTENSIONS and p.is_file():
                    sz_mb = round(p.stat().st_size / (1024 * 1024), 2)
                    cls_info = source_validator.classify_source_footage(p)
                    sources.append({
                        "filename": p.name,
                        "path": str(p.resolve()),
                        "size_mb": sz_mb,
                        "folder": folder.name,
                        "modified": p.stat().st_mtime,
                        "is_gta6": cls_info["is_gta6"],
                        "classification": cls_info["classification"],
                        "verification_status": cls_info["verification_status"],
                        "reuse_rights_confirmed": cls_info["reuse_rights_confirmed"],
                        "license_type": cls_info["license_type"],
                        "notes": cls_info["notes"],
                    })
    sources.sort(key=lambda s: s["modified"], reverse=True)

    clips = store.all_clips()
    production_clips = [c for c in clips if not c.get("archived", False)]
    archived_clips = [c for c in clips if c.get("archived", False)]
    published = [c for c in production_clips if c.get("youtube_id")]
    approved = [c for c in production_clips if c.get("approved") or (database.get_draft(c.get("id")) or {}).get("status") == "approved"]
    drafts = [c for c in production_clips if not c.get("youtube_id") and not c.get("approved")]
    recent_jobs = database.list_workflow_jobs(limit=10)
    active_jobs = [j for j in recent_jobs if j.get("status") in ("running", "pending")]

    telem = hardware.get_system_telemetry()
    safety = hardware.check_render_safety()
    agg = database.get_aggregated_analytics()

    return {
        "content_category": "GTA 6",
        "gta6_exclusive_mode": True,
        "sources_count": len(sources),
        "sources": sources,
        "shorts_summary": {
            "total_shorts": len(production_clips),
            "drafts_count": len(drafts),
            "approved_count": len(approved),
            "published_count": len(published),
            "archived_test_outputs_count": len(archived_clips)
        },
        "jobs": {
            "active_count": len(active_jobs),
            "active_jobs": active_jobs,
            "recent_jobs": recent_jobs[:5]
        },
        "telemetry": telem,
        "render_safety": safety,
        "youtube": {
            "configured": youtube.configured(),
            "authed": youtube.authed(),
            "channel": youtube.channel_name() if youtube.authed() else None,
            "quota": youtube.get_quota_status()
        },
        "analytics_summary": agg,
        "system_info": {
            "version": "1.0.0",
            "app_title": "ClipForge GTA 6 Shorts Automation Platform",
            "default_content_category": "GTA 6",
            "gta6_exclusive_mode": True,
            "gpu": telem.get("gpu", {}).get("name", "NVIDIA RTX 5060 Laptop GPU"),
            "cpu": "Intel Core Ultra 7 255H",
            "ram_gb": telem.get("cpu_ram", {}).get("ram_total_gb", 24.0),
            "disk_free_gb": telem.get("disk", {}).get("free_gb", 0.0),
            "python": "3.11.9",
            "os": "Windows 11 Home"
        }
    }


@app.get("/api/sources")
def list_sources():
    """Lists all available ingested source videos across sources and uploads with classification."""
    sources = []
    for folder in [config.SOURCES, config.UPLOADS]:
        if folder.exists():
            for p in folder.glob("*.*"):
                if p.suffix.lower() in ALLOWED_EXTENSIONS and p.is_file():
                    sz_mb = round(p.stat().st_size / (1024 * 1024), 2)
                    cls_info = source_validator.classify_source_footage(p)
                    sources.append({
                        "filename": p.name,
                        "path": str(p.resolve()),
                        "size_mb": sz_mb,
                        "folder": folder.name,
                        "modified": p.stat().st_mtime,
                        "is_gta6": cls_info["is_gta6"],
                        "classification": cls_info["classification"],
                        "verification_status": cls_info["verification_status"],
                        "reuse_rights_confirmed": cls_info["reuse_rights_confirmed"],
                        "license_type": cls_info["license_type"],
                        "notes": cls_info["notes"],
                    })
    sources.sort(key=lambda s: s["modified"], reverse=True)
    return sources


@app.get("/api/hardware/telemetry")
def get_hardware_telemetry():
    """Returns real-time GPU, CPU, RAM, and Disk telemetry."""
    return hardware.get_system_telemetry()


@app.post("/api/hardware/cleanup")
def cleanup_hardware_cache():
    """Prunes temporary render chunks, vision cache, and frees GPU memory."""
    res = hardware.cleanup_temp_files()
    hardware.release_gpu_memory()
    return res


@app.get("/api/profiles")
def get_profiles():
    """Returns all 8 production profiles (built-in and custom)."""
    return profiles.list_profiles()


@app.post("/api/profiles")
def save_profile(b: ProfileIn):
    """Creates or updates a persistent production profile."""
    res = database.save_production_profile(
        profile_id=b.profile_id,
        name=b.name,
        description=b.description,
        content_mode=b.content_mode,
        editing_preset=b.editing_preset,
        voice_id=b.voice_id,
        caption_preset=b.caption_preset,
        target_duration=b.target_duration,
        min_score=b.min_score,
        max_overlap_pct=b.max_overlap_pct,
        is_built_in=False
    )
    return res


@app.get("/api/profiles/export")
def export_profiles():
    """Exports profiles to non-sensitive sanitized JSON."""
    data = profiles.export_profiles_json()
    return json.loads(data)


@app.post("/api/profiles/import")
def import_profiles(b: ProfileImportIn):
    """Imports profiles from JSON string into SQLite database."""
    try:
        count = profiles.import_profiles_json(b.json_data)
        return {"status": "success", "imported_count": count}
    except Exception as e:
        raise HTTPException(400, f"Profile import error: {e}")


@app.get("/api/settings")
def get_settings():
    """Returns application configuration settings from SQLite."""
    return database.get_all_settings()


@app.post("/api/settings")
def update_settings(b: SettingsUpdateIn):
    """Updates key-value settings in SQLite database."""
    for k, v in b.settings.items():
        database.set_setting(k, v)
    return database.get_all_settings()


@app.post("/api/orchestrator/jobs")
def create_orchestrator_job(b: WorkflowJobCreateIn):
    """Creates and starts an end-to-end 20-stage orchestration job."""
    src_path = Path(b.source_video)
    if not src_path.exists():
        for folder in [config.SOURCES, config.UPLOADS]:
            cand = folder / Path(b.source_video).name
            if cand.exists():
                src_path = cand
                break
    if not src_path.exists():
        raise HTTPException(404, f"Source video not found: {b.source_video}")

    overrides = {
        "target_duration": b.duration_target,
        "max_clips": b.max_shorts,
        "content_mode": b.content_mode,
        "editing_preset": b.editing_preset,
        "voice_id": b.voice_id,
        "voice_id_b": b.voice_id_b,
        "speaker_mode": b.speaker_mode,
        "language": b.language,
        "caption_preset": b.caption_preset,
        "reframing_mode": b.reframing_mode,
        "bg_style": b.bg_style,
        "rights_confirmed": b.rights_confirmed,
        "license_type": b.license_type
    }

    job = orchestrator.create_orchestration_job(
        source_path=src_path,
        profile_id=b.profile_id,
        overrides=overrides
    )
    started = orchestrator.start_orchestration_job(job["job_id"])
    return {
        "status": "started" if started else "failed_to_start",
        "job": job
    }


@app.get("/api/orchestrator/jobs")
def list_orchestrator_jobs(limit: int = 50):
    """Lists workflow jobs."""
    return database.list_workflow_jobs(limit=limit)


@app.get("/api/orchestrator/jobs/{job_id}")
def get_orchestrator_job(job_id: str):
    """Returns complete job state and checkpoints across all 20 stages."""
    job = database.get_workflow_job(job_id)
    if not job:
        raise HTTPException(404, f"Job {job_id} not found")
    return job


@app.post("/api/orchestrator/jobs/{job_id}/pause")
def pause_orchestrator_job(job_id: str):
    """Pauses an executing workflow job."""
    orchestrator.pause_orchestration_job(job_id)
    return {"status": "paused", "job_id": job_id}


@app.post("/api/orchestrator/jobs/{job_id}/resume")
def resume_orchestrator_job(job_id: str):
    """Resumes a paused workflow job from its latest saved stage checkpoint."""
    res = orchestrator.start_orchestration_job(job_id)
    return {"status": "resumed" if res else "failed_to_resume", "job_id": job_id}


@app.post("/api/orchestrator/jobs/{job_id}/cancel")
def cancel_orchestrator_job(job_id: str):
    """Cancels a workflow job."""
    orchestrator.cancel_orchestration_job(job_id)
    return {"status": "cancelled", "job_id": job_id}


@app.get("/api/qa/{clip_id}")
def get_qa_report(clip_id: str):
    """Returns the 14-point QA validation gate report for a Short."""
    rep = database.get_latest_qa_report(clip_id)
    if not rep:
        try:
            rep = qa_engine.run_comprehensive_qa(clip_id)
        except Exception as e:
            raise HTTPException(500, f"QA validation error: {e}")
    return rep


@app.post("/api/qa/{clip_id}/run")
def run_qa_check(clip_id: str):
    """Explicitly executes or re-evaluates the 14-point QA gate."""
    try:
        rep = qa_engine.run_comprehensive_qa(clip_id)
        return rep
    except Exception as e:
        raise HTTPException(500, f"QA execution error: {e}")


# =========================================================================
# Production Reliability, Fast Ingestion, Multi-Category & Feedback Learning
# =========================================================================

class MetadataPreviewIn(BaseModel):
    url: str
    rights_confirmed: bool = True


class ClipFeedbackIn(BaseModel):
    clip_id: str
    action: str  # accept, reject, edit, rate
    consent_given: bool
    rating: int | None = None
    category: str = "general"
    orig_start: float | None = None
    orig_end: float | None = None
    adjusted_start: float | None = None
    adjusted_end: float | None = None
    subtitle_corrections: list[dict[str, Any]] | None = None
    preferred_styles: dict[str, Any] | None = None
    feature_vector: dict[str, float] | None = None


class PreferencesIn(BaseModel):
    preferences: dict[str, Any]
    consent_given: bool = True


class LearningTrainIn(BaseModel):
    category: str | None = None
    activate_if_improved: bool = True


class LearningRollbackIn(BaseModel):
    target_version: str | None = "baseline_default"
    category: str = "global"


@app.get("/api/health/full")
def api_health_full():
    return health.get_full_health_snapshot()


@app.post("/api/health/cleanup")
def api_health_cleanup(max_age_hours: float = 24.0):
    return health.run_storage_cleanup(max_temp_age_hours=max_age_hours)


@app.get("/api/jobs/persistent")
def api_jobs_persistent(limit: int = 50):
    return job_manager.list_jobs(limit=limit)


@app.get("/api/jobs/stream")
async def api_jobs_stream():
    async def _gen():
        last_payload = ""
        ticks = 0
        while True:
            try:
                jobs_snap = _serialize_jobs_for_ui(20)
                payload = json.dumps({"jobs": jobs_snap}, default=str)
                if payload != last_payload or ticks % 15 == 0:
                    last_payload = payload
                    yield f"data: {payload}\n\n"
                ticks += 1
            except Exception:
                pass
            await asyncio.sleep(1.0)

    return StreamingResponse(_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/jobs/{jid}")
def api_job_detail(jid: str):
    j = job_manager.get_job(jid) or pipeline.JOBS.get(jid)
    if not j:
        raise HTTPException(404, "Job not found")
    return j


@app.post("/api/ingest/metadata")
def api_ingest_metadata(b: MetadataPreviewIn):
    try:
        return ingestion.fetch_url_metadata(b.url.strip(), rights_confirmed=b.rights_confirmed)
    except ingestion.IngestionError as ie:
        raise HTTPException(400, {"message": str(ie), "fallback_to_upload": ie.fallback_to_upload, "code": ie.code})


@app.get("/api/categories")
def api_categories():
    return {
        "categories": list(understanding.CATEGORIES),
        "strategies": understanding.CATEGORY_STRATEGIES,
        "subtitle_presets": list(subtitles.SUBTITLE_PRESETS.values()),
    }


@app.post("/api/feedback")
def api_record_feedback(b: ClipFeedbackIn):
    try:
        return feedback.record_clip_feedback(
            clip_id=b.clip_id,
            action=b.action,
            consent_given=b.consent_given,
            rating=b.rating,
            category=b.category,
            orig_start=b.orig_start,
            orig_end=b.orig_end,
            adjusted_start=b.adjusted_start,
            adjusted_end=b.adjusted_end,
            subtitle_corrections=b.subtitle_corrections,
            preferred_styles=b.preferred_styles,
            feature_vector=b.feature_vector,
        )
    except ValueError as ve:
        raise HTTPException(400, str(ve))


@app.get("/api/preferences")
def api_get_preferences():
    return feedback.get_user_preferences()


@app.post("/api/preferences")
def api_save_preferences(b: PreferencesIn):
    return feedback.save_user_preferences(b.preferences, consent_given=b.consent_given)


@app.get("/api/learning/readiness")
def api_learning_readiness():
    return feedback.check_finetuning_readiness()


@app.post("/api/learning/train")
def api_learning_train(b: LearningTrainIn):
    try:
        return feedback.train_explainable_ranking_model(
            category=b.category,
            activate_if_improved=b.activate_if_improved,
        )
    except ValueError as ve:
        raise HTTPException(400, str(ve))


@app.post("/api/learning/rollback")
def api_learning_rollback(b: LearningRollbackIn):
    try:
        return feedback.rollback_model(target_version=b.target_version, category=b.category)
    except ValueError as ve:
        raise HTTPException(404, str(ve))


@app.get("/api/agents/status")
def api_agents_status():
    return agents_hub.get_status_overview()


@app.post("/api/agents/config")
def api_agents_config(b: AgentsConfigIn):
    patch = {k: v for k, v in b.dict().items() if v is not None}
    return agents_hub.update_hub_config(patch)


@app.post("/api/agents/cycle")
def api_agents_cycle(b: AgentsCycleIn | None = None):
    payload = b or AgentsCycleIn()
    return agents_hub.run_full_automation_cycle(
        auto_publish=payload.auto_publish,
        rerender_failed_qc=payload.rerender_failed_qc,
    )


@app.post("/api/agents/{agent_id}/run")
def api_run_agent(agent_id: str, b: AgentRunIn | None = None):
    payload = b or AgentRunIn()
    try:
        return agents_hub.run_agent(agent_id=agent_id, action=payload.action, params=payload.params)
    except ValueError as ve:
        raise HTTPException(400, str(ve))
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/api/trends")
def api_get_trends():
    return trends_agent.get_active_trend_pack()


@app.post("/api/trends/refresh")
def api_refresh_trends(b: TrendRefreshIn | None = None):
    payload = b or TrendRefreshIn()
    return trends_agent.fetch_live_trends(
        niche=payload.niche,
        geo=payload.geo,
        custom_queries=payload.custom_queries,
        include_llm=payload.include_llm,
    )


@app.get("/api/social/kits")
def api_list_social_kits():
    return {"kits": social_agent.list_social_kits(limit=25)}


@app.post("/api/social/kits/{cid}")
def api_build_social_kit(cid: str):
    try:
        return social_agent.build_social_export_kit(cid)
    except FileNotFoundError:
        raise HTTPException(404, f"Clip not found: {cid}")
    except Exception as e:
        raise HTTPException(500, str(e))


TTS_CACHE = config.DATA / "tts_cache"
TTS_CACHE.mkdir(parents=True, exist_ok=True)

app.mount("/media", StaticFiles(directory=str(config.clips_dir())), name="media")
app.mount("/uploads", StaticFiles(directory=str(config.UPLOADS)), name="uploads")
app.mount("/sources", StaticFiles(directory=str(config.SOURCES)), name="sources")
app.mount("/vision_cache", StaticFiles(directory=str(VISION_CACHE)), name="vision_cache")
app.mount("/tts_cache", StaticFiles(directory=str(TTS_CACHE)), name="tts_cache")
