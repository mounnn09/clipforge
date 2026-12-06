"""Live Shorts Trends & Viral Strategy Agent.

Fetches genuine public trend feeds (Google Trends RSS + Reddit Gaming/Creator feeds + local library
top performers), synthesizes actionable Shorts hooks/hashtags/pacing recommendations using local
Qwen3 (or honest deterministic NLP fallback), and persists the active trend brief for ClipForge.
"""

from __future__ import annotations

import collections
import datetime
import json
import logging
import re
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from . import ai_local, config, database, store

log = logging.getLogger("clipforge.trends_agent")

TRENDS_FILE = config.DATA / "trends_state.json"

NICHE_QUERIES: Dict[str, str] = {
    "gaming": "GTA 6 OR gaming shorts OR PC gaming",
    "tech": "AI technology OR GPU OR tech news",
    "educational": "science breakthrough OR psychology facts",
    "entertainment": "movies trailers OR viral entertainment",
    "podcasts": "podcast clips OR creator interview",
    "sports": "sports highlights OR cricket OR football",
    "business": "startup OR creator economy OR tech business",
    "general": "trending technology OR gaming",
}

STOPWORDS = set(
    "the a an and or but if of to in on at for with is it this that was are be as i you we they "
    "he she my your so just like not do dont have has had what when how then than there their from "
    "after before about into over new best more most video shorts official trailer gameplay clip clips".split()
)


def _fetch_google_trends_rss(geo: str = "IN", timeout: float = 8.0) -> Dict[str, Any]:
    """Parses genuine Google Trends daily RSS feed."""
    url = f"https://trends.google.com/trending/rss?geo={geo}"
    headers = {"User-Agent": "Mozilla/5.0 (compatible; ClipForge-TrendAgent/1.0)"}
    try:
        r = requests.get(url, headers=headers, timeout=timeout)
        r.raise_for_status()
        root = ET.fromstring(r.text)
        items: List[Dict[str, Any]] = []
        ns = {"ht": "https://trends.google.com/trending/rss"}
        for item in root.findall("./channel/item")[:15]:
            title = (item.findtext("title") or "").strip()
            traffic_el = item.find("ht:approx_traffic", ns)
            traffic = (traffic_el.text or "").strip() if traffic_el is not None else ""
            news_el = item.find(".//ht:news_item_title", ns)
            headline = (news_el.text or "").strip() if news_el is not None else ""
            if title:
                items.append({
                    "title": title,
                    "source": f"google_trends_{geo}",
                    "metric": traffic or "trending",
                    "context": headline,
                    "url": (item.findtext("link") or url).strip(),
                })
        return {"ok": True, "source": f"google_trends_{geo}", "items": items}
    except Exception as e:
        return {"ok": False, "source": f"google_trends_{geo}", "error": str(e)[:180], "items": []}


def _fetch_google_news_niche_rss(niche: str, geo: str = "IN", timeout: float = 8.0) -> Dict[str, Any]:
    """Fetches public Google News search RSS tailored to the selected video niche."""
    query = NICHE_QUERIES.get(niche, NICHE_QUERIES["general"])
    from urllib.parse import quote_plus
    gl = (geo or "IN").upper()
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-{gl}&gl={gl}&ceid={gl}:en"
    headers = {"User-Agent": "ClipForge-TrendAgent/1.0 (RSS Reader)"}
    try:
        r = requests.get(url, headers=headers, timeout=timeout)
        r.raise_for_status()
        root = ET.fromstring(r.text)
        items: List[Dict[str, Any]] = []
        for item in root.findall("./channel/item")[:14]:
            raw_title = (item.findtext("title") or "").strip()
            clean_title = re.sub(r"\s+-\s+[^-]+$", "", raw_title).strip()
            pub_date = (item.findtext("pubDate") or "").strip()
            src_el = item.find("source")
            publisher = (src_el.text or "").strip() if src_el is not None else "Google News"
            if clean_title:
                items.append({
                    "title": clean_title[:160],
                    "source": f"google_news_{niche}",
                    "metric": pub_date[:16] or "recent",
                    "context": publisher,
                    "url": (item.findtext("link") or url).strip(),
                })
        return {"ok": True, "source": f"google_news_{niche}", "items": items}
    except Exception as e:
        return {"ok": False, "source": f"google_news_{niche}", "error": str(e)[:180], "items": []}


def _fetch_hackernews_top(limit: int = 8, timeout: float = 8.0) -> Dict[str, Any]:
    """Fetches official Hacker News Firebase public JSON when niche is tech or business."""
    base = "https://hacker-news.firebaseio.com/v0"
    try:
        ids = requests.get(f"{base}/topstories.json", timeout=timeout).json()[:limit]
        items: List[Dict[str, Any]] = []
        for sid in ids:
            row = requests.get(f"{base}/item/{sid}.json", timeout=timeout).json() or {}
            title = str(row.get("title") or "").strip()
            if title:
                items.append({
                    "title": title[:160],
                    "source": "hackernews_top",
                    "metric": f"{int(row.get('score') or 0)} pts",
                    "context": "tech",
                    "url": str(row.get("url") or f"https://news.ycombinator.com/item?id={sid}"),
                })
        return {"ok": True, "source": "hackernews_top", "items": items}
    except Exception as e:
        return {"ok": False, "source": "hackernews_top", "error": str(e)[:180], "items": []}


def _extract_library_signals() -> Dict[str, Any]:
    """Summarizes top-scoring non-archived clips already produced in ClipForge."""
    clips = store.all_clips(production_only=True)
    top = sorted(clips, key=lambda c: float(c.get("score") or 0.0), reverse=True)[:12]
    cats = collections.Counter(str(c.get("category") or "gaming") for c in clips)
    langs = collections.Counter(
        str(((c.get("ai") or {}).get("language")) or ("hi" if "hindi" in str(c.get("transcript", "")).lower() else "en"))
        for c in top
    )
    top_tags = collections.Counter()
    for c in top:
        for t in c.get("tags") or []:
            if str(t).strip():
                top_tags[str(t).strip()] += 1
    return {
        "production_clip_count": len(clips),
        "dominant_category": cats.most_common(1)[0][0] if cats else "gaming",
        "dominant_languages": [k for k, _ in langs.most_common(2)] or ["en"],
        "top_existing_tags": [k for k, _ in top_tags.most_common(8)],
    }


def _extract_keywords_and_hashtags(items: List[Dict[str, Any]], niche: str) -> Dict[str, List[str]]:
    """Extracts clean, deduplicated trending keywords and Shorts hashtags from fetched feed titles."""
    phrase_counts: collections.Counter[str] = collections.Counter()
    for it in items:
        txt = f"{it.get('title', '')} {it.get('context', '')}"
        tokens = re.findall(r"[A-Za-z][A-Za-z0-9+\-]{2,}", txt)
        for tok in tokens:
            cleaned = tok.strip("-+")
            low = cleaned.lower()
            if not cleaned or low in STOPWORDS or low.isdigit() or len(low) < 3 or low in ("here", "thats", "there", "makeuseof", "notebookcheck"):
                continue
            phrase_counts[cleaned] += 2 if "GTA" in cleaned.upper() or "SHORTS" in cleaned.upper() else 1

    keywords: List[str] = []
    seen_kw = set()
    for kw, _ in phrase_counts.most_common(24):
        if kw.lower() not in seen_kw:
            seen_kw.add(kw.lower())
            keywords.append(kw)
        if len(keywords) >= 12:
            break

    hashtags: List[str] = ["#Shorts"]
    if niche == "gaming":
        hashtags.extend(["#GamingShorts", "#GTA6", "#GTAVI"])
    else:
        hashtags.append(f"#{niche.title().replace(' ', '')}Shorts")

    for kw in keywords:
        clean_tag = re.sub(r"[^A-Za-z0-9]", "", kw)
        if 3 <= len(clean_tag) <= 22:
            ht = f"#{clean_tag}"
            if ht.lower() not in {h.lower() for h in hashtags}:
                hashtags.append(ht)
        if len(hashtags) >= 10:
            break

    return {"keywords": keywords, "hashtags": hashtags}


def _synthesize_with_llm(items: List[Dict[str, Any]], niche: str, lib_ctx: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Uses local Qwen3 via Ollama to convert genuine live trend items into Shorts creative briefs."""
    if not items or not ai_local.is_ollama_available():
        return None
    sample_lines = [
        f"- [{it.get('source')}] {it.get('title')} ({it.get('metric', '')})"
        for it in items[:15]
    ]
    prompt = (
        f"You are ClipForge's Shorts Trends & Retention Strategist.\n"
        f"Niche: {niche}. Channel library top category: {lib_ctx.get('dominant_category', niche)}.\n"
        f"Here are LIVE trending items fetched right now (do NOT invent other news):\n"
        + "\n".join(sample_lines)
        + "\n\nReturn strict JSON object with keys:\n"
        '{"trend_summary": "2 concise sentences grounded strictly in the items above", '
        '"hook_templates": ["3 punchy 0-3s Shorts opening hook formulas (English/Hinglish friendly)"], '
        '"editing_directives": {"target_duration_bucket": "micro|standard", "preferred_preset": "fast_paced|graphics_analysis|hidden_details|cinematic_breakdown", "subtitle_preset": "gaming|high_energy|educational|minimal_pro", "pacing_note": "short concrete instruction"}}'
    )
    try:
        res = ai_local.run_llm_inference(
            prompt,
            model="qwen3:4b",
            temperature=0.3,
            max_tokens=768,
            stage="trends_synthesis",
            json_mode=True,
        )
        txt = (res.get("text") or res.get("response") or "").strip() if isinstance(res, dict) else str(res)
        m = re.search(r"\{.*\}", txt, re.S)
        if not m:
            return None
        parsed = json.loads(m.group(0))
        if isinstance(parsed, dict) and parsed.get("trend_summary"):
            return parsed
    except Exception as e:
        log.debug(f"LLM trend synthesis fallback: {e}")
    return None


def fetch_live_trends(
    niche: str = "gaming",
    geo: str = "IN",
    custom_queries: Optional[List[str]] = None,
    include_llm: bool = True,
) -> Dict[str, Any]:
    """Runs the Trends Strategist agent: fetches real live feeds, builds Shorts brief, persists state."""
    run_id = f"tr_{uuid.uuid4().hex[:8]}"
    t0 = time.time()
    norm_niche = (niche or "gaming").strip().lower()
    if norm_niche not in NICHE_QUERIES:
        norm_niche = "gaming"

    sources_ok: List[str] = []
    sources_failed: List[Dict[str, str]] = []
    all_items: List[Dict[str, Any]] = []

    gn = _fetch_google_news_niche_rss(norm_niche, geo=geo or "IN")
    if gn["ok"]:
        sources_ok.append(gn["source"])
        all_items.extend(gn["items"])
    else:
        sources_failed.append({"source": gn["source"], "error": gn.get("error", "fetch failed")})

    if norm_niche in ("tech", "business"):
        hn = _fetch_hackernews_top(limit=6)
        if hn["ok"]:
            sources_ok.append(hn["source"])
            all_items.extend(hn["items"])
        else:
            sources_failed.append({"source": hn["source"], "error": hn.get("error", "fetch failed")})

    gt = _fetch_google_trends_rss(geo=geo or "IN")
    if gt["ok"]:
        sources_ok.append(gt["source"])
        all_items.extend(gt["items"][:8])
    else:
        sources_failed.append({"source": gt["source"], "error": gt.get("error", "fetch failed")})

    if custom_queries:
        for q in custom_queries[:3]:
            q_clean = re.sub(r"\s+", " ", str(q)).strip()
            if q_clean:
                all_items.append({
                    "title": q_clean,
                    "source": "user_topic_focus",
                    "metric": "manual focus",
                    "context": norm_niche,
                    "url": "",
                })

    lib_ctx = _extract_library_signals()
    kw_info = _extract_keywords_and_hashtags(all_items, norm_niche)
    llm_brief = _synthesize_with_llm(all_items, norm_niche, lib_ctx) if include_llm else None

    default_directives = {
        "target_duration_bucket": "micro" if norm_niche == "gaming" else "standard",
        "preferred_preset": "fast_paced" if norm_niche in ("gaming", "entertainment", "sports") else "minimal_professional",
        "subtitle_preset": "gaming" if norm_niche == "gaming" else "high_energy",
        "pacing_note": "Lead with the payoff visual in the first 2.5s; keep captions concise with 1-3 highlighted keywords.",
    }
    default_hooks = [
        "Most players miss THIS detail right before the chaos hits…",
        "Wait till the last 3 seconds — watch what triggers here!",
        "Yeh scene notice kiya? Dekho physics aur lighting kaise react karti hai!",
    ]

    ed_dir = (llm_brief or {}).get("editing_directives") or default_directives
    hook_templates = (llm_brief or {}).get("hook_templates") or default_hooks
    summary = (llm_brief or {}).get("trend_summary") or (
        f"Collected {len(all_items)} live items from {len(sources_ok)} source(s) "
        f"({', '.join(sources_ok) or 'none'}). Top keywords: {', '.join(kw_info['keywords'][:5]) or 'none'}."
    )

    pack = {
        "niche": norm_niche,
        "geo": geo or "IN",
        "fetched_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "fetched_at_epoch": round(time.time(), 2),
        "live_feed_available": bool(sources_ok and all_items),
        "strategy_engine": "qwen3_ollama" if llm_brief else "deterministic_live_feed",
        "sources_ok": sources_ok,
        "sources_failed": sources_failed,
        "trend_summary": summary,
        "trending_keywords": kw_info["keywords"],
        "recommended_hashtags": kw_info["hashtags"],
        "hook_templates": hook_templates[:5],
        "editing_directives": ed_dir,
        "library_context": lib_ctx,
        "items": all_items[:25],
    }

    TRENDS_FILE.parent.mkdir(parents=True, exist_ok=True)
    TRENDS_FILE.write_text(json.dumps(pack, indent=2, ensure_ascii=False), encoding="utf-8")
    database.set_setting("active_trends_pack", pack)

    dt = round(time.time() - t0, 3)
    status = "success" if pack["live_feed_available"] else ("degraded" if sources_failed else "empty")
    database.record_agent_run(
        run_id=run_id,
        agent_id="trends_strategist",
        action="fetch_live_trends",
        status=status,
        summary=f"Niche={norm_niche}: {len(all_items)} live items across {len(sources_ok)} sources.",
        details={"sources_ok": sources_ok, "sources_failed": sources_failed, "keywords": kw_info["keywords"][:8]},
        duration_s=dt,
        started_at=t0,
        finished_at=time.time(),
    )
    return pack


def get_active_trend_pack() -> Dict[str, Any]:
    """Returns currently persisted trend brief without fabricating data."""
    if TRENDS_FILE.exists():
        try:
            data = json.loads(TRENDS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("fetched_at_utc"):
                return data
        except Exception:
            pass
    saved = database.get_setting("active_trends_pack")
    if isinstance(saved, dict) and saved.get("fetched_at_utc"):
        return saved
    return {
        "niche": "gaming",
        "live_feed_available": False,
        "fetched_at_utc": None,
        "trend_summary": "No live trend scan run yet. Trigger Trends Strategist to fetch active topics.",
        "trending_keywords": [],
        "recommended_hashtags": ["#Shorts"],
        "hook_templates": [],
        "editing_directives": {
            "target_duration_bucket": "standard",
            "preferred_preset": "auto_director",
            "subtitle_preset": "gaming",
        },
        "items": [],
    }


def enrich_seo_with_trends(seo_pkg: Dict[str, Any], clip_meta: Dict[str, Any]) -> Dict[str, Any]:
    """Enriches tags/hashtags cleanly from active trend brief without exceeding YouTube's 500-char cap."""
    pack = get_active_trend_pack()
    if not pack.get("live_feed_available"):
        return seo_pkg

    text_blob = f"{clip_meta.get('title', '')} {clip_meta.get('transcript', '')} {clip_meta.get('category', '')}".lower()
    matched_kw = [
        kw for kw in pack.get("trending_keywords", [])
        if kw.lower() in text_blob or str(clip_meta.get("category", "")).lower() == pack.get("niche", "")
    ]

    tags = list(seo_pkg.get("tags") or [])
    existing_low = {t.lower() for t in tags}
    char_total = sum(len(t) for t in tags) + len(tags)
    added_tags: List[str] = []
    for kw in matched_kw[:5]:
        if kw.lower() not in existing_low and char_total + len(kw) + 1 <= 480:
            tags.append(kw)
            existing_low.add(kw.lower())
            char_total += len(kw) + 1
            added_tags.append(kw)

    hashtags = list(seo_pkg.get("hashtags") or [])
    ht_low = {h.lower() for h in hashtags}
    for ht in pack.get("recommended_hashtags", [])[:4]:
        if ht.lower() not in ht_low and len(hashtags) < 7:
            hashtags.append(ht)
            ht_low.add(ht.lower())

    out = dict(seo_pkg)
    out["tags"] = tags
    out["tags_char_count"] = sum(len(t) for t in tags) + len(tags)
    out["hashtags"] = hashtags
    out["trend_enrichment"] = {
        "applied": bool(added_tags or matched_kw),
        "added_tags": added_tags,
        "trend_fetched_at": pack.get("fetched_at_utc"),
    }
    return out


def get_editing_recommendations_for_trends(
    pack: Optional[Dict[str, Any]] = None,
    category: str = "gaming",
) -> Dict[str, Any]:
    """Maps active trend directives into concrete ClipForge editing preset + subtitle settings."""
    p = pack or get_active_trend_pack()
    ed = p.get("editing_directives") or {}
    preset = str(ed.get("preferred_preset") or ("fast_paced" if category == "gaming" else "auto_director"))
    if category == "cinematic":
        preset = "cinematic_breakdown"
    sub_preset = str(ed.get("subtitle_preset") or ("gaming" if category == "gaming" else "high_energy"))
    return {
        "preset_id": preset,
        "subtitle_preset": sub_preset,
        "target_duration_bucket": ed.get("target_duration_bucket", "standard"),
        "pacing_note": ed.get("pacing_note", ""),
        "trending_keywords": (p.get("trending_keywords") or [])[:8],
    }
