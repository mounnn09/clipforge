# ClipForge YouTube Shorts Publishing Guide

This guide details the end-to-end editorial workflow for preparing, optimizing, scheduling, and publishing high-performing GTA 6 YouTube Shorts using ClipForge's Publishing Studio.

---

## 1. End-to-End Editorial Workflow

```
[ Rendered Short ] ➡️ [ AI SEO Optimization ] ➡️ [ Thumbnail Design ] ➡️ [ Legal Checklist ] ➡️ [ Scheduling / Publish ]
```

### Step 1: Select Your Rendered Short
1. Open the ClipForge Dashboard (`http://127.0.0.1:8800`) and navigate to the **🚀 Publishing Studio** tab.
2. Select your Short from the dropdown menu.
3. Review the video preview:
   - Playback is **muted by default** to protect user privacy in open/shared workspaces.
   - Verify that the Quality Control badge reads `QC Verified (1080x1920 9:16)`.
   - Check the **Calibrated Audience Retention Score** (Tier A: 80–100, Tier B: 65–79).

---

### Step 2: Generate AI SEO Metadata
1. Click **⚡ Generate 5 Title Options** in the Local AI SEO Engine card.
2. ClipForge analyzes scene content, transcript keywords, and pacing to produce 5 distinct title formats:
   - **Curiosity Hook:** High-clickthrough, curiosity-driven framing (*e.g., "GTA 6: Insane Water Physics & Coastline You Missed! 🤯"*).
   - **Technical Deep-Dive:** Targeted at enthusiast gamers interested in engine mechanics (*e.g., "GTA 6 Breakdown: Wave Simulation & Reflections Explained"*).
   - **Question / Debate Hook:** Stimulates comments and viewer debate (*e.g., "Did GTA 6 Just Make Water Physics Look Real? 🤔"*).
   - **Feature Highlight:** Descriptive, search-first title (*e.g., "GTA 6 Gameplay Details: Water Physics & Coastline"*).
   - **Cinematic & Punchy:** High-energy visual impact title (*e.g., "GTA 6 Next-Gen Vice City Looks Unreal 🔥"*).
3. Click any title card to automatically select it. You can also edit the title text directly (capped at 100 characters).
4. Review the auto-generated **Structured Description**:
   - Compelling introductory hook.
   - Auto-generated chapter breakdown timestamps.
   - Transformative Fair Use commentary attribution.
   - Mandatory AI Transparency Disclosure.
   - Top 3–5 trending hashtags (`#GTA6`, `#Gaming`, `#Shorts`).
5. Review the **Ranked Tags**: 10–15 relevant search terms strictly capped at 500 characters total.

---

### Step 3: Complete Editorial & Legal Compliance Checklist
Before publishing, review the compliance checklist:
- [x] **Source Footage Rights:** Certify that source footage is either original gameplay, transformative educational review under Fair Use (17 U.S.C. § 107), or authorized promotional media.
- [x] **AI Synthetic Content Disclosure:** Confirm disclosure of AI-assisted voiceover and automated editing sequencing to comply with YouTube’s synthetic media policies.
- [x] **Zero Engine Hallucination:** Verify that unverified engine version numbers or speculative release features have been removed from commentary and overlays.

---

### Step 4: Design Thumbnails & Covers
1. In the **Thumbnail & Cover Designer** card, choose a design preset:
   - **Bold Impact:** High-contrast yellow and white typography with thick black stroke outline and corner badge.
   - **Tech Telemetry:** Cyan HUD overlays, corner framing brackets, and scanline accents.
   - **Cinematic Minimal:** Letterbox vignette, elegant sans-serif, and vibrant neon accent bar.
   - **Comparison / VS Badge:** Split comparison aesthetic for graphic breakdowns.
2. Customize the **Headline Text**, **Sub-headline**, and **Corner Badge** (*e.g., "4K 60FPS"*, *"NEW"*).
3. Click **🎨 Render Covers & Thumbnails**.
4. ClipForge uses Laplacian sharpness scoring to automatically extract the crispest frame and renders:
   - **9:16 Vertical Cover (1080x1920)** for Shorts shelf, Instagram Reels, and TikTok.
   - **16:9 Landscape Thumbnail (1280x720)** for desktop YouTube players and embeds.

---

### Step 5: Save Draft or Schedule Publication

#### Option A: Save as Draft (Local SQLite)
- Click **💾 Save Draft**.
- All metadata, title candidates, tags, description, and thumbnail paths are persistently saved to `data/clipforge.db` in SQLite.

#### Option B: Immediate Resumable Upload
- Choose Visibility: **Private** (recommended default) or **Unlisted** / **Public**.
- Click **🚀 Publish to YouTube**.
- The Resumable Upload Engine uploads video chunks (4 MB chunks) with exponential backoff on transient errors.
- Progress is updated in real time. Upon completion, the persistent YouTube video URL is saved.

#### Option C: Timezone-Aware Scheduling
- Check **📅 Schedule Publication for Future Date**.
- Pick your desired publication date and time in local Indian Standard Time (**Asia/Kolkata - IST**).
- ClipForge calculates the exact RFC 3339 UTC timestamp, creates a record in the SQLite `schedules` table, and queues the video.
- Manage and cancel upcoming publications directly from the **Content Calendar & Scheduled Queue** table.

---

### Step 6: Monitor Performance Analytics
- Scroll to the **YouTube Data API Performance Analytics** card.
- View real-time views, likes, comment counts, and estimated watch minutes synced directly from YouTube Data API v3 (`videos.list`).
- Note: Actual YouTube metrics are cleanly separated from local heuristics.
