"""Central Multi-Agent Hub coordinating ClipForge's 4 Specialized Agents.

1. website_operator   - Website Inspector, DOM/API Verification & URL Automation
2. trends_strategist  - Live Web Trends & Viral Shorts Hooks Strategist
3. shorts_editor      - Autonomous Shorts Director, Reframing, Captions & QC
4. social_manager     - YouTube Data API v3 + Autopost + Multi-Platform Social Export Kits
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from . import (
    config,
    database,
    shorts_agent,
    social_agent,
    trends_agent,
    website_agent,
)

log = logging.getLogger("clipforge.agents_hub")

_HUB_LOCK = threading.Lock()
_SCHEDULER_STARTED = False

AGENT_CATALOG: List[Dict[str, Any]] = [
    {
        "id": "website_operator",
        "name": "Website & UI Automation Agent",
        "role": "Full website & API inspection, live DOM/SSE verification, URL job submission",
        "antigravity_agent": "website-operator",
        "tools": ["HTTP/SSE Inspector", "Playwright Browser MCP (via Antigravity)", "URL Pipeline Queue"],
        "actions": ["inspect_site", "inspect_external", "submit_url"],
    },
    {
        "id": "trends_strategist",
        "name": "Trends & Viral Hooks Agent",
        "role": "Fetches live Google Trends + Reddit signals, builds active Shorts hooks, hashtags & pacing briefs",
        "antigravity_agent": "trends-strategist",
        "tools": ["Google Trends RSS", "Reddit JSON Feeds", "Qwen3 Strategy Synthesis", "SEO Enricher"],
        "actions": ["refresh_trends"],
    },
    {
        "id": "shorts_editor",
        "name": "Shorts Editing Director Agent",
        "role": "Audits 9:16 framing, HUD safety, karaoke captions, loudness, NVENC renders & 14-pt QC",
        "antigravity_agent": "shorts-editor",
        "tools": ["AI Director", "SmartReframer", "NVENC Renderer", "Quality Control"],
        "actions": ["audit_library", "optimize_clip"],
    },
    {
        "id": "social_manager",
        "name": "YouTube & Social Media Manager",
        "role": "Manages YouTube Data API v3 uploads, rate-limited Autopost, schedules, analytics & Reels/TikTok/X kits",
        "antigravity_agent": "social-manager",
        "tools": ["YouTube Data API v3", "Rate-Limited Autopost", "Thumbnail Designer", "Social Export Kits"],
        "actions": ["sync_social_cycle", "build_kit"],
    },
]

DEFAULT_HUB_CONFIG: Dict[str, Any] = {
    "autonomous_cycle_enabled": False,
    "cycle_interval_sec": 300,
    "trend_refresh_hours": 4.0,
    "default_niche": "gaming",
    "default_geo": "IN",
    "auto_prepare_social_kits": True,
    "auto_publish_when_autopost_on": True,
}


def get_hub_config() -> Dict[str, Any]:
    saved = database.get_setting("agents_hub_config")
    merged = dict(DEFAULT_HUB_CONFIG)
    if isinstance(saved, dict):
        merged.update(saved)
    return merged


def update_hub_config(patch: Dict[str, Any]) -> Dict[str, Any]:
    cfg = get_hub_config()
    for k in DEFAULT_HUB_CONFIG:
        if k in patch:
            cfg[k] = patch[k]
    database.set_setting("agents_hub_config", cfg)

    app_cfg = config.load()
    changed_yaml = False
    if "autopost_enabled" in patch:
        app_cfg.setdefault("autopost", {})["enabled"] = bool(patch["autopost_enabled"])
        changed_yaml = True
    if "youtube_privacy" in patch and patch["youtube_privacy"] in ("private", "unlisted", "public"):
        app_cfg.setdefault("youtube", {})["privacy"] = str(patch["youtube_privacy"])
        changed_yaml = True
    if changed_yaml:
        config.save(app_cfg)
    return cfg


def run_agent(
    agent_id: str,
    action: str = "run",
    params: Optional[Dict[str, Any]] = None,
    app_client: Any = None,
) -> Dict[str, Any]:
    """Dispatches a direct execution request to one of the 4 specialized agents."""
    p = params or {}
    if agent_id == "website_operator":
        if action in ("run", "inspect_site"):
            return website_agent.inspect_website(
                app_client=app_client,
                base_url=str(p.get("base_url") or "http://127.0.0.1:8800"),
            )
        if action == "inspect_external":
            return website_agent.inspect_external_public_page(str(p.get("url") or ""))
        if action == "submit_url":
            return website_agent.submit_url_automation(
                url=str(p.get("url") or ""),
                mode=str(p.get("mode") or "shorts"),
                processing_mode=str(p.get("processing_mode") or "auto"),
                auto_upload=bool(p.get("auto_upload", False)),
            )
        raise ValueError(f"Unknown website_operator action: {action}")

    if agent_id == "trends_strategist":
        hub_cfg = get_hub_config()
        return trends_agent.fetch_live_trends(
            niche=str(p.get("niche") or hub_cfg.get("default_niche", "gaming")),
            geo=str(p.get("geo") or hub_cfg.get("default_geo", "IN")),
            custom_queries=p.get("custom_queries"),
            include_llm=bool(p.get("include_llm", True)),
        )

    if agent_id == "shorts_editor":
        if action == "optimize_clip":
            cid = str(p.get("clip_id") or "")
            if not cid:
                raise ValueError("clip_id is required for optimize_clip")
            return shorts_agent.optimize_single_clip(
                clip_id=cid,
                preset_id=p.get("preset_id"),
                aspect_ratio=p.get("aspect_ratio"),
                sync_seo=bool(p.get("sync_seo", True)),
            )
        return shorts_agent.audit_shorts_library(
            apply_trends=bool(p.get("apply_trends", True)),
            rerender_failed_qc=bool(p.get("rerender_failed_qc", False)),
            target_aspect=str(p.get("aspect_ratio") or "9:16"),
        )

    if agent_id == "social_manager":
        if action == "build_kit":
            cid = str(p.get("clip_id") or "")
            if not cid:
                raise ValueError("clip_id is required for build_kit")
            return social_agent.build_social_export_kit(clip_id=cid)
        return social_agent.run_youtube_and_social_cycle(
            prepare_kits=bool(p.get("prepare_kits", True)),
            auto_publish=bool(p.get("auto_publish", False)),
            privacy_override=p.get("privacy_override"),
            sync_analytics=bool(p.get("sync_analytics", True)),
            max_uploads=int(p.get("max_uploads", 1)),
        )

    raise ValueError(f"Unknown agent_id: {agent_id}")


def run_full_automation_cycle(
    auto_publish: Optional[bool] = None,
    rerender_failed_qc: bool = False,
    app_client: Any = None,
) -> Dict[str, Any]:
    """Coordinates Trends -> Website Audit -> Shorts Editor Audit -> YouTube & Social Manager."""
    run_id = f"hub_{uuid.uuid4().hex[:8]}"
    t0 = time.time()
    hub_cfg = get_hub_config()
    app_cfg = config.load()

    # 1. Refresh trends if stale (> trend_refresh_hours) or missing
    active_pack = trends_agent.get_active_trend_pack()
    last_epoch = float(active_pack.get("fetched_at_epoch") or 0.0)
    stale_sec = float(hub_cfg.get("trend_refresh_hours", 4.0)) * 3600.0
    if not active_pack.get("live_feed_available") or (time.time() - last_epoch) > stale_sec:
        trend_res = trends_agent.fetch_live_trends(
            niche=str(hub_cfg.get("default_niche", "gaming")),
            geo=str(hub_cfg.get("default_geo", "IN")),
        )
    else:
        trend_res = {**active_pack, "reused_cached_recent": True}

    # 2. Website health & DOM/API verification
    web_res = website_agent.inspect_website(app_client=app_client)

    # 3. Shorts Library QC & trend alignment audit
    shorts_res = shorts_agent.audit_shorts_library(
        apply_trends=True,
        rerender_failed_qc=rerender_failed_qc,
    )

    # 4. Social Export Kits + rate-limited YouTube Autopost / schedule execution
    should_publish = bool(
        auto_publish
        if auto_publish is not None
        else (hub_cfg.get("auto_publish_when_autopost_on", True) and (app_cfg.get("autopost") or {}).get("enabled", False))
    )
    social_res = social_agent.run_youtube_and_social_cycle(
        prepare_kits=bool(hub_cfg.get("auto_prepare_social_kits", True)),
        auto_publish=should_publish,
        sync_analytics=True,
    )

    dt = round(time.time() - t0, 3)
    database.record_agent_run(
        run_id=run_id,
        agent_id="agents_hub",
        action="run_full_automation_cycle",
        status="success",
        summary=(
            f"Cycle complete in {dt}s: site={web_res['overall_status']}, "
            f"trends={len(trend_res.get('trending_keywords', []))} kw, "
            f"qc_pass={shorts_res['qc_passed']}/{shorts_res['total_production_clips']}, "
            f"kits={social_res['total_social_kits']}"
        ),
        details={
            "website_status": web_res["overall_status"],
            "trends_keywords": trend_res.get("trending_keywords", [])[:8],
            "shorts_qc_passed": shorts_res["qc_passed"],
            "social_uploaded": social_res["uploaded"],
        },
        duration_s=dt,
        started_at=t0,
    )
    return {
        "ok": True,
        "elapsed_s": dt,
        "trends": trend_res,
        "website": web_res,
        "shorts": shorts_res,
        "social": social_res,
    }


def get_status_overview() -> Dict[str, Any]:
    """Returns consolidated status across all 4 agents, recent runs, active trends, and social kits."""
    app_cfg = config.load()
    ap_cfg = app_cfg.get("autopost") or {}
    yt_cfg = app_cfg.get("youtube") or {}
    runs = database.list_agent_runs(limit=25)
    latest_by_agent: Dict[str, Dict[str, Any]] = {}
    for r in runs:
        aid = r.get("agent_id")
        if aid and aid not in latest_by_agent:
            latest_by_agent[aid] = r

    return {
        "agents": [
            {
                **a,
                "last_run": latest_by_agent.get(a["id"]),
            }
            for a in AGENT_CATALOG
        ],
        "config": {
            **get_hub_config(),
            "autopost_enabled": bool(ap_cfg.get("enabled", False)),
            "youtube_privacy": str(yt_cfg.get("privacy", "private")),
            "autopost_max_per_window": int(ap_cfg.get("max_per_window", 2)),
            "autopost_window_hours": float(ap_cfg.get("window_hours", 4)),
        },
        "active_trends": trends_agent.get_active_trend_pack(),
        "social_kits": social_agent.list_social_kits(limit=12),
        "recent_runs": runs[:20],
    }


def _scheduler_loop():
    while True:
        try:
            cfg = get_hub_config()
            if cfg.get("autonomous_cycle_enabled"):
                run_full_automation_cycle()
                interval = max(60, int(cfg.get("cycle_interval_sec", 300)))
            else:
                interval = 30
        except Exception as e:
            log.warning(f"Agents hub scheduler warning: {e}")
            interval = 60
        time.sleep(interval)


def start_scheduler():
    global _SCHEDULER_STARTED
    with _HUB_LOCK:
        if _SCHEDULER_STARTED:
            return
        _SCHEDULER_STARTED = True
        threading.Thread(target=_scheduler_loop, daemon=True, name="ClipForgeAgentsHub").start()
