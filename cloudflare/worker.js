const TREND_CHART = {
  0: { day: "Monday", vibe: "Lunch break & post-study wind-down", slots: [
    { time: "12:15", label: "Lunch Break Scroll", priority: 2 },
    { time: "18:30", label: "Post-Commute Peak", priority: 1 },
    { time: "21:15", label: "Night Gaming Session", priority: 3 }
  ]},
  1: { day: "Tuesday", vibe: "Afternoon wrap-up & prime evening", slots: [
    { time: "16:00", label: "Afternoon Wrap-Up", priority: 2 },
    { time: "19:30", label: "Evening Prime Window", priority: 1 },
    { time: "21:30", label: "Late-Evening Gaming", priority: 3 }
  ]},
  2: { day: "Wednesday", vibe: "Mid-week afternoon & evening retention", slots: [
    { time: "15:15", label: "Mid-Afternoon Drop", priority: 2 },
    { time: "19:30", label: "Evening Peak", priority: 1 },
    { time: "21:45", label: "Late-Night Scroll", priority: 3 }
  ]},
  3: { day: "Thursday", vibe: "Pre-weekend buildup & night gaming", slots: [
    { time: "17:00", label: "Pre-Evening Boost", priority: 2 },
    { time: "20:00", label: "Prime Night Peak", priority: 1 },
    { time: "22:00", label: "Late-Night Gaming", priority: 3 }
  ]},
  4: { day: "Friday", vibe: "Peak Weekend Eve traffic", slots: [
    { time: "16:00", label: "Friday Prime Surge", priority: 1 },
    { time: "19:00", label: "Weekend Kickoff", priority: 2 },
    { time: "21:45", label: "Late-Night Marathon", priority: 3 }
  ]},
  5: { day: "Saturday", vibe: "Weekend morning & prime night", slots: [
    { time: "11:30", label: "Weekend Morning Scroll", priority: 2 },
    { time: "18:00", label: "Saturday Prime Evening", priority: 1 },
    { time: "21:00", label: "Saturday Night Peak", priority: 3 }
  ]},
  6: { day: "Sunday", vibe: "Massive Sunday evening Shorts wave", slots: [
    { time: "10:30", label: "Sunday Morning Peak", priority: 2 },
    { time: "18:30", label: "Sunday Evening Surge", priority: 1 },
    { time: "21:00", label: "Pre-Monday Wind-Down", priority: 3 }
  ]}
};

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Authorization"
};

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...CORS_HEADERS }
  });
}

async function getInstagramAccount(env) {
  if (!env.IG_USER_ID || !env.IG_ACCESS_TOKEN) {
    throw new Error("Instagram secrets (IG_USER_ID, IG_ACCESS_TOKEN) not configured on Worker.");
  }
  const url = `https://graph.facebook.com/v21.0/${encodeURIComponent(env.IG_USER_ID)}?fields=id,username,name,followers_count,media_count&access_token=${encodeURIComponent(env.IG_ACCESS_TOKEN)}`;
  const r = await fetch(url);
  const d = await r.json();
  if (!r.ok || d.error) {
    throw new Error("Instagram API error: " + JSON.stringify(d.error || d));
  }
  return d;
}

async function publishInstagramReel(env, videoUrl, caption) {
  if (!env.IG_USER_ID || !env.IG_ACCESS_TOKEN) {
    throw new Error("Instagram secrets (IG_USER_ID, IG_ACCESS_TOKEN) not configured on Worker.");
  }
  const igId = encodeURIComponent(env.IG_USER_ID);
  const tok = env.IG_ACCESS_TOKEN;

  const createResp = await fetch(`https://graph.facebook.com/v21.0/${igId}/media`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      media_type: "REELS",
      video_url: videoUrl,
      caption: String(caption || "").slice(0, 2200),
      share_to_feed: "true",
      access_token: tok
    })
  });
  const createData = await createResp.json();
  if (!createResp.ok || !createData.id) {
    throw new Error("Instagram Reel container failed: " + JSON.stringify(createData));
  }
  const containerId = createData.id;

  // Poll until Meta finishes downloading & processing the video
  let ready = false;
  for (let i = 0; i < 20; i++) {
    await new Promise(res => setTimeout(res, 2000));
    const stResp = await fetch(`https://graph.facebook.com/v21.0/${encodeURIComponent(containerId)}?fields=status_code,status&access_token=${encodeURIComponent(tok)}`);
    const stData = await stResp.json();
    if (stData.status_code === "FINISHED") {
      ready = true;
      break;
    }
    if (stData.status_code === "ERROR" || stData.status_code === "EXPIRED") {
      throw new Error("Instagram Reel processing failed: " + JSON.stringify(stData));
    }
  }
  if (!ready) {
    throw new Error("Instagram Reel processing timed out. Check your Instagram account or try a smaller MP4.");
  }

  const pubResp = await fetch(`https://graph.facebook.com/v21.0/${igId}/media_publish`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      creation_id: containerId,
      access_token: tok
    })
  });
  const pubData = await pubResp.json();
  if (!pubResp.ok || !pubData.id) {
    throw new Error("Instagram Reel publish failed: " + JSON.stringify(pubData));
  }
  const mediaResp = await fetch(`https://graph.facebook.com/v21.0/${encodeURIComponent(pubData.id)}?fields=id,permalink&access_token=${encodeURIComponent(tok)}`);
  const mediaData = await mediaResp.json();
  return {
    id: pubData.id,
    url: mediaData.permalink || ("https://www.instagram.com/reel/" + pubData.id + "/")
  };
}

async function getAccessToken(env) {
  if (!env.YT_CLIENT_ID || !env.YT_CLIENT_SECRET || !env.YT_REFRESH_TOKEN) {
    throw new Error("YouTube OAuth secrets not configured on Worker.");
  }
  const resp = await fetch("https://oauth2.googleapis.com/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      client_id: env.YT_CLIENT_ID,
      client_secret: env.YT_CLIENT_SECRET,
      refresh_token: env.YT_REFRESH_TOKEN,
      grant_type: "refresh_token"
    })
  });
  const data = await resp.json();
  if (!resp.ok || !data.access_token) {
    throw new Error("OAuth token refresh failed: " + JSON.stringify(data));
  }
  return data.access_token;
}

function normalizeUtcIso(isoStr) {
  try {
    return new Date(isoStr).toISOString().replace(".000Z", "Z");
  } catch {
    return String(isoStr || "");
  }
}

function nextTrendSlots(count, perDay, bookedUtcSet) {
  const per = Math.max(1, Math.min(3, Number(perDay || 3)));
  const istOffsetMs = 5.5 * 3600 * 1000;
  const nowUtc = Date.now();
  const minUtc = nowUtc + 35 * 60 * 1000;
  const nowIst = new Date(nowUtc + istOffsetMs);
  const out = [];
  for (let dOff = 0; dOff < 30 && out.length < count; dOff++) {
    const dayIst = new Date(Date.UTC(nowIst.getUTCFullYear(), nowIst.getUTCMonth(), nowIst.getUTCDate() + dOff));
    const pyWd = (dayIst.getUTCDay() + 6) % 7;
    const cfg = TREND_CHART[pyWd];
    const picked = [...cfg.slots].sort((a, b) => a.priority - b.priority).slice(0, per).sort((a, b) => a.time.localeCompare(b.time));
    for (const sl of picked) {
      const [hh, mm] = sl.time.split(":").map(Number);
      const slotUtcMs = Date.UTC(dayIst.getUTCFullYear(), dayIst.getUTCMonth(), dayIst.getUTCDate(), hh, mm) - istOffsetMs;
      if (slotUtcMs <= minUtc) continue;
      const utcIso = new Date(slotUtcMs).toISOString().replace(".000Z", "Z");
      if (bookedUtcSet.has(utcIso)) continue;
      bookedUtcSet.add(utcIso);
      const istDisp = new Date(slotUtcMs + istOffsetMs).toISOString().slice(0, 16).replace("T", " ") + " IST";
      out.push({ day: cfg.day, slot_label: sl.label, time_local: sl.time, publish_at_local: istDisp, publish_at_utc: utcIso });
      if (out.length >= count) break;
    }
  }
  return out;
}

const VIRAL_TITLE_POOL = [
  "Insane GTA 6 Next-Gen Physics Detail",
  "This Vice City Lighting Detail Blew Everyone Away",
  "Hidden GTA 6 Detail You Probably Missed",
  "GTA 6 Night Reflections Look Unreal",
  "Rockstar Quietly Packed This Into GTA 6",
  "Next-Gen Open World Realism in GTA 6",
  "Wait Until You See This GTA 6 Moment",
  "Why GTA 6 Looks Years Ahead of Everything",
  "GTA 6 Street Atmosphere Is Next Level",
  "Every Frame of GTA 6 Has Crazy Details"
];

function isGenericFilename(s) {
  if (!s) return true;
  if (/^\d+$/.test(s)) return true;
  if (/^[a-zA-Z0-9_-]{20,}$/.test(s)) return true;
  if (/^(copy of\s*)?[\d_\s()]+$/i.test(s)) return true;
  return s.length <= 5;
}

function buildViralSeo(rawHint, index = 0, usedTitles = new Set()) {
  const clean = String(rawHint || "").replace(/[<>]/g, "").replace(/[_-]+/g, " ").trim();
  let base;
  if (isGenericFilename(clean)) {
    const startIdx = index % VIRAL_TITLE_POOL.length;
    base = VIRAL_TITLE_POOL[startIdx];
    for (let k = 0; k < VIRAL_TITLE_POOL.length; k++) {
      const cand = VIRAL_TITLE_POOL[(startIdx + k) % VIRAL_TITLE_POOL.length];
      const candTitle = (cand.slice(0, 88) + " #Shorts").slice(0, 100);
      if (!usedTitles.has(candTitle.toLowerCase())) {
        base = cand;
        break;
      }
    }
  } else {
    base = clean;
  }

  let title = (base.toLowerCase().includes("#shorts") ? base : (base.slice(0, 88) + " #Shorts")).slice(0, 100);
  if (usedTitles.has(title.toLowerCase())) {
    const suffix = " (Part " + (index + 1) + ")";
    const trimmed = base.replace(/\s*#shorts\s*/ig, "").slice(0, 88 - suffix.length).trim();
    title = (trimmed + suffix + " #Shorts").slice(0, 100);
  }
  usedTitles.add(title.toLowerCase());

  const description = base + "\n\n#GTA6 #GTAVI #Shorts #Gaming #RockstarGames #ViceCity\nCurated & scheduled via Maktrox Studio.";
  const tags = [
    "GTA 6", "Grand Theft Auto VI", "GTA VI", "GTA 6 Gameplay", "Vice City",
    "Rockstar Games", "GTA 6 Secrets", "GTA 6 Details", "YouTube Shorts",
    "Gaming Shorts", "Viral Shorts", "Open World Games", "Next Gen Gaming", "PS5 Gaming"
  ];
  return { title, description, tags };
}

function extractDriveFolderId(url) {
  const s = String(url || "").trim();
  const m = s.match(/\/folders\/([a-zA-Z0-9_-]+)/);
  return m ? m[1] : null;
}

async function listDriveFolderVideos(folderId, limit = 3) {
  const viewUrl = "https://drive.google.com/embeddedfolderview?id=" + encodeURIComponent(folderId) + "#list";
  const r = await fetch(viewUrl, { redirect: "follow" });
  if (!r.ok) throw new Error("Failed to read Google Drive folder (ensure it is shared as Anyone with the link): HTTP " + r.status);
  const html = await r.text();
  const parts = html.split(/<div class="flip-entry" id="entry-/);
  const videos = [];
  const seen = new Set();
  for (let i = 1; i < parts.length && videos.length < limit; i++) {
    const chunk = parts[i];
    const idMatch = chunk.match(/^([a-zA-Z0-9_-]+)"/);
    if (!idMatch) continue;
    const fid = idMatch[1];
    if (seen.has(fid)) continue;
    const titleMatch = chunk.match(/class="flip-entry-title">([^<]+)</);
    const name = titleMatch ? titleMatch[1].trim() : fid;
    const isVideo = /type\/video\//i.test(chunk) || /alt="Video"/i.test(chunk) || /\.(mp4|mov|mkv|webm)$/i.test(name);
    if (!isVideo) continue;
    seen.add(fid);
    videos.push({ id: fid, name });
  }
  if (!videos.length) {
    throw new Error("No public video files found in this Google Drive folder.");
  }
  return videos;
}

function extractDriveFileId(url) {
  const s = String(url || "").trim();
  const m1 = s.match(/\/file\/d\/([a-zA-Z0-9_-]+)/);
  if (m1) return m1[1];
  const m2 = s.match(/[?&]id=([a-zA-Z0-9_-]+)/);
  if (m2) return m2[1];
  if (/^[a-zA-Z0-9_-]{20,}$/.test(s)) return s;
  return null;
}

async function resolveDriveStream(url) {
  const fid = extractDriveFileId(url);
  if (!fid) {
    let parsed;
    try {
      parsed = new URL(String(url || "").trim());
    } catch {
      throw new Error("Invalid URL: " + url);
    }
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      throw new Error("URL must use http:// or https://");
    }
    const r = await fetch(parsed.toString(), { redirect: "follow" });
    if (!r.ok) throw new Error("Failed to fetch video URL: HTTP " + r.status);
    return r;
  }

  const dlUrl = "https://drive.usercontent.google.com/download?id=" + encodeURIComponent(fid) + "&export=download&confirm=t";
  let r = await fetch(dlUrl, { redirect: "follow" });
  let ct = (r.headers.get("content-type") || "").toLowerCase();

  if (ct.includes("text/html")) {
    const htmlText = await r.text();
    const uuidMatch = htmlText.match(/name="uuid"\s+value="([^"]+)"/);
    const confirmMatch = htmlText.match(/name="confirm"\s+value="([^"]+)"/);
    const confirmVal = confirmMatch ? confirmMatch[1] : "t";
    const retryUrl = uuidMatch
      ? `https://drive.usercontent.google.com/download?id=${encodeURIComponent(fid)}&export=download&confirm=${encodeURIComponent(confirmVal)}&uuid=${encodeURIComponent(uuidMatch[1])}`
      : `https://drive.google.com/uc?export=download&confirm=t&id=${encodeURIComponent(fid)}`;
    r = await fetch(retryUrl, { redirect: "follow" });
    ct = (r.headers.get("content-type") || "").toLowerCase();
  }

  if (!r.ok) throw new Error("Google Drive download failed (ensure file is shared as Anyone with link): HTTP " + r.status);
  if (ct.includes("text/html")) {
    throw new Error("Google Drive returned HTML instead of video. Make sure link sharing is 'Anyone with the link' and points to a video file.");
  }
  return r;
}

const HTML = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Maktrox Studio - 24/7 Cloud Shorts Automation</title>
<style>
:root{--bg:#09090b;--card:rgba(24,24,27,.68);--line:rgba(255,255,255,.09);--tx:#fafafa;--mut:#a1a1aa;--ok:#22c55e;--warn:#eab308;--err:#ef4444}
*{box-sizing:border-box}
body{margin:0;background:radial-gradient(65% 40% at 50% 0%,rgba(255,255,255,.045),transparent 70%),var(--bg);color:var(--tx);font:14px/1.5 Inter,system-ui,sans-serif;overflow-x:hidden}
header{display:flex;align-items:center;gap:12px;padding:14px 24px;border-bottom:1px solid var(--line);background:rgba(9,9,11,.78);backdrop-filter:blur(18px);position:sticky;top:0;z-index:20;flex-wrap:wrap}
h1{font-size:19px;margin:0;flex:1;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
main{max-width:1180px;margin:0 auto;padding:22px;display:grid;gap:18px}
.card{background:var(--card);backdrop-filter:blur(18px);border:1px solid var(--line);border-radius:14px;padding:18px;box-shadow:0 12px 32px rgba(0,0,0,.35);min-width:0}
h2{font-size:12px;text-transform:uppercase;letter-spacing:.07em;color:var(--mut);margin:0 0 12px}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
input,textarea,select{width:100%;max-width:100%;background:rgba(9,9,11,.7);color:var(--tx);border:1px solid var(--line);border-radius:9px;padding:9px 12px;font:inherit}
button{background:#fafafa;color:#09090b;border:0;border-radius:8px;padding:9px 16px;font:inherit;font-weight:600;cursor:pointer}
button:hover{background:#e4e4e7}
button:disabled{opacity:.6;cursor:not-allowed}
button.sec{background:rgba(255,255,255,.06);color:var(--tx);border:1px solid var(--line)}
.pill{font-size:12px;padding:3px 10px;border-radius:99px;border:1px solid var(--line);color:var(--mut);display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
.ok{color:var(--ok);border-color:rgba(34,197,94,.4)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:10px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.two > div{min-width:0}
.slot-pill{font-size:11px;padding:4px 8px;border-radius:8px;border:1px solid rgba(34,197,94,.3);color:var(--ok);display:flex;justify-content:space-between;gap:6px;align-items:center}
@media(max-width:820px){
  main{padding:14px}
  header{padding:12px 14px}
  .two{grid-template-columns:1fr}
  .row select{width:100% !important}
}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:8px;border-bottom:1px solid var(--line);text-align:left}
</style>
</head>
<body>
<header>
  <h1><span><b>Maktrox</b> Studio</span> <span class="pill ok">24/7 Cloudflare Cloud</span></h1>
  <span id="ytBadge" class="pill">Checking YouTube...</span>
  <span id="igBadge" class="pill">Checking Instagram...</span>
</header>
<main>
  <div class="card">
    <h2>Publish &amp; Schedule Pre-Edited Drive Video (Works Even When Your PC Is OFF)</h2>
    <p style="color:var(--mut);margin-top:0;font-size:13px">Paste a Google Drive video link (shared as <i>Anyone with the link</i>). Maktrox Studio streams it directly to YouTube with viral SEO Title, Description &amp; Tags and schedules it on the 7-Day Trend Chart.</p>
    <div class="two">
      <div>
        <label for="drvUrl" style="font-size:12px;font-weight:600">Google Drive Video or Folder URL (or Direct MP4 URL)</label>
        <input id="drvUrl" type="url" placeholder="https://drive.google.com/drive/folders/... or .../file/d/.../view" style="margin-top:4px;margin-bottom:10px">
        <label for="vidHint" style="font-size:12px;font-weight:600">Video Topic / Title Hint (for Auto Viral SEO)</label>
        <input id="vidHint" placeholder="e.g. GTA 6 Lucia & Jason Vice City Police Chase" style="margin-top:4px;margin-bottom:10px">
        <div class="row">
          <select id="perDay" aria-label="Videos per day" style="width:auto" onchange="loadChart()">
            <option value="3" selected>3 Videos / Day (Trend Slots)</option>
            <option value="2">2 Videos / Day (Trend Slots)</option>
          </select>
          <select id="pubMode" aria-label="Publishing mode" style="width:auto" onchange="updateSlotHint()">
            <option value="schedule" selected>Auto-Schedule Next Trend Slot (publishAt)</option>
            <option value="public">Publish Public Immediately</option>
            <option value="private">Upload Private</option>
          </select>
        </div>
        <div class="row" style="margin-top:8px">
          <label style="display:inline-flex;align-items:center;gap:6px;font-size:12px;cursor:pointer"><input type="checkbox" id="platYt" checked style="width:auto"> YouTube Shorts</label>
          <label style="display:inline-flex;align-items:center;gap:6px;font-size:12px;cursor:pointer"><input type="checkbox" id="platIg" style="width:auto"> Instagram Reels</label>
        </div>
        <div id="nextSlotHint" style="margin-top:8px;font-size:12px;color:var(--ok)"></div>
      </div>
      <div>
        <label for="customTitle" style="font-size:12px;font-weight:600">Custom Title (optional &mdash; leave blank for Auto Viral SEO)</label>
        <input id="customTitle" placeholder="Leave blank to auto-generate #Shorts title" style="margin-top:4px;margin-bottom:10px">
        <label for="customTags" style="font-size:12px;font-weight:600">Custom Tags (comma-separated, optional)</label>
        <input id="customTags" placeholder="GTA 6, Vice City, Rockstar Games, Shorts" style="margin-top:4px;margin-bottom:10px">
        <button id="goBtn" onclick="publishDrive()" style="width:100%;margin-top:4px">Upload &amp; Schedule to YouTube (24/7 Cloud)</button>
      </div>
    </div>
    <div id="statusMsg" aria-live="polite" style="margin-top:12px;font-size:13px;color:var(--mut)"></div>
  </div>

  <div class="card">
    <h2>7-Day YouTube Shorts Publishing Trend Chart (IST)</h2>
    <div id="chartGrid" class="grid"></div>
  </div>

  <div class="card">
    <div class="row" style="margin-bottom:10px"><h2 style="flex:1;margin:0">Channel Schedule &amp; Recent Uploads</h2><button class="sec" onclick="loadVideos()" style="padding:5px 12px;font-size:12px">Refresh</button></div>
    <div style="overflow-x:auto">
      <table><thead><tr><th>Title</th><th>Status</th><th>Scheduled Date &amp; Time (IST)</th><th>Link</th></tr></thead><tbody id="vidBody"><tr><td colspan="4" style="color:var(--mut)">Loading...</td></tr></tbody></table>
    </div>
  </div>
  <div class="card">
    <div class="row" style="margin-bottom:10px"><h2 style="flex:1;margin:0">Instagram Reels &amp; Recent Posts</h2><button class="sec" onclick="loadReels()" style="padding:5px 12px;font-size:12px">Refresh</button></div>
    <div style="overflow-x:auto">
      <table><thead><tr><th>Caption</th><th>Type</th><th>Link</th></tr></thead><tbody id="igBody"><tr><td colspan="3" style="color:var(--mut)">Loading...</td></tr></tbody></table>
    </div>
  </div>
</main>
<script>
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let NEXT_SLOT_PREVIEW = null;

function setStatus(html, tone) {
  const el = $('statusMsg');
  el.style.color = tone === 'err' ? 'var(--err)' : (tone === 'ok' ? 'var(--ok)' : 'var(--mut)');
  el.innerHTML = html;
}

function updateSlotHint() {
  const hint = $('nextSlotHint');
  if (!hint) return;
  if ($('pubMode').value === 'schedule' && NEXT_SLOT_PREVIEW) {
    hint.textContent = 'Next slot: ' + NEXT_SLOT_PREVIEW.day + ' · ' + NEXT_SLOT_PREVIEW.publish_at_local + ' (' + NEXT_SLOT_PREVIEW.slot_label + ')';
  } else {
    hint.textContent = '';
  }
}

async function loadStatus(){
  try{
    const r = await fetch('/api/youtube/status').then(x=>x.json());
    const b = $('ytBadge');
    if(r.authenticated && r.channel){ b.className='pill ok'; b.textContent='YouTube \\u2713 '+r.channel.title+(r.channel.custom_url?' ('+r.channel.custom_url+')':''); }
    else { b.textContent='YouTube: '+(r.error||'Not configured'); }
  }catch(e){}
  try{
    const ig = await fetch('/api/instagram/status').then(x=>x.json());
    const b = $('igBadge');
    if(ig.authenticated && ig.account){ b.className='pill ok'; b.textContent='Instagram \\u2713 @'+ig.account.username; }
    else { b.textContent='Instagram: Not linked'; b.title=ig.error||'Add IG_USER_ID and IG_ACCESS_TOKEN secrets'; }
  }catch(e){}
}
async function loadReels(){
  try{
    const d = await fetch('/api/instagram/reels').then(x=>x.json());
    const rows = d.reels || [];
    $('igBody').innerHTML = rows.length ? rows.map(r => '<tr><td>'+esc((r.caption||'').slice(0,80))+'</td><td><span class="pill">'+esc(r.media_type||'REEL')+'</span></td><td><a href="'+esc(r.permalink||'#')+'" target="_blank" style="color:#93c5fd">Open Reel</a></td></tr>').join('') : '<tr><td colspan="3" style="color:var(--mut)">'+esc(d.error||'No Reels yet (or Instagram not linked).')+'</td></tr>';
  }catch(e){}
}
async function loadChart(){
  const per = $('perDay').value || 3;
  const d = await fetch('/api/trend-chart?videos_per_day='+per).then(x=>x.json());
  NEXT_SLOT_PREVIEW = (d.next_slots_preview || [])[0] || null;
  updateSlotHint();
  $('chartGrid').innerHTML = (d.weekly_chart||[]).map(day => {
    const slots = [...day.slots].sort((a,b)=>a.priority-b.priority).slice(0,Number(per)).sort((a,b)=>a.time.localeCompare(b.time));
    return '<div style="background:rgba(255,255,255,.03);border:1px solid var(--line);border-radius:10px;padding:10px;min-width:0"><div style="font-weight:700;margin-bottom:4px">'+esc(day.day)+'</div><div style="font-size:11px;color:var(--mut);margin-bottom:8px">'+esc(day.vibe)+'</div><div style="display:flex;flex-direction:column;gap:4px">'+slots.map(s=>'<div class="slot-pill"><span>'+esc(s.time)+'</span><span style="text-align:right;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'+esc(s.label)+'</span></div>').join('')+'</div></div>';
  }).join('');
}
function fmtIstDateTime(iso) {
  if (!iso) return '&mdash;';
  try {
    const dt = new Date(iso);
    if (isNaN(dt.getTime())) return esc(iso);
    return esc(new Intl.DateTimeFormat('en-IN', {
      timeZone: 'Asia/Kolkata',
      weekday: 'short',
      day: '2-digit',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: true
    }).format(dt) + ' IST');
  } catch (e) {
    return esc(iso);
  }
}

async function loadVideos(){
  try{
    const d = await fetch('/api/videos').then(x=>x.json());
    const rows = d.videos || [];
    $('vidBody').innerHTML = rows.length ? rows.map(v => {
      const isSched = Boolean(v.publishAt);
      const statusLabel = isSched ? 'Scheduled' : v.privacy;
      const pillCls = v.privacy === 'public' ? 'ok' : '';
      const pillStyle = isSched ? 'color:var(--warn);border-color:rgba(234,179,8,.4)' : '';
      const schedCell = isSched ? '<span style="color:var(--ok);font-weight:600">' + fmtIstDateTime(v.publishAt) + '</span>' : '<span style="color:var(--mut)">Immediate / Published</span>';
      return '<tr><td><b>'+esc(v.title)+'</b></td><td><span class="pill '+pillCls+'" style="'+pillStyle+'">'+esc(statusLabel)+'</span></td><td>'+schedCell+'</td><td><a href="https://youtu.be/'+encodeURIComponent(v.id)+'" target="_blank" style="color:#93c5fd">youtu.be/'+esc(v.id)+'</a></td></tr>';
    }).join('') : '<tr><td colspan="4" style="color:var(--mut)">No videos yet.</td></tr>';
  }catch(e){}
}
async function publishDrive(){
  const url = $('drvUrl').value.trim();
  if(!url){ setStatus('Please paste a Google Drive or direct MP4 video URL first.', 'err'); $('drvUrl').focus(); return; }
  if(!(/^https?:/i.test(url) && url.includes('://')) && !/^[a-zA-Z0-9_-]{20,}$/.test(url)){
    setStatus('Invalid URL format. Paste a full https://drive.google.com/... link.', 'err');
    $('drvUrl').focus();
    return;
  }
  const platforms = [];
  if ($('platYt') && $('platYt').checked) platforms.push('youtube');
  if ($('platIg') && $('platIg').checked) platforms.push('instagram');
  if (!platforms.length) { setStatus('Select at least one platform (YouTube Shorts or Instagram Reels).', 'err'); return; }
  $('goBtn').disabled=true;
  setStatus('Streaming video from Google Drive to ' + platforms.join(' & ') + '...', 'mut');
  try{
    const res = await fetch('/api/publish-drive',{
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({
        drive_url: url,
        hint: $('vidHint').value.trim(),
        custom_title: $('customTitle').value.trim(),
        custom_tags: $('customTags').value.trim(),
        videos_per_day: Number($('perDay').value||3),
        mode: $('pubMode').value,
        platforms
      })
    }).then(x=>x.json());
    if(res.error) throw new Error(res.error);
    if(res.batch && Array.isArray(res.uploaded)){
      const itemsHtml = res.uploaded.map(u => {
        const igPart = u.instagram_url ? ' &middot; <a href="'+esc(u.instagram_url)+'" target="_blank" style="color:#f472b6">IG Reel</a>' : '';
        const ytPart = u.url ? '<a href="'+esc(u.url)+'" target="_blank" style="color:#93c5fd">'+esc(u.url)+'</a>' : '';
        return '<li><b>'+esc(u.title)+'</b> ('+esc(u.privacy)+(u.publish_at_local?' &middot; '+esc(u.publish_at_local):'')+') &mdash; '+ytPart+igPart+'</li>';
      }).join('');
      const errHtml = (res.errors && res.errors.length) ? '<div style="color:var(--warn);margin-top:6px">Skipped/Errors: '+res.errors.map(esc).join('; ')+'</div>' : '';
      setStatus('\\u2705 <b>Batch Complete!</b> Processed '+res.uploaded.length+' video(s):<ul style="margin:6px 0 0 18px;padding:0">'+itemsHtml+'</ul>'+errHtml, 'ok');
    } else {
      const igPart = res.instagram_url ? ' &middot; <a href="'+esc(res.instagram_url)+'" target="_blank" style="color:#f472b6">IG Reel</a>' : '';
      const ytPart = res.url ? '<a href="'+esc(res.url)+'" target="_blank" style="color:#93c5fd">'+esc(res.url)+'</a>' : '';
      setStatus('\\u2705 <b>Success!</b> Published <b>'+esc(res.title)+'</b> ('+esc(res.privacy)+(res.publish_at_local?' &middot; '+esc(res.publish_at_local):'')+') &mdash; '+ytPart+igPart, 'ok');
    }
    $('drvUrl').value='';
    loadChart();
    loadVideos();
    loadReels();
  }catch(e){ setStatus('\\u274c Error: '+esc(e.message), 'err'); }
  $('goBtn').disabled=false;
}
loadStatus(); loadChart(); loadVideos(); loadReels();
</script>
</body></html>`;

export default {
  async fetch(request, env) {
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: CORS_HEADERS });
    }
    const u = new URL(request.url);
    if (u.pathname === "/" || u.pathname === "/index.html") {
      return new Response(HTML, { headers: { "Content-Type": "text/html; charset=utf-8" } });
    }
    if (u.pathname === "/api/trend-chart") {
      const per = Number(u.searchParams.get("videos_per_day") || 3);
      return json({
        timezone: "Asia/Kolkata",
        videos_per_day: per,
        weekly_chart: Object.keys(TREND_CHART).map(k => ({ weekday: Number(k), ...TREND_CHART[k] })),
        next_slots_preview: nextTrendSlots(Math.max(3, per * 3), per, new Set())
      });
    }
    if (u.pathname === "/api/instagram/status") {
      try {
        const account = await getInstagramAccount(env);
        return json({ authenticated: true, account });
      } catch (e) {
        return json({ authenticated: false, error: String(e.message || e) });
      }
    }
    if (u.pathname === "/api/instagram/reels") {
      try {
        await getInstagramAccount(env);
        const r = await fetch(`https://graph.facebook.com/v21.0/${encodeURIComponent(env.IG_USER_ID)}/media?fields=id,caption,media_type,permalink,timestamp&limit=10&access_token=${encodeURIComponent(env.IG_ACCESS_TOKEN)}`);
        const d = await r.json();
        if (!r.ok || d.error) throw new Error(JSON.stringify(d.error || d));
        return json({ reels: d.data || [] });
      } catch (e) {
        return json({ reels: [], error: String(e.message || e) });
      }
    }
    if (u.pathname === "/api/drive-proxy") {
      try {
        const fid = u.searchParams.get("id");
        if (!fid || !/^[a-zA-Z0-9_-]{10,}$/.test(fid)) {
          return new Response("Invalid Drive file id", { status: 400 });
        }
        const driveResp = await resolveDriveStream(fid);
        const headers = new Headers();
        headers.set("Content-Type", driveResp.headers.get("content-type") || "video/mp4");
        const len = driveResp.headers.get("content-length");
        if (len) headers.set("Content-Length", len);
        return new Response(driveResp.body, { status: 200, headers });
      } catch (e) {
        return new Response(String(e.message || e), { status: 400 });
      }
    }
    if (u.pathname === "/api/youtube/status") {
      try {
        const tok = await getAccessToken(env);
        const r = await fetch("https://www.googleapis.com/youtube/v3/channels?part=snippet,statistics&mine=true", {
          headers: { Authorization: "Bearer " + tok }
        });
        const d = await r.json();
        const ch = (d.items || [])[0];
        if (!ch) return json({ authenticated: true, channel: null });
        return json({
          authenticated: true,
          channel: {
            id: ch.id,
            title: ch.snippet?.title,
            custom_url: ch.snippet?.customUrl,
            subscribers: ch.statistics?.subscriberCount,
            videos: ch.statistics?.videoCount
          }
        });
      } catch (e) {
        return json({ authenticated: false, error: String(e.message || e) });
      }
    }
    if (u.pathname === "/api/videos") {
      try {
        const tok = await getAccessToken(env);
        const cr = await fetch("https://www.googleapis.com/youtube/v3/channels?part=contentDetails&mine=true", {
          headers: { Authorization: "Bearer " + tok }
        }).then(x => x.json());
        const pid = cr.items?.[0]?.contentDetails?.relatedPlaylists?.uploads;
        if (!pid) return json({ videos: [] });
        const pr = await fetch("https://www.googleapis.com/youtube/v3/playlistItems?part=snippet,status&maxResults=15&playlistId=" + encodeURIComponent(pid), {
          headers: { Authorization: "Bearer " + tok }
        }).then(x => x.json());
        const ids = (pr.items || []).map(i => i.snippet?.resourceId?.videoId).filter(Boolean);
        if (!ids.length) return json({ videos: [] });
        const vr = await fetch("https://www.googleapis.com/youtube/v3/videos?part=snippet,status&id=" + ids.join(","), {
          headers: { Authorization: "Bearer " + tok }
        }).then(x => x.json());
        const videos = (vr.items || []).map(v => ({
          id: v.id,
          title: v.snippet?.title,
          privacy: v.status?.privacyStatus,
          publishAt: v.status?.publishAt || null
        }));
        return json({ videos });
      } catch (e) {
        return json({ videos: [], error: String(e.message || e) });
      }
    }
    if (u.pathname === "/api/videos/update-metadata" && request.method === "POST") {
      try {
        const body = await request.json();
        const vid = String(body.id || "").trim();
        if (!vid) throw new Error("Video id is required.");
        const tok = await getAccessToken(env);
        const vr = await fetch("https://www.googleapis.com/youtube/v3/videos?part=snippet&id=" + encodeURIComponent(vid), {
          headers: { Authorization: "Bearer " + tok }
        }).then(x => x.json());
        const item = (vr.items || [])[0];
        if (!item) throw new Error("Video not found on channel: " + vid);

        const snippet = {
          ...item.snippet,
          title: String(body.title || item.snippet.title).replace(/[<>]/g, "").slice(0, 100),
          description: String(body.description ?? item.snippet.description ?? "").replace(/[<>]/g, "").slice(0, 4950),
          tags: Array.isArray(body.tags) ? body.tags.map(t => String(t).trim()).filter(Boolean).slice(0, 25) : (item.snippet.tags || []),
          categoryId: item.snippet.categoryId || "20"
        };
        const upd = await fetch("https://www.googleapis.com/youtube/v3/videos?part=snippet", {
          method: "PUT",
          headers: { Authorization: "Bearer " + tok, "Content-Type": "application/json; charset=UTF-8" },
          body: JSON.stringify({ id: vid, snippet })
        });
        const updData = await upd.json();
        if (!upd.ok) throw new Error("YouTube metadata update failed: " + JSON.stringify(updData));
        return json({ ok: true, id: vid, title: updData.snippet?.title, tags_count: (updData.snippet?.tags || []).length });
      } catch (e) {
        return json({ error: String(e.message || e) }, 400);
      }
    }
    if (u.pathname === "/api/publish-drive" && request.method === "POST") {
      try {
        const body = await request.json();
        if (!body || !String(body.drive_url || "").trim()) {
          throw new Error("drive_url is required.");
        }
        const platforms = Array.isArray(body.platforms) && body.platforms.length ? body.platforms : ["youtube"];
        const wantYt = platforms.includes("youtube");
        const wantIg = platforms.includes("instagram");
        const tok = wantYt ? await getAccessToken(env) : null;

        // Check already scheduled publishAt timestamps & existing titles to avoid collisions/duplicates
        const booked = new Set();
        const usedTitles = new Set();
        if (wantYt) {
          try {
            const cr = await fetch("https://www.googleapis.com/youtube/v3/channels?part=contentDetails&mine=true", { headers: { Authorization: "Bearer " + tok } }).then(x => x.json());
            const pid = cr.items?.[0]?.contentDetails?.relatedPlaylists?.uploads;
            if (pid) {
              const pr = await fetch("https://www.googleapis.com/youtube/v3/playlistItems?part=snippet&maxResults=50&playlistId=" + encodeURIComponent(pid), { headers: { Authorization: "Bearer " + tok } }).then(x => x.json());
              const ids = (pr.items || []).map(i => i.snippet?.resourceId?.videoId).filter(Boolean);
              if (ids.length) {
                const vr = await fetch("https://www.googleapis.com/youtube/v3/videos?part=snippet,status&id=" + ids.join(","), { headers: { Authorization: "Bearer " + tok } }).then(x => x.json());
                for (const v of (vr.items || [])) {
                  if (v.status?.publishAt) booked.add(normalizeUtcIso(v.status.publishAt));
                  if (v.snippet?.title) usedTitles.add(String(v.snippet.title).toLowerCase());
                }
              }
            }
          } catch (e) {}
        }

        async function uploadOne(sourceUrl, fallbackHint, batchIdx = 0) {
          const seo = buildViralSeo(body.hint || fallbackHint, batchIdx, usedTitles);
          let title;
          if (body.custom_title) {
            const cleanCustom = String(body.custom_title).replace(/[<>]/g, "").trim();
            title = (usedTitles.has(cleanCustom.toLowerCase())
              ? cleanCustom.slice(0, 88) + " (Part " + (batchIdx + 1) + ")"
              : cleanCustom).slice(0, 100);
          } else {
            title = seo.title;
          }
          usedTitles.add(title.toLowerCase());
          const tags = body.custom_tags ? body.custom_tags.split(",").map(s => s.trim()).filter(Boolean).slice(0, 20) : seo.tags;

          let privacyStatus = "private";
          let publishAt = null;
          let publishAtLocal = null;
          let ytId = null;
          let ytUrl = null;
          let igId = null;
          let igUrl = null;

          if (wantYt) {
            if (body.mode === "public") privacyStatus = "public";
            else if (body.mode === "schedule") {
              const slot = nextTrendSlots(1, body.videos_per_day || 3, booked)[0];
              if (!slot) throw new Error("No available trend slots found in the next 30 days.");
              publishAt = slot.publish_at_utc;
              publishAtLocal = slot.publish_at_local;
            }

            const driveResp = await resolveDriveStream(sourceUrl);
            const contentLen = driveResp.headers.get("content-length");

            const ytMeta = {
              snippet: { title, description: seo.description, tags, categoryId: "20" },
              status: { privacyStatus, selfDeclaredMadeForKids: false, ...(publishAt ? { publishAt } : {}) }
            };
            const initHeaders = {
              Authorization: "Bearer " + tok,
              "Content-Type": "application/json; charset=UTF-8",
              "X-Upload-Content-Type": "video/mp4"
            };
            if (contentLen) initHeaders["X-Upload-Content-Length"] = contentLen;

            const initResp = await fetch("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status", {
              method: "POST",
              headers: initHeaders,
              body: JSON.stringify(ytMeta)
            });
            if (!initResp.ok) throw new Error("YouTube upload init failed: " + await initResp.text());
            const uploadUrl = initResp.headers.get("location");
            if (!uploadUrl) throw new Error("YouTube did not return resumable upload location.");

            const putHeaders = { "Content-Type": "video/mp4" };
            if (contentLen) putHeaders["Content-Length"] = contentLen;
            const putResp = await fetch(uploadUrl, { method: "PUT", headers: putHeaders, body: driveResp.body });
            const upData = await putResp.json();
            if (!putResp.ok || !upData.id) throw new Error("YouTube upload failed: " + JSON.stringify(upData));
            ytId = upData.id;
            ytUrl = "https://youtu.be/" + upData.id;
          }

          if (wantIg) {
            const fid = extractDriveFileId(sourceUrl);
            const igVideoUrl = fid ? `${u.origin}/api/drive-proxy?id=${encodeURIComponent(fid)}` : sourceUrl;
            const igCaption = `${title}\n\n${seo.description}`;
            const igRes = await publishInstagramReel(env, igVideoUrl, igCaption);
            igId = igRes.id;
            igUrl = igRes.url;
          }

          return {
            ok: true,
            id: ytId || igId,
            url: ytUrl,
            instagram_id: igId,
            instagram_url: igUrl,
            title,
            privacy: wantYt ? privacyStatus : "instagram",
            publish_at_utc: publishAt,
            publish_at_local: publishAtLocal
          };
        }

        const folderId = extractDriveFolderId(body.drive_url);
        if (folderId) {
          const count = Math.max(1, Math.min(5, Number(body.max_videos || body.videos_per_day || 3)));
          const files = await listDriveFolderVideos(folderId, count);
          const uploaded = [];
          const errors = [];
          for (let idx = 0; idx < files.length; idx++) {
            const f = files[idx];
            try {
              const res = await uploadOne(f.id, f.name.replace(/\.[^.]+$/, ""), idx);
              uploaded.push(res);
            } catch (err) {
              errors.push(f.name + ": " + String(err.message || err));
            }
          }
          if (!uploaded.length) {
            throw new Error("All folder uploads failed: " + errors.join("; "));
          }
          return json({ ok: true, batch: true, uploaded, errors });
        }

        return json(await uploadOne(body.drive_url, ""));
      } catch (e) {
        return json({ error: String(e.message || e) }, 400);
      }
    }
    return new Response("Not Found", { status: 404 });
  }
};
