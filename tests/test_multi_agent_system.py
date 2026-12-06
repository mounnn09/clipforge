"""Verification suite for ClipForge's 4-Agent Automation System and Antigravity Plugin."""

import json
import sys
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clipforge import (  # noqa: E402
    agents_hub,
    autopost,
    database,
    shorts_agent,
    social_agent,
    store,
    trends_agent,
    website_agent,
    youtube,
)
from clipforge.server import app  # noqa: E402


def run_tests():
    database.init_db()
    client = TestClient(app)

    print("[1/6] Testing Trends Strategist live feed fetch & SEO enrichment...")
    tr = trends_agent.fetch_live_trends(niche="gaming", geo="IN", include_llm=False)
    assert tr["niche"] == "gaming"
    assert isinstance(tr["trending_keywords"], list)
    assert "#Shorts" in tr["recommended_hashtags"]
    print(
        f"  Trends sources_ok={tr['sources_ok']} items={len(tr['items'])} "
        f"kw={tr['trending_keywords'][:5]}"
    )

    print("[2/6] Testing Website Operator full UI DOM & API inspection...")
    web_rep = website_agent.inspect_website(app_client=client, inspect_clips_sample=3)
    assert web_rep["endpoints"]["/"]["ok"], "UI / failed"
    assert web_rep["endpoints"]["/api/state"]["ok"], "/api/state failed"
    assert web_rep["endpoints"]["/api/health/full"]["ok"], "/api/health/full failed"
    assert not web_rep["ui_missing_tokens"], f"Missing UI DOM markers: {web_rep['ui_missing_tokens']}"
    print(
        f"  Website audit status={web_rep['overall_status']} "
        f"missing_tokens={web_rep['ui_missing_tokens']} degraded={web_rep['degraded_components']}"
    )

    print("[3/6] Testing Shorts Editing Director library audit (non-destructive)...")
    ed_rep = shorts_agent.audit_shorts_library(apply_trends=True, rerender_failed_qc=False)
    assert ed_rep["total_production_clips"] >= 1
    assert ed_rep["qc_passed"] >= 1
    print(
        f"  Shorts audit total={ed_rep['total_production_clips']} "
        f"qc_pass={ed_rep['qc_passed']} missing_subs={ed_rep['missing_subtitles']}"
    )

    print("[4/6] Testing YouTube quota helpers & Social Export Kit generation...")
    assert hasattr(youtube, "posts_since") and callable(youtube.posts_since)
    assert hasattr(youtube, "last_post") and callable(youtube.last_post)
    prod = store.all_clips(production_only=True)
    assert prod, "Expected at least 1 production clip"
    top_cid = prod[0]["id"]
    kit = social_agent.build_social_export_kit(top_cid, trend_pack=tr, save_to_disk=True)
    assert kit["clip_id"] == top_cid
    assert kit["platforms"]["x_twitter"]["within_280_limit"]
    assert (social_agent.SOCIAL_EXPORTS_DIR / top_cid / "social_kit.json").exists()
    # Ensure autopost candidates exclude archived GTA V test outputs
    for cand in autopost.candidates():
        assert not cand.get("archived"), "Archived clip leaked into autopost.candidates()"
    print(f"  Social kit generated for {top_cid} | X chars={kit['platforms']['x_twitter']['char_count']}")

    print("[5/6] Testing FastAPI /api/agents/* endpoints & full 4-agent cycle...")
    with mock.patch("clipforge.website_agent.inspect_website", return_value=web_rep):
        st_r = client.get("/api/agents/status")
        assert st_r.status_code == 200
        st_json = st_r.json()
        assert len(st_json["agents"]) == 4

        cyc_r = client.post("/api/agents/cycle", json={"auto_publish": False, "rerender_failed_qc": False})
        assert cyc_r.status_code == 200
        cyc_json = cyc_r.json()
        assert cyc_json["ok"] is True

        soc_r = client.post(
            "/api/agents/social_manager/run",
            json={"action": "run", "params": {"prepare_kits": True, "auto_publish": False, "sync_analytics": False}},
        )
        assert soc_r.status_code == 200
    print(f"  /api/agents/status & /api/agents/cycle verified cleanly across 4 agents.")

    print("[6/6] Verifying Antigravity workspace plugin & 4 agent definitions...")
    plugin_root = ROOT.parent / ".agents" / "plugins" / "clipforge-agents"
    manifest = json.loads((plugin_root / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "clipforge-agents"
    for ag in ("website-operator.md", "trends-strategist.md", "shorts-editor.md", "social-manager.md"):
        assert (plugin_root / "agents" / ag).exists(), f"Missing agent markdown: {ag}"
    assert (plugin_root / "skills" / "clipforge-multi-agent" / "SKILL.md").exists()
    assert (plugin_root / "rules" / "AGENTS.md").exists()
    print(f"  Workspace plugin & 4 agent definitions verified at {plugin_root}")

    print("\nALL CLIPFORGE 4-AGENT VERIFICATION TESTS PASSED!")


if __name__ == "__main__":
    run_tests()
