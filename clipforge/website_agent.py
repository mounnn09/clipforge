"""Website Inspector & UI/API Automation Agent.

Provides genuine inspection of the ClipForge web interface (UI markers, live API endpoints,
SSE stream health, media URL reachability, active/stalled jobs, and hardware/model health),
automated URL job submission, and safe public-page metadata inspection without bypassing access gates.
"""

from __future__ import annotations

import html as html_lib
import re
import time
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import requests

from . import database, ingestion, job_manager, pipeline


def inspect_website(
    app_client: Any = None,
    base_url: str = "http://127.0.0.1:8800",
    inspect_clips_sample: int = 4,
) -> Dict[str, Any]:
    """Performs a live HTTP (or FastAPI TestClient) inspection across ClipForge UI and core APIs."""
    run_id = f"web_{uuid.uuid4().hex[:8]}"
    t0 = time.time()
    base = base_url.rstrip("/")

    def _get(path: str, timeout: float = 8.0) -> Dict[str, Any]:
        ts = time.perf_counter()
        try:
            if app_client is not None:
                resp = app_client.get(path)
                return {
                    "ok": resp.status_code == 200,
                    "status_code": resp.status_code,
                    "text": resp.text,
                    "json": resp.json() if "application/json" in resp.headers.get("content-type", "") else None,
                    "ms": round((time.perf_counter() - ts) * 1000, 1),
                }
            resp = requests.get(f"{base}{path}", timeout=timeout)
            ctype = resp.headers.get("content-type", "")
            return {
                "ok": resp.status_code == 200,
                "status_code": resp.status_code,
                "text": resp.text if "text" in ctype or "html" in ctype or "json" in ctype else "",
                "json": resp.json() if "application/json" in ctype else None,
                "ms": round((time.perf_counter() - ts) * 1000, 1),
            }
        except Exception as e:
            return {"ok": False, "status_code": 0, "error": str(e)[:180], "ms": round((time.perf_counter() - ts) * 1000, 1)}

    ui_res = _get("/")
    html_text = ui_res.get("text") or ""
    expected_ui_tokens = [
        "#clips",
        "#publishing",
        "#narration",
        "#editing",
        "#aistudio",
        "#sources",
        "#insights",
        "#prompts",
        "#agents",
        "/api/jobs/stream",
        "urlProcMode",
    ]
    ui_checks = {tok: (tok in html_text) for tok in expected_ui_tokens}

    state_res = _get("/api/state")
    health_res = _get("/api/health/full")
    yt_res = _get("/api/youtube/status")

    state_data = state_res.get("json") or {}
    health_data = health_res.get("json") or {}
    yt_data = yt_res.get("json") or {}

    jobs = state_data.get("jobs") or job_manager.list_jobs(30)
    active_jobs = [j for j in jobs if j.get("status") in ("running", "queued", "retry_scheduled", "resuming")]
    stalled_jobs = [j for j in jobs if j.get("status") == "stalled_failed"]

    media_checks: List[Dict[str, Any]] = []
    for c in (state_data.get("clips") or [])[:inspect_clips_sample]:
        if c.get("archived"):
            continue
        cid = c.get("id")
        if not cid:
            continue
        thumb_path = f"/media/{cid}/clip.jpg"
        tr = _get(thumb_path, timeout=4.0)
        media_checks.append({"clip_id": cid, "thumb_ok": tr["ok"], "status_code": tr["status_code"]})

    model_health = (health_data.get("models") or {})
    degraded = list(model_health.get("degraded_components") or [])

    ui_missing = [k for k, v in ui_checks.items() if not v]
    endpoints_ok = all(r["ok"] for r in (ui_res, state_res, health_res, yt_res))
    media_ok = all(m["thumb_ok"] for m in media_checks) if media_checks else True

    overall = "healthy"
    if not endpoints_ok or ui_missing or not media_ok:
        overall = "warning"
    if degraded:
        overall = "degraded" if overall == "healthy" else overall

    dt = round(time.time() - t0, 3)
    report = {
        "overall_status": overall,
        "target_url": base if app_client is None else "fastapi_testclient",
        "endpoints": {
            "/": {"ok": ui_res["ok"], "status": ui_res["status_code"], "ms": ui_res["ms"]},
            "/api/state": {"ok": state_res["ok"], "status": state_res["status_code"], "ms": state_res["ms"]},
            "/api/health/full": {"ok": health_res["ok"], "status": health_res["status_code"], "ms": health_res["ms"]},
            "/api/youtube/status": {"ok": yt_res["ok"], "status": yt_res["status_code"], "ms": yt_res["ms"]},
        },
        "ui_dom_checks": ui_checks,
        "ui_missing_tokens": ui_missing,
        "jobs_summary": {
            "total": len(jobs),
            "active": len(active_jobs),
            "stalled_failed": len(stalled_jobs),
        },
        "media_checks": media_checks,
        "youtube_connected": bool(yt_data.get("authenticated")),
        "system_status": (health_data.get("system") or {}).get("status", "unknown"),
        "models_status": model_health.get("overall_status", "unknown"),
        "degraded_components": degraded,
        "elapsed_s": dt,
    }
    database.record_agent_run(
        run_id=run_id,
        agent_id="website_operator",
        action="inspect_website",
        status="success" if overall == "healthy" else "warning",
        summary=(
            f"Site={overall} | endpoints={'ok' if endpoints_ok else 'fail'} | "
            f"DOM missing={len(ui_missing)} | degraded={degraded}"
        ),
        details={
            "overall_status": overall,
            "ui_missing": ui_missing,
            "degraded": degraded,
            "active_jobs": len(active_jobs),
        },
        duration_s=dt,
        started_at=t0,
    )
    return report


def submit_url_automation(
    url: str,
    mode: str = "shorts",
    processing_mode: str = "auto",
    auto_upload: bool = False,
) -> Dict[str, Any]:
    """Validates and submits an authorized URL to ClipForge's job queue programmatically."""
    run_id = f"web_job_{uuid.uuid4().hex[:8]}"
    t0 = time.time()
    meta = ingestion.fetch_url_metadata(url.strip(), rights_confirmed=True)
    jid = pipeline.new_job(
        "url",
        url.strip(),
        mode=mode,
        processing_mode=processing_mode,
        auto_upload=auto_upload,
        title=meta.get("title"),
    )
    dt = round(time.time() - t0, 3)
    database.record_agent_run(
        run_id=run_id,
        agent_id="website_operator",
        action="submit_url_automation",
        status="success",
        summary=f"Queued job {jid} ({meta.get('title')}, mode={processing_mode}).",
        details={"job_id": jid, "url": url.strip(), "title": meta.get("title")},
        duration_s=dt,
        started_at=t0,
    )
    return {"ok": True, "job_id": jid, "metadata": meta}


def inspect_external_public_page(url: str, timeout: float = 8.0) -> Dict[str, Any]:
    """Safely inspects a public HTTP/HTTPS webpage without bypassing logins, CAPTCHAs, or WAF gates."""
    run_id = f"web_ext_{uuid.uuid4().hex[:8]}"
    t0 = time.time()
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Only valid http:// or https:// URLs are supported.")

    headers = {"User-Agent": "ClipForge-WebsiteAgent/1.0"}
    resp = requests.get(parsed.geturl(), headers=headers, timeout=timeout, allow_redirects=True)
    text = resp.text[:120_000]
    low = text.lower()

    gated_markers = ["captcha", "verify you are human", "cf-turnstile", "g-recaptcha", "hcaptcha"]
    blocked_by_gate = any(m in low for m in gated_markers)

    title_m = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    desc_m = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']', text, re.I | re.S)
    og_m = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\'](.*?)["\']', text, re.I | re.S)

    res = {
        "url": resp.url,
        "status_code": resp.status_code,
        "title": html_lib.unescape(title_m.group(1)).strip() if title_m else "",
        "description": html_lib.unescape(desc_m.group(1)).strip() if desc_m else "",
        "og_title": html_lib.unescape(og_m.group(1)).strip() if og_m else "",
        "blocked_by_gate": blocked_by_gate,
        "gate_note": "Target appears gated by anti-bot/CAPTCHA; manual browser interaction required." if blocked_by_gate else None,
        "elapsed_s": round(time.time() - t0, 3),
    }
    database.record_agent_run(
        run_id=run_id,
        agent_id="website_operator",
        action="inspect_external_public_page",
        status="warning" if blocked_by_gate else "success",
        summary=f"Inspected {parsed.netloc} (HTTP {resp.status_code}, gate={blocked_by_gate}).",
        details=res,
        duration_s=res["elapsed_s"],
        started_at=t0,
    )
    return res
