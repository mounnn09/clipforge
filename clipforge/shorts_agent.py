"""Autonomous Shorts Editing & Production Director Agent.

Audits rendered Shorts for technical QC, 9:16 framing, safe-zone subtitles, and trend alignment,
and can re-direct / GPU re-render clips using ClipForge's AI Director + NVENC pipeline.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import (
    config,
    database,
    director,
    hardware,
    presets,
    quality_control,
    render_advanced,
    seo_engine,
    store,
    trends_agent,
)


def _load_cached_scenes(source_file: Path) -> List[Dict[str, Any]]:
    if not source_file.exists():
        return []
    v_dir = config.DATA / "vision_cache" / source_file.stem
    manifest = v_dir / "vision_analysis.json"
    if manifest.exists():
        try:
            return json.loads(manifest.read_text(encoding="utf-8")).get("scenes", [])
        except Exception:
            return []
    return []


def optimize_single_clip(
    clip_id: str,
    preset_id: Optional[str] = None,
    aspect_ratio: Optional[str] = None,
    sync_seo: bool = True,
) -> Dict[str, Any]:
    """Applies trend-aligned editing preset + re-renders a clip via NVENC and verifies 14-point QC."""
    run_id = f"ed_{uuid.uuid4().hex[:8]}"
    t0 = time.time()
    m = store.load(clip_id)
    source_file = Path(m.get("source_file", ""))
    if not source_file.exists():
        msg = f"Source media missing on disk: {source_file}"
        database.record_agent_run(
            run_id=run_id,
            agent_id="shorts_editor",
            action="optimize_single_clip",
            status="skipped",
            summary=msg,
            details={"clip_id": clip_id},
            duration_s=time.time() - t0,
            started_at=t0,
        )
        return {"ok": False, "clip_id": clip_id, "reason": msg}

    category = str(m.get("category") or "gaming")
    trend_pack = trends_agent.get_active_trend_pack()
    trend_rec = trends_agent.get_editing_recommendations_for_trends(trend_pack, category=category)

    chosen_preset = preset_id or trend_rec["preset_id"]
    if not presets.get_preset(chosen_preset):
        chosen_preset = "auto_director"
    chosen_aspect = aspect_ratio or m.get("aspect_ratio") or "9:16"
    scenes = _load_cached_scenes(source_file)

    edit_plan = director.create_editing_plan(
        video_path=source_file,
        clip_start=float(m.get("start", 0.0)),
        clip_end=float(m.get("end", m.get("duration", 30.0))),
        scenes=scenes,
        script_data=m,
        preset_id=chosen_preset,
        manual_overrides={
            "aspect_ratio": chosen_aspect,
            "category": category,
            "has_speech": bool(m.get("has_speech", bool(m.get("transcript")))),
            "subtitle_preset": trend_rec["subtitle_preset"],
        },
    )

    out_folder = store.folder(clip_id)
    out_video = out_folder / "clip.mp4"
    with hardware.GPULockContext():
        render_advanced.render_short_advanced(
            source_path=source_file,
            editing_plan=edit_plan,
            out_path=out_video,
            segments=m.get("segments", []),
            codec="h264",
            bitrate="12M",
            fps=30,
        )

    qc_res = quality_control.verify_rendered_short(out_video, expected_duration=float(m.get("duration", 30.0)))
    m["aspect_ratio"] = chosen_aspect
    m["editing_plan"] = edit_plan
    m["quality_control"] = qc_res
    m["ai"] = m.get("ai") or {}
    m["ai"]["editing_preset"] = edit_plan.get("preset_name")
    m["ai"]["trend_alignment"] = {
        "preset_applied": chosen_preset,
        "subtitle_preset": trend_rec["subtitle_preset"],
        "trend_fetched_at": trend_pack.get("fetched_at_utc"),
    }

    if sync_seo:
        perm = database.get_permission(clip_id) or {}
        seo_pkg = seo_engine.generate_seo_metadata(
            m, scenes=scenes, source_permission_verified=bool(perm.get("rights_confirmed", False))
        )
        seo_pkg = trends_agent.enrich_seo_with_trends(seo_pkg, m)
        m["tags"] = seo_pkg["tags"]
        database.save_draft(
            clip_id=clip_id,
            selected_title=seo_pkg["selected_title"],
            title_candidates=[c["title"] for c in seo_pkg["title_candidates"]],
            description=seo_pkg["description"],
            hashtags=seo_pkg["hashtags"],
            tags=seo_pkg["tags"],
            category_id=seo_pkg["category_id"],
            made_for_kids=seo_pkg["made_for_kids"],
            synthetic_disclosure=seo_pkg["synthetic_disclosure"],
            source_permission_verified=bool(perm.get("rights_confirmed", False)),
        )

    store.save(clip_id, m)
    dt = round(time.time() - t0, 3)
    database.record_agent_run(
        run_id=run_id,
        agent_id="shorts_editor",
        action="optimize_single_clip",
        status="success" if qc_res.get("passed") else "warning",
        summary=f"Clip {clip_id} rendered ({chosen_aspect}, preset={chosen_preset}, QC={qc_res.get('passed')}).",
        details={"clip_id": clip_id, "preset": chosen_preset, "aspect_ratio": chosen_aspect, "qc_passed": qc_res.get("passed")},
        duration_s=dt,
        started_at=t0,
    )
    return {
        "ok": True,
        "clip_id": clip_id,
        "preset_id": chosen_preset,
        "aspect_ratio": chosen_aspect,
        "qc": qc_res,
        "elapsed_s": dt,
    }


def audit_shorts_library(
    apply_trends: bool = True,
    rerender_failed_qc: bool = False,
    target_aspect: str = "9:16",
) -> Dict[str, Any]:
    """Audits all production Shorts clips for QC health, subtitle alignment, framing, and trend fit."""
    run_id = f"ed_audit_{uuid.uuid4().hex[:8]}"
    t0 = time.time()
    clips = store.all_clips(production_only=True)
    trend_pack = trends_agent.get_active_trend_pack()

    audits: List[Dict[str, Any]] = []
    rerendered: List[Dict[str, Any]] = []
    qc_passed = 0
    qc_failed = 0
    missing_subtitles = 0

    for m in clips:
        cid = m["id"]
        cdir = store.folder(cid)
        mp4_ok = (cdir / "clip.mp4").exists()
        ass_ok = (cdir / "clip.ass").exists()
        has_speech = bool(m.get("has_speech") or m.get("transcript"))
        if has_speech and not ass_ok:
            missing_subtitles += 1

        qc = m.get("quality_control") or {}
        if qc.get("passed") is True and mp4_ok:
            qc_passed += 1
            qc_state = "pass"
        elif not mp4_ok:
            qc_failed += 1
            qc_state = "missing_mp4"
        else:
            qc_failed += 1
            qc_state = "fail_or_unverified"

        cat = str(m.get("category") or "gaming")
        rec = trends_agent.get_editing_recommendations_for_trends(trend_pack, category=cat)
        cur_preset = ((m.get("editing_plan") or {}).get("preset_id")) or "auto_director"
        needs_upgrade = qc_state != "pass" or (has_speech and not ass_ok)

        item = {
            "clip_id": cid,
            "title": m.get("title", cid),
            "category": cat,
            "aspect_ratio": m.get("aspect_ratio", "9:16"),
            "duration": m.get("duration", 0),
            "score": m.get("score", 0),
            "qc_state": qc_state,
            "has_subtitles": ass_ok,
            "current_preset": cur_preset,
            "recommended_preset": rec["preset_id"],
            "needs_upgrade": needs_upgrade,
        }
        audits.append(item)

        if rerender_failed_qc and needs_upgrade and len(rerendered) < 2:
            res = optimize_single_clip(
                cid,
                preset_id=rec["preset_id"] if apply_trends else None,
                aspect_ratio=target_aspect,
            )
            rerendered.append(res)

    dt = round(time.time() - t0, 3)
    report = {
        "total_production_clips": len(clips),
        "qc_passed": qc_passed,
        "qc_failed_or_unverified": qc_failed,
        "missing_subtitles": missing_subtitles,
        "active_trend_fetched_at": trend_pack.get("fetched_at_utc"),
        "rerendered_count": len(rerendered),
        "rerendered": rerendered,
        "clips": audits[:25],
        "elapsed_s": dt,
    }
    database.record_agent_run(
        run_id=run_id,
        agent_id="shorts_editor",
        action="audit_shorts_library",
        status="success" if qc_failed == 0 else "warning",
        summary=f"Audited {len(clips)} production clips: {qc_passed} QC pass, {qc_failed} needing attention.",
        details={
            "total": len(clips),
            "qc_passed": qc_passed,
            "qc_failed": qc_failed,
            "rerendered_count": len(rerendered),
        },
        duration_s=dt,
        started_at=t0,
    )
    return report
