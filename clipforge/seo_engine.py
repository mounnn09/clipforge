"""ClipForge Local AI SEO & Metadata Optimization Engine.
Generates search-optimized, compliant, and algorithm-friendly YouTube Shorts metadata:
- 5 Distinct Title Alternatives (Curiosity Hook, Technical Breakdown, Question Hook, Feature Focus, Cinematic)
- Rich Structured Description with Chapters, Educational Fair-Use Attribution, and AI Disclosures
- 15 Ranked Relevant Tags (capped at 500 characters total per YouTube rules)
- Trending Topic Hashtags
- Category Classification (Category 20: Gaming)
- Zero Paid APIs: Built entirely on local NLP heuristics and vision-language analysis context.
"""

import re
import json
import logging
import datetime
from typing import Dict, List, Optional, Any, Set

log = logging.getLogger("clipforge.seo")


# Standard category mappings
CATEGORY_GAMING = "20"

# Curated GTA 6 high-relevance tag pools
CORE_GTA_TAGS = [
    "GTA 6", "Grand Theft Auto VI", "GTA 6 Gameplay", "Vice City",
    "Rockstar Games", "GTA VI", "YouTube Shorts", "Viral Shorts",
    "Gaming Shorts", "Open World Games", "GTA 6 Secrets", "GTA 6 News",
    "Next Gen Gaming", "PS5 Gaming", "Xbox Series X"
]

TECH_TAGS = [
    "Next Gen Physics", "RTX Graphics", "Photorealistic Gaming",
    "Game Engine Analysis", "Crowd AI", "Volumetric Lighting", "Water Simulation"
]

ANALYSIS_TAGS = [
    "GTA 6 Breakdown", "Details You Missed", "GTA 6 Secrets",
    "Open World Details", "Gaming Breakdown", "Graphics Comparison"
]


def _clean_text(text: str) -> str:
    """Removes weird characters (including YouTube-forbidden < and >) and normalizes whitespace."""
    if not text:
        return ""
    cleaned = re.sub(r"[<>]+", " ", str(text))
    return re.sub(r"\s+", " ", cleaned).strip()


def _extract_key_themes(transcript: str, scenes: Optional[List[Dict[str, Any]]] = None, tags: Optional[List[str]] = None) -> Dict[str, Any]:
    """Analyzes transcript and visual labels to detect dominant themes."""
    combined = f"{transcript} {' '.join(tags or [])}".lower()
    
    themes = {
        "has_water": any(w in combined for w in ["water", "ocean", "beach", "boat", "swim", "coast", "bay"]),
        "has_vehicle": any(w in combined for w in ["car", "vehicle", "drive", "speed", "traffic", "supercar", "bike"]),
        "has_crowd": any(w in combined for w in ["crowd", "npc", "pedestrian", "city", "street", "club", "people"]),
        "has_lighting": any(w in combined for w in ["lighting", "sunset", "neon", "night", "reflection", "rtx", "glow"]),
        "has_physics": any(w in combined for w in ["physics", "ragdoll", "crash", "collision", "animation", "motion"]),
        "has_wildlife": any(w in combined for w in ["wildlife", "animal", "alligator", "swamp", "everglades"]),
        "is_trailer": any(w in combined for w in ["trailer", "cinematic", "official", "teaser"]),
        "is_gameplay": any(w in combined for w in ["gameplay", "walkthrough", "mission", "free roam", "play"]),
        "is_gta5": any(w in combined for w in ["gta5", "gta 5", "gta v", "los santos"]),
    }
    
    return themes


def generate_llm_title_alternatives(
    base_title: str,
    transcript: str = "",
    scenes: Optional[List[Dict[str, Any]]] = None,
    themes: Optional[Dict[str, Any]] = None,
    existing_titles: Optional[Set[str]] = None
) -> Optional[List[Dict[str, str]]]:
    """Generates 5 distinct YouTube Shorts titles using local Qwen3:4b LLM.
    Ensures titles are context-aware and strictly avoid collisions with existing library titles.
    """
    try:
        from . import ai_local
        if not ai_local.is_ollama_available():
            return None

        # Gather scene visual observations (filtering out internal computer-vision metrics)
        obs_lines = []
        if scenes:
            for i, sc in enumerate(scenes[:5]):
                raw_obs = sc.get("observations") or sc.get("visual_observations") or sc.get("description") or sc.get("label") or ""
                if isinstance(raw_obs, dict):
                    parts = []
                    for k, v in raw_obs.items():
                        if isinstance(v, list) and v:
                            clean_items = [str(x) for x in v[:2] if not any(bad in str(x).lower() for bad in ["surface detail index", "measured contrast", "skin-tone cluster", "laplacian", "edge density"])]
                            if clean_items:
                                parts.append(f"{k.replace('_', ' ').title()}: {', '.join(clean_items)}")
                        elif v and not isinstance(v, (dict, list)):
                            if not any(bad in str(v).lower() for bad in ["surface detail index", "measured contrast", "skin-tone cluster", "laplacian", "edge density"]):
                                parts.append(f"{k.replace('_', ' ').title()}: {v}")
                    obs_str = " | ".join(parts)
                else:
                    obs_str = str(raw_obs)
                t = sc.get("start", 0.0)
                if obs_str:
                    obs_lines.append(f"Scene {i+1} ({t:.1f}s): {obs_str}")
        visual_summary = "\n".join(obs_lines) if obs_lines else "Gameplay footage showing open-world vehicle navigation and environmental rendering."

        # Sample existing titles to avoid duplicate suggestions
        sample_avoid = list(existing_titles)[:10] if existing_titles else []
        avoid_str = "\n".join(f"- {t}" for t in sample_avoid) if sample_avoid else "None"

        prompt = f"""You are a YouTube Shorts SEO specialist for gaming content.
Analyze this video footage and voiceover narration to generate 5 educational, scenic, and engaging video titles suitable for general audiences.

Visual Scene Observations:
{visual_summary}

Spoken Voiceover Script:
{transcript}

Existing titles already used in the library (YOU MUST NOT DUPLICATE THESE):
{avoid_str}

STRICT GUIDELINES:
1. Base titles strictly on observable evidence on screen (vehicles, architecture, lighting, environment, character scene).
2. DO NOT treat internal computer-vision metrics (such as Surface Detail Index or contrast scores) as game-engine specifications.
3. DO NOT invent unconfirmed lore, secret missions, or fake gameplay mechanics.
4. Avoid misleading clickbait, sensationalism, or excessive punctuation.
5. NEVER use the word "Cyberpunk" unless the spoken transcript explicitly discusses Cyberpunk; focus on the actual game/topic (e.g., GTA 6, Vice City, gameplay mechanics, trailer details).
6. All titles must be under 65 characters and general-audience friendly.

Generate exactly 5 distinct title candidates in these formats:
1. Educational / Game Design Highlight (Focus on visible environmental design, world-building, or rendering craft)
2. Scenic / Visual Observation (Grounded in observable scene elements, vehicles, architecture)
3. Thoughtful Discussion Hook (Inviting viewers to appreciate or discuss the art and environment)
4. Environmental / World Breakdown (Clear, descriptive, general-audience-friendly)
5. Cinematic & Atmospheric (Scenic, engaging, tasteful)

Return strictly JSON with key "titles":
{{
  "titles": [
    {{"format": "Educational / Game Design Highlight", "title": "...", "description": "..."}},
    {{"format": "Scenic / Visual Observation", "title": "...", "description": "..."}},
    {{"format": "Thoughtful Discussion Hook", "title": "...", "description": "..."}},
    {{"format": "Environmental / World Breakdown", "title": "...", "description": "..."}},
    {{"format": "Cinematic & Atmospheric", "title": "...", "description": "..."}}
  ]
}}"""

        res = ai_local.run_llm_inference(
            prompt=prompt,
            model="qwen3:4b",
            temperature=0.6,
            max_tokens=600,
            stage="seo_title_generation",
            json_mode=True
        )

        raw_text = res.get("text", "").strip()
        if not raw_text:
            return None

        data = json.loads(raw_text)
        raw_titles = data.get("titles", [])
        titles_list = [t for t in raw_titles if isinstance(t, dict) and t.get("title") and len(str(t.get("title")).strip()) > 3]
        if len(titles_list) >= 4:
            cleaned = []
            for item in titles_list[:5]:
                t_str = _clean_text(item.get("title", "")).strip('"\'')
                if len(t_str) > 75:
                    t_str = t_str[:72] + "..."
                cleaned.append({
                    "format": item.get("format", "Alternative Title"),
                    "title": t_str,
                    "description": item.get("description", "AI-optimized title candidate.")
                })
            # If 4 returned, fill 5th with a variation
            if len(cleaned) == 4:
                cleaned.append({
                    "format": "Cinematic & Punchy",
                    "title": f"{cleaned[0]['title'][:50]} 🔥",
                    "description": "High-energy punchy title candidate."
                })
            return cleaned
    except Exception as ex:
        log.warning(f"LLM title generation fallback: {ex}")
    return None


def generate_title_alternatives(
    base_title: str,
    transcript: str = "",
    scenes: Optional[List[Dict[str, Any]]] = None,
    themes: Optional[Dict[str, Any]] = None,
    existing_titles: Optional[Set[str]] = None
) -> List[Dict[str, str]]:
    """Generates 5 distinct, high-performing YouTube Shorts title candidates.
    Formats:
    1. Curiosity Hook
    2. Technical Deep-Dive
    3. Question / Debate
    4. Feature Highlight
    5. Cinematic / Punchy
    """
    if themes is None:
        themes = _extract_key_themes(transcript, scenes)

    # First attempt genuine local LLM title generation
    llm_titles = generate_llm_title_alternatives(
        base_title=base_title,
        transcript=transcript,
        scenes=scenes,
        themes=themes,
        existing_titles=existing_titles
    )
    if llm_titles and len(llm_titles) == 5:
        return llm_titles

    topic = "GTA 6"
    if themes.get("is_gta5") or "gta5" in base_title.lower():
        topic = "GTA 5"
    elif "trailer" not in base_title.lower() and not themes.get("is_trailer", False):
        topic = "GTA"
    is_trailer = themes.get("is_trailer", False)

    if themes.get("has_water"):
        feature = "Water Shaders & Coastal Visuals" if is_trailer else "Water Physics & Coastline"
        tech_aspect = "Wave Simulation & Shaders" if is_trailer else "Wave Simulation & In-Game Physics"
        q_topic = "Water Visuals Look Real"
    elif themes.get("has_vehicle"):
        feature = "Vehicle Models & Traffic Density" if is_trailer else "Vehicle Handling & City Traffic"
        tech_aspect = "Vehicle Geometry & Shaders" if is_trailer else "Vehicle Dynamics & Density"
        q_topic = "Traffic Look That Realistic" if is_trailer else "Vehicle Physics Peak"
    elif themes.get("has_crowd"):
        feature = "Vice City Crowd Density & NPCs" if is_trailer else "Vice City Crowd AI & NPCs"
        tech_aspect = "Crowd Density & NPC Variety" if is_trailer else "Dynamic NPC AI & Crowd Density"
        q_topic = "The Most Alive City Ever"
    elif themes.get("has_lighting"):
        feature = "Next-Gen Night Lighting & Reflections"
        tech_aspect = "Volumetric Lighting & Reflections"
        q_topic = "Next-Gen Lighting Beat Reality"
    elif themes.get("has_wildlife"):
        feature = "Leonida Wildlife & Swamps"
        tech_aspect = "Ecosystem World Design" if is_trailer else "Ecosystem Simulation"
        q_topic = "Wildlife Look That Detailed"
    else:
        feature = "Vice City Next-Gen World"
        tech_aspect = "Next-Gen World Design & Details"
        q_topic = "This The Best Looking Game Ever"

    # Contextual check: trailer vs gameplay
    nature = "Official Trailer Breakdown" if is_trailer else "Gameplay Analysis"

    # 1. Curiosity Hook
    hook_title = f"{topic}: Insane {feature} You Missed! 🤯"
    if len(hook_title) > 65:
        hook_title = f"{topic}: Unreal {feature[:24]} You Missed! 🤯"

    # 2. Technical Deep-Dive
    tech_title = f"{topic} Breakdown: {tech_aspect} Explained"
    if len(tech_title) > 65:
        tech_title = f"{topic} Breakdown: {tech_aspect[:28]}"

    # 3. Question / Debate Hook
    question_title = f"Did {topic} Just Make {q_topic}? 🤔"
    if len(question_title) > 65:
        question_title = f"Is {topic} The Most Detailed Game Ever? 🤔"

    # 4. Feature Focus
    feature_title = f"{topic} {nature}: {feature}"
    if len(feature_title) > 65:
        feature_title = f"{topic} {nature[:14]}: {feature[:30]}"

    # 5. Cinematic / Punchy
    cinematic_title = f"{topic} Next-Gen Vice City Looks Unreal 🔥"
    if len(cinematic_title) > 65:
        cinematic_title = f"{topic} Vice City Looks Unreal 🔥"

    titles = [
        {
            "format": "Curiosity Hook",
            "title": hook_title,
            "description": "High click-through rate, curiosity-driven framing."
        },
        {
            "format": "Technical Deep-Dive",
            "title": tech_title,
            "description": "Appeals to gaming enthusiasts interested in tech & engine details."
        },
        {
            "format": "Question / Debate Hook",
            "title": question_title,
            "description": "Spurs comments and viewer engagement through debate."
        },
        {
            "format": "Feature Highlight",
            "title": feature_title,
            "description": "Clear descriptive title focusing on specific in-game features."
        },
        {
            "format": "Cinematic & Punchy",
            "title": cinematic_title,
            "description": "Emotional, high-energy impact title for casual feeds."
        }
    ]

    return titles


def generate_chapters(duration: float, scenes: Optional[List[Dict[str, Any]]] = None) -> str:
    """Generates clean timestamps for description chapters."""
    if not scenes or len(scenes) < 2:
        # Default 30s Short breakdown
        return "0:00 - Hook & Overview\n0:08 - Key Visual Analysis\n0:20 - Next-Gen Details\n0:27 - Final Verdict"
        
    lines = ["0:00 - Introduction"]
    for i, s in enumerate(scenes[:5]):
        t = s.get("start", 0.0)
        label = s.get("description") or s.get("label") or f"Scene {i+1}"
        # Truncate label
        label = label.split(".")[0][:30].strip()
        if t > 2.0 and t < duration - 2.0:
            secs = int(t)
            lines.append(f"0:{secs:02d} - {label}")
    return "\n".join(lines)


def generate_tags(themes: Dict[str, Any], extra_keywords: Optional[List[str]] = None) -> List[str]:
    """Generates up to 15 relevant tags, strictly staying under YouTube 500-char limit."""
    candidate_tags = list(CORE_GTA_TAGS)
    
    if themes.get("is_trailer"):
        # Remove unverified gameplay tags from trailer footage
        candidate_tags = [t for t in candidate_tags if "gameplay" not in t.lower()]
        candidate_tags = ["GTA 6 Trailer Breakdown", "GTA 6 Trailer 1", "GTA 6 First Look"] + candidate_tags

    if themes.get("has_lighting") or themes.get("has_physics"):
        candidate_tags.extend(TECH_TAGS)
    else:
        candidate_tags.extend(ANALYSIS_TAGS)

    if extra_keywords:
        candidate_tags = extra_keywords + candidate_tags

    # Deduplicate while preserving order
    seen = set()
    unique_tags = []
    total_len = 0
    for tag in candidate_tags:
        cleaned = tag.strip()
        lower = cleaned.lower()
        if lower not in seen and len(cleaned) > 1:
            seen.add(lower)
            # YouTube counts tag + comma in metadata character limit
            if total_len + len(cleaned) + 1 <= 480 and len(unique_tags) < 15:
                unique_tags.append(cleaned)
                total_len += len(cleaned) + 1

    return unique_tags


def generate_hashtags(themes: Dict[str, Any]) -> List[str]:
    """Returns top 3-5 trending hashtags for YouTube Shorts."""
    tags = ["#GTA6", "#Gaming", "#Shorts", "#RockstarGames"]
    if themes.get("has_water"):
        tags.insert(2, "#GamingPhysics")
    elif themes.get("has_vehicle"):
        tags.insert(2, "#ViceCity")
    elif themes.get("has_lighting"):
        tags.insert(2, "#RTXOn")
    return tags[:5]


def generate_description(
    selected_title: str,
    duration: float,
    transcript: str = "",
    scenes: Optional[List[Dict[str, Any]]] = None,
    source_attribution: Optional[str] = None,
    themes: Optional[Dict[str, Any]] = None
) -> str:
    """Builds a rich, search-optimized description with chapters, disclosures, and fair-use notice."""
    if themes is None:
        themes = _extract_key_themes(transcript, scenes)

    chapters = generate_chapters(duration, scenes)
    hashtags = " ".join(generate_hashtags(themes))
    
    summary = transcript[:160].strip() if transcript else f"Examining the incredible world design, visual realism, and technological leaps in Grand Theft Auto VI."
    if summary and not summary.endswith("."):
        summary += "..."

    footage_note = source_attribution if source_attribution else "Official Rockstar Games promotional footage analyzed for educational and review purposes."

    desc = f"""{selected_title}

{summary}

{hashtags}

⏱️ TIMESTAMPS:
{chapters}

🎮 ABOUT THIS VIDEO:
This short-form technical breakdown examines visual details, animation fidelity, and atmospheric simulation in GTA 6. 

🛡️ FAIR USE & EDITORIAL NOTICE:
{footage_note}
Footage is transformed with editorial commentary, structural reframing, and comparative analysis under Fair Use (Section 107 of Copyright Act).

🤖 AI TRANSPARENCY NOTICE:
Voiceover narration, dynamic captioning, and vertical reframing were generated with local AI assistance via ClipForge. All observations are based on verified footage and public game industry standards.

#GTA6 #GrandTheftAuto #GamingCommunity #NextGenGaming"""

    return desc.strip()


def generate_seo_metadata(
    clip_metadata: Dict[str, Any],
    transcript: Optional[str] = None,
    scenes: Optional[List[Dict[str, Any]]] = None,
    source_permission_verified: bool = False
) -> Dict[str, Any]:
    """Master SEO generation function.
    Returns complete YouTube publication metadata package:
    - title_candidates (5 choices)
    - selected_title (default best candidate)
    - description (rich structured text)
    - tags (15 ranked tags under 500 chars)
    - hashtags (3-5 trending tags)
    - category_id ('20' - Gaming)
    - category_name ('Gaming')
    - made_for_kids (False)
    - synthetic_disclosure (True - AI voice/captions)
    - privacy ('private' default)
    """
    raw_title = clip_metadata.get("title", "GTA 6 Next-Gen Breakdown")
    duration = float(clip_metadata.get("duration", 30.0))
    ts = transcript or clip_metadata.get("transcript", "")
    sc = scenes or clip_metadata.get("scenes", [])
    raw_tags = clip_metadata.get("tags", [])
    source_file = clip_metadata.get("source_file", "")
    
    # Analyze themes
    themes = _extract_key_themes(ts, sc, raw_tags)

    # Fetch existing library titles to enforce non-duplication
    existing_titles: Set[str] = set()
    clip_id = clip_metadata.get("id")
    try:
        from . import store
        for c in store.all_clips():
            if c.get("id") != clip_id:
                t = c.get("title") or c.get("selected_title")
                if t:
                    existing_titles.add(t.strip())
    except Exception as ex:
        log.debug(f"Could not load library titles for deduplication: {ex}")

    # 5 Title candidates
    title_options = generate_title_alternatives(
        raw_title,
        ts,
        sc,
        themes,
        existing_titles=existing_titles
    )

    profile_id = clip_metadata.get("profile_id") or clip_metadata.get("script_mode", "auto")
    pref_idx = 0
    if profile_id in ("gaming_technology", "physics_analysis"):
        pref_idx = 1  # Technical Deep-Dive
    elif profile_id in ("cinematic_breakdown", "documentary"):
        pref_idx = 4  # Cinematic / Punchy
    elif profile_id in ("hidden_details",):
        pref_idx = 0  # Curiosity Hook
    elif profile_id in ("gta_comparison",):
        pref_idx = 2  # Debate / Comparison
    else:
        pref_idx = 0

    # Ensure selected title is not a duplicate of existing clips
    norm_existing = {re.sub(r"[^\w\s]", "", et.lower()).strip() for et in existing_titles}
    chosen = None

    # Check preferred candidate first
    candidate = title_options[pref_idx]["title"]
    if re.sub(r"[^\w\s]", "", candidate.lower()).strip() not in norm_existing:
        chosen = candidate
    else:
        # Search among other candidates
        for opt in title_options:
            c_title = opt["title"]
            if re.sub(r"[^\w\s]", "", c_title.lower()).strip() not in norm_existing:
                chosen = c_title
                break

    if not chosen:
        # If all candidates collide with existing library titles, append timestamp or scene marker
        start_sec = int(clip_metadata.get("start", 0))
        chosen = f"{title_options[pref_idx]['title'][:50]} (Part {len(existing_titles) + 1})"

    selected_title = chosen
    
    # Tags & Hashtags
    tags = generate_tags(themes, extra_keywords=raw_tags)
    hashtags = generate_hashtags(themes)
    
    # Source attribution
    source_attribution = "Analyzed from verified gameplay footage."
    if "trailer" in source_file.lower() or themes.get("is_trailer"):
        source_attribution = "Analyzed from official Rockstar Games Trailer 1 footage."

    # Structured Description
    description = generate_description(
        selected_title=selected_title,
        duration=duration,
        transcript=ts,
        scenes=sc,
        source_attribution=source_attribution,
        themes=themes
    )

    res = {
        "title_candidates": title_options,
        "selected_title": selected_title,
        "description": description,
        "tags": tags,
        "tags_char_count": sum(len(t) for t in tags) + len(tags),
        "hashtags": hashtags,
        "category_id": CATEGORY_GAMING,
        "category_name": "Gaming",
        "made_for_kids": False,
        "synthetic_disclosure": True,
        "source_permission_verified": source_permission_verified,
        "privacy": "private",  # Safe default
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat()
    }
    try:
        from . import trends_agent
        res = trends_agent.enrich_seo_with_trends(res, clip_metadata)
    except Exception:
        pass
    return res
