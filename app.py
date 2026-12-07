import copy
import os
import threading
import time
import uuid
from flask import Flask, jsonify, redirect, render_template_string, request, send_from_directory
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 60 * 1024 * 1024  # 60 MB max video upload

UPLOAD_DIR = "/tmp/biennale_uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)
ALLOWED_VIDEO_EXTS = {".mp4", ".webm", ".ogg", ".mov"}

# --- EDIT THESE BEFORE UPLOADING ---
ADMIN_PIN = "2026"
STREAM_PREFIX = "cvv_biennale_2026_x9k"  # Change to any unique secret word
# -----------------------------------

LOCK = threading.Lock()

CAM_ORDER = ["main", "1", "2", "3", "4", "5"]
CAM_NAMES = {
    "main": "Chinmaya Main",
    "1": "School 1",
    "2": "School 2",
    "3": "School 3",
    "4": "School 4",
    "5": "School 5",
}

DEFAULT_CONFIG = {
    "mode": "welcome",  # welcome | cameras | video | break
    "cam_layout": "main_plus_rotate",  # grid | main_spotlight | main_plus_rotate | rotate_full
    "active_cams": ["main", "1", "2", "3", "4", "5"],
    "rotate_seconds": 12,
    "pin_main_in_rotate": True,
    "welcome_school": "CHINMAYA VIDYALAYA • VADUTHALA",
    "welcome_title": "Children's Biennale 2026",
    "welcome_subtitle": "Celebrating Creativity, Culture & Young Visionaries",
    "break_title": "We'll Be Right Back",
    "break_subtitle": "Short intermission — explore the exhibits across campus",
    "break_until": 0,  # Unix timestamp (0 = no countdown)
    "video_url": "",
    "video_muted": True,
}

GLOBAL_CONFIG = copy.deepcopy(DEFAULT_CONFIG)
TVS = {}  # tv_id -> {"id", "name", "last_seen", "override", "config"}
TV_COUNTER = 0


def check_pin():
    pin = request.headers.get("X-Admin-Pin") or request.args.get("pin") or ""
    if not pin and request.is_json:
        body = request.get_json(silent=True) or {}
        pin = str(body.get("pin", ""))
    elif not pin:
        pin = str(request.form.get("pin", ""))
    return str(pin).strip() == ADMIN_PIN


def sanitize_config(raw, base):
    cfg = copy.deepcopy(base)
    if raw.get("mode") in ("welcome", "cameras", "video", "break"):
        cfg["mode"] = raw["mode"]
    if raw.get("cam_layout") in ("grid", "main_spotlight", "main_plus_rotate", "rotate_full"):
        cfg["cam_layout"] = raw["cam_layout"]
    if "active_cams" in raw and isinstance(raw["active_cams"], list):
        valid = [str(c) for c in raw["active_cams"] if str(c) in CAM_NAMES]
        cfg["active_cams"] = [c for c in CAM_ORDER if c in valid]
    if "rotate_seconds" in raw:
        try:
            cfg["rotate_seconds"] = max(4, min(120, int(raw["rotate_seconds"])))
        except (ValueError, TypeError):
            pass
    if "pin_main_in_rotate" in raw:
        cfg["pin_main_in_rotate"] = bool(raw["pin_main_in_rotate"])
    for key, limit in (
        ("welcome_school", 80),
        ("welcome_title", 90),
        ("welcome_subtitle", 160),
        ("break_title", 90),
        ("break_subtitle", 180),
        ("video_url", 500),
    ):
        if key in raw:
            cfg[key] = str(raw[key]).strip()[:limit]
    if "break_until" in raw:
        try:
            cfg["break_until"] = max(0, int(raw["break_until"]))
        except (ValueError, TypeError):
            pass
    if "video_muted" in raw:
        cfg["video_muted"] = bool(raw["video_muted"])
    return cfg


TV_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Chinmaya Vidyalaya — Biennale Live</title>
<style>
  :root {
    --bg: #070b14;
    --card: #101727;
    --gold: #f5b942;
    --gold-soft: rgba(245, 185, 66, 0.22);
    --text: #f8fafc;
    --muted: #94a3b8;
    --border: rgba(255, 255, 255, 0.1);
  }
  * { box-sizing: border-box; margin: 0; padding: 0; user-select: none; -webkit-user-select: none; }
  html, body {
    width: 100%; height: 100%; overflow: hidden;
    background: var(--bg); color: var(--text);
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    cursor: none;
  }

  /* Ambient glowing background */
  .ambient {
    position: fixed; inset: 0; pointer-events: none; z-index: 0;
    background:
      radial-gradient(circle at 18% 22%, rgba(245, 185, 66, 0.15), transparent 45%),
      radial-gradient(circle at 82% 78%, rgba(56, 189, 248, 0.14), transparent 48%),
      radial-gradient(circle at 50% 50%, #0d1424, #060911);
  }

  .screen {
    position: fixed; inset: 0; z-index: 1;
    display: none; width: 100vw; height: 100vh;
  }
  .screen.active { display: flex; }

  /* WELCOME SCREEN */
  #screen-welcome {
    flex-direction: column; align-items: center; justify-content: center;
    text-align: center; padding: 6vw;
  }
  .pill {
    display: inline-flex; align-items: center; gap: 10px;
    padding: 10px 24px; border-radius: 999px;
    border: 1px solid rgba(245, 185, 66, 0.45);
    background: rgba(245, 185, 66, 0.08);
    color: var(--gold); letter-spacing: 3px; font-size: clamp(13px, 1.4vw, 20px);
    font-weight: 700; text-transform: uppercase; margin-bottom: 28px;
  }
  .welcome-title {
    font-size: clamp(42px, 6.2vw, 96px); font-weight: 800; line-height: 1.08;
    background: linear-gradient(135deg, #ffffff 15%, #fde68a 60%, #f59e0b 100%);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
    margin-bottom: 22px; max-width: 1100px;
  }
  .divider {
    width: 140px; height: 4px; border-radius: 4px; margin: 0 auto 24px;
    background: linear-gradient(90deg, transparent, var(--gold), transparent);
  }
  .welcome-sub {
    font-size: clamp(18px, 2.2vw, 32px); color: #cbd5e1; font-weight: 400;
    max-width: 900px; line-height: 1.4;
  }
  .footer-tag {
    position: absolute; bottom: 32px; display: flex; align-items: center; gap: 12px;
    color: var(--muted); font-size: 15px; letter-spacing: 2px; text-transform: uppercase;
  }
  .pulse-dot {
    width: 10px; height: 10px; border-radius: 50%; background: var(--gold);
    box-shadow: 0 0 12px var(--gold); animation: pulse 2s infinite;
  }
  @keyframes pulse { 0%, 100% { opacity: 1; transform: scale(1); } 50% { opacity: 0.4; transform: scale(0.8); } }

  /* BREAK SCREEN */
  #screen-break {
    flex-direction: column; align-items: center; justify-content: center;
    text-align: center; padding: 6vw;
  }
  .break-card {
    background: rgba(16, 23, 39, 0.78);
    border: 1px solid rgba(245, 185, 66, 0.3);
    box-shadow: 0 24px 80px rgba(0, 0, 0, 0.55);
    border-radius: 28px; padding: clamp(32px, 5vw, 72px) clamp(36px, 6vw, 96px);
    max-width: 1000px; width: 100%;
  }
  .break-title {
    font-size: clamp(38px, 5.2vw, 80px); font-weight: 800; color: #fff; margin-bottom: 16px;
  }
  .break-sub {
    font-size: clamp(18px, 2vw, 30px); color: #cbd5e1; line-height: 1.45;
  }
  .countdown {
    margin-top: 32px; display: inline-block;
    font-size: clamp(44px, 6vw, 88px); font-weight: 800; letter-spacing: 4px;
    color: var(--gold); font-variant-numeric: tabular-nums;
    padding: 12px 34px; border-radius: 18px;
    background: rgba(245, 185, 66, 0.08); border: 1px solid rgba(245, 185, 66, 0.3);
  }

  /* VIDEO SCREEN */
  #screen-video { background: #000; align-items: center; justify-content: center; }
  #video-mount { width: 100vw; height: 100vh; position: relative; }
  #video-mount iframe, #video-mount video {
    width: 100%; height: 100%; border: 0; object-fit: contain; display: block;
    pointer-events: none;
  }
  .video-empty {
    width: 100%; height: 100%; display: flex; align-items: center; justify-content: center;
    font-size: 28px; color: var(--muted);
  }

  /* CAMERAS SCREEN */
  #screen-cameras { flex-direction: column; }
  .top-bar {
    height: 44px; padding: 0 18px;
    display: flex; align-items: center; justify-content: space-between;
    background: rgba(9, 13, 24, 0.94); border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }
  .brand-left { display: flex; align-items: center; gap: 12px; font-weight: 700; font-size: 15px; letter-spacing: 1px; }
  .live-chip {
    display: inline-flex; align-items: center; gap: 6px;
    background: rgba(220, 38, 38, 0.2); border: 1px solid rgba(239, 68, 68, 0.6);
    color: #fca5a5; padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 800;
  }
  .live-chip span { width: 7px; height: 7px; border-radius: 50%; background: #ef4444; animation: pulse 1.2s infinite; }
  .brand-right { display: flex; align-items: center; gap: 16px; color: var(--muted); font-size: 14px; font-weight: 600; }
  .tv-label-chip { color: var(--gold); font-size: 13px; }

  #cam-stage {
    flex: 1; display: grid; gap: 8px; padding: 8px; min-height: 0; width: 100%;
  }
  #cam-stage.layout-1 { grid-template-columns: 1fr; grid-template-rows: 1fr; }
  #cam-stage.layout-2 { grid-template-columns: 1fr 1fr; grid-template-rows: 1fr; }
  #cam-stage.layout-3 { grid-template-columns: 1fr 1fr; grid-template-rows: 1fr 1fr; }
  #cam-stage.layout-3 .tile:first-child { grid-column: span 2; }
  #cam-stage.layout-4 { grid-template-columns: 1fr 1fr; grid-template-rows: 1fr 1fr; }
  #cam-stage.layout-5 { grid-template-columns: repeat(6, 1fr); grid-template-rows: 1fr 1fr; }
  #cam-stage.layout-5 .tile:nth-child(-n+3) { grid-column: span 2; }
  #cam-stage.layout-5 .tile:nth-child(n+4) { grid-column: span 3; }
  #cam-stage.layout-6 { grid-template-columns: repeat(3, 1fr); grid-template-rows: 1fr 1fr; }

  /* Chinmaya Main Spotlight + School Sidebar */
  #cam-stage.layout-spotlight { grid-template-columns: 2.1fr 1fr; grid-auto-rows: 1fr; }
  #cam-stage.layout-spotlight .tile.is-main { grid-row: 1 / span 5; }

  /* Chinmaya Main + Single Rotating School */
  #cam-stage.layout-main-rot { grid-template-columns: 1.55fr 1fr; grid-template-rows: 1fr; }

  .tile {
    position: relative; width: 100%; height: 100%; overflow: hidden;
    border-radius: 12px; background: #0e1422;
    border: 1px solid rgba(255, 255, 255, 0.12);
  }
  .tile.is-main { border: 2px solid var(--gold); box-shadow: 0 0 24px rgba(245, 185, 66, 0.16); }
  .tile iframe { width: 100%; height: 100%; border: 0; display: block; pointer-events: none; }
  .tile-badge {
    position: absolute; left: 12px; bottom: 12px; z-index: 2;
    display: inline-flex; align-items: center; gap: 8px;
    background: rgba(7, 11, 20, 0.8); backdrop-filter: blur(6px);
    border: 1px solid rgba(255, 255, 255, 0.15);
    padding: 6px 12px; border-radius: 8px; font-size: 14px; font-weight: 700;
  }
  .tile.is-main .tile-badge { border-color: rgba(245, 185, 66, 0.65); color: #fde68a; }
  .rot-bar {
    position: absolute; left: 0; right: 0; bottom: 0; height: 4px; z-index: 3;
    background: rgba(255, 255, 255, 0.12);
  }
  .rot-fill { height: 100%; background: var(--gold); width: 0%; transition: width 0.9s linear; }
</style>
</head>
<body>
  <div class="ambient"></div>

  <!-- WELCOME -->
  <div id="screen-welcome" class="screen">
    <div class="pill" id="w-school"></div>
    <h1 class="welcome-title" id="w-title"></h1>
    <div class="divider"></div>
    <p class="welcome-sub" id="w-sub"></p>
    <div class="footer-tag"><span class="pulse-dot"></span><span>Live Campus Broadcast</span></div>
  </div>

  <!-- BREAK -->
  <div id="screen-break" class="screen">
    <div class="break-card">
      <div class="pill">Intermission</div>
      <h1 class="break-title" id="b-title"></h1>
      <p class="break-sub" id="b-sub"></p>
      <div class="countdown" id="b-timer" style="display:none;">00:00</div>
    </div>
  </div>

  <!-- VIDEO -->
  <div id="screen-video" class="screen">
    <div id="video-mount"></div>
  </div>

  <!-- CAMERAS -->
  <div id="screen-cameras" class="screen">
    <div class="top-bar">
      <div class="brand-left">
        <div class="live-chip"><span></span>LIVE</div>
        <div>CHINMAYA VIDYALAYA • CHILDREN'S BIENNALE</div>
      </div>
      <div class="brand-right">
        <span class="tv-label-chip" id="tv-name-chip"></span>
        <span id="clock"></span>
      </div>
    </div>
    <div id="cam-stage"></div>
  </div>

<script>
  // Lock TV against accidental remote clicks/context menus
  document.addEventListener("contextmenu", e => e.preventDefault());
  document.addEventListener("keydown", e => { if (e.key !== "F11") e.preventDefault(); });

  // Identify this Smart TV persistently (safe if localStorage is blocked)
  const params = new URLSearchParams(window.location.search);
  const urlTvLabel = (params.get("tv") || "").trim();
  let tvId = "";
  if (urlTvLabel) {
    tvId = "tv_" + urlTvLabel.toLowerCase().replace(/[^a-z0-9]+/g, "_");
  } else {
    try { tvId = localStorage.getItem("biennale_tv_id") || ""; } catch (e) {}
    if (!tvId) {
      tvId = "tv_" + Math.random().toString(36).slice(2, 8);
      try { localStorage.setItem("biennale_tv_id", tvId); } catch (e) {}
    }
  }

  let PREFIX = "";
  let CAM_NAMES = {};
  let currentCfg = null;
  let serverOffsetMs = 0;
  let lastVideoSig = "";

  const screens = {
    welcome: document.getElementById("screen-welcome"),
    break: document.getElementById("screen-break"),
    video: document.getElementById("screen-video"),
    cameras: document.getElementById("screen-cameras"),
  };
  const stage = document.getElementById("cam-stage");
  const videoMount = document.getElementById("video-mount");

  function showScreen(name) {
    Object.keys(screens).forEach(k => screens[k].classList.toggle("active", k === name));
    if (name !== "cameras") stage.innerHTML = "";
    if (name !== "video" && lastVideoSig) {
      videoMount.innerHTML = "";
      lastVideoSig = "";
    }
  }

  function parseVideoUrl(url) {
    if (!url) return null;
    const ytMatch = url.match(/(?:youtube\.com\/(?:watch\?v=|embed\/|shorts\/)|youtu\.be\/)([A-Za-z0-9_-]{11})/);
    if (ytMatch) return { type: "youtube", id: ytMatch[1] };
    if (/^[A-Za-z0-9_-]{11}$/.test(url)) return { type: "youtube", id: url };
    return { type: "file", src: url };
  }

  function renderVideo(cfg) {
    const sig = cfg.video_url + "|" + cfg.video_muted;
    if (sig === lastVideoSig) return;
    lastVideoSig = sig;
    videoMount.innerHTML = "";

    const parsed = parseVideoUrl(cfg.video_url);
    if (!parsed) {
      videoMount.innerHTML = '<div class="video-empty">No video link set in Admin Panel</div>';
      return;
    }
    if (parsed.type === "youtube") {
      const muteFlag = cfg.video_muted ? 1 : 0;
      const iframe = document.createElement("iframe");
      iframe.allow = "autoplay; fullscreen; encrypted-media";
      iframe.src = `https://www.youtube.com/embed/${parsed.id}?autoplay=1&mute=${muteFlag}&controls=0&loop=1&playlist=${parsed.id}&rel=0&modestbranding=1&playsinline=1`;
      videoMount.appendChild(iframe);
    } else {
      const vid = document.createElement("video");
      vid.src = parsed.src;
      vid.autoplay = true;
      vid.loop = true;
      vid.playsInline = true;
      vid.muted = !!cfg.video_muted;
      videoMount.appendChild(vid);
      vid.play().catch(() => { vid.muted = true; vid.play().catch(() => {}); });
    }
  }

  function makeTile(camId, showRotBar) {
    const tile = document.createElement("div");
    tile.className = "tile" + (camId === "main" ? " is-main" : "");
    tile.dataset.cam = camId;

    const iframe = document.createElement("iframe");
    iframe.allow = "camera;microphone;fullscreen;autoplay;";
    iframe.src = `https://vdo.ninja/?view=${encodeURIComponent(PREFIX + "_cam_" + camId)}&solo&autoplay&cleanoutput&mute&vb=2000&codec=h264&relay`; = `https://vdo.ninja/?view=${encodeURIComponent(PREFIX + "_cam_" + camId)}&solo&autoplay&cleanoutput&mute&vb=4000&scale=100`;

    const badge = document.createElement("div");
    badge.className = "tile-badge";
    badge.textContent = CAM_NAMES[camId] || camId;

    tile.appendChild(iframe);
    tile.appendChild(badge);

    if (showRotBar) {
      const bar = document.createElement("div");
      bar.className = "rot-bar";
      bar.innerHTML = '<div class="rot-fill"></div>';
      tile.appendChild(bar);
    }
    return tile;
  }

  function computeCameraView(cfg) {
    const active = cfg.active_cams || [];
    const schools = active.filter(c => c !== "main");
    const hasMain = active.includes("main");
    const dur = Math.max(4, cfg.rotate_seconds || 12);
    const nowSec = Math.floor((Date.now() + serverOffsetMs) / 1000);
    const step = Math.floor(nowSec / dur);
    const pct = Math.min(100, Math.round(((nowSec % dur) + 1) / dur * 100));

    if (active.length === 0) return { list: [], layoutClass: "layout-1", rotCam: null, pct: 0 };

    if (cfg.cam_layout === "main_spotlight") {
      if (hasMain && schools.length > 0) {
        return { list: ["main", ...schools], layoutClass: "layout-spotlight", rotCam: null, pct: 0 };
      }
      return { list: active, layoutClass: "layout-" + Math.min(6, active.length), rotCam: null, pct: 0 };
    }

    if (cfg.cam_layout === "main_plus_rotate") {
      if (hasMain && schools.length > 0) {
        const picked = schools[step % schools.length];
        return { list: ["main", picked], layoutClass: "layout-main-rot", rotCam: picked, pct };
      }
      const list = schools.length ? [schools[step % schools.length]] : ["main"];
      return { list, layoutClass: "layout-1", rotCam: list[0], pct };
    }

    if (cfg.cam_layout === "rotate_full") {
      let seq = [];
      if (cfg.pin_main_in_rotate && hasMain && schools.length > 0) {
        schools.forEach(s => { seq.push("main"); seq.push(s); });
      } else {
        seq = active.slice();
      }
      const picked = seq[step % seq.length];
      return { list: [picked], layoutClass: "layout-1", rotCam: picked, pct };
    }

    // Default: grid
    return { list: active, layoutClass: "layout-" + Math.min(6, active.length), rotCam: null, pct: 0 };
  }

  function renderCameras(cfg) {
    const view = computeCameraView(cfg);
    stage.className = view.layoutClass;

    // Remove tiles no longer needed
    Array.from(stage.children).forEach(el => {
      if (!view.list.includes(el.dataset.cam)) el.remove();
    });

    // Add missing tiles in order without reloading kept iframes
    view.list.forEach((camId, idx) => {
      let tile = stage.querySelector(`.tile[data-cam="${camId}"]`);
      const needsBar = (camId === view.rotCam);
      if (!tile) {
        tile = makeTile(camId, needsBar);
      } else {
        const badge = tile.querySelector(".tile-badge");
        if (badge) badge.textContent = CAM_NAMES[camId] || camId;
        const existingBar = tile.querySelector(".rot-bar");
        if (needsBar && !existingBar) {
          const bar = document.createElement("div");
          bar.className = "rot-bar";
          bar.innerHTML = '<div class="rot-fill"></div>';
          tile.appendChild(bar);
        } else if (!needsBar && existingBar) {
          existingBar.remove();
        }
      }
      const refNode = stage.children[idx];
      if (refNode !== tile) stage.insertBefore(tile, refNode || null);

      const fill = tile.querySelector(".rot-fill");
      if (fill) fill.style.width = view.pct + "%";
    });
  }

  function renderTick() {
    const clockEl = document.getElementById("clock");
    if (clockEl) {
      clockEl.textContent = new Date().toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    }
    if (!currentCfg) return;

    if (currentCfg.mode === "break") {
      const timerEl = document.getElementById("b-timer");
      const nowSec = Math.floor((Date.now() + serverOffsetMs) / 1000);
      if (currentCfg.break_until && currentCfg.break_until > nowSec) {
        const diff = currentCfg.break_until - nowSec;
        const mins = String(Math.floor(diff / 60)).padStart(2, "0");
        const secs = String(diff % 60).padStart(2, "0");
        timerEl.textContent = `${mins}:${secs}`;
        timerEl.style.display = "inline-block";
      } else {
        timerEl.style.display = "none";
      }
    } else if (currentCfg.mode === "cameras") {
      renderCameras(currentCfg);
    }
  }

  function applyPayload(data) {
    PREFIX = data.prefix;
    CAM_NAMES = data.cam_names;
    serverOffsetMs = (data.server_time * 1000) - Date.now();
    currentCfg = data.config;

    document.getElementById("tv-name-chip").textContent = data.tv_name || "";
    showScreen(currentCfg.mode);

    if (currentCfg.mode === "welcome") {
      document.getElementById("w-school").textContent = currentCfg.welcome_school;
      document.getElementById("w-title").textContent = currentCfg.welcome_title;
      document.getElementById("w-sub").textContent = currentCfg.welcome_subtitle;
    } else if (currentCfg.mode === "break") {
      document.getElementById("b-title").textContent = currentCfg.break_title;
      document.getElementById("b-sub").textContent = currentCfg.break_subtitle;
    } else if (currentCfg.mode === "video") {
      renderVideo(currentCfg);
    } else if (currentCfg.mode === "cameras") {
      renderCameras(currentCfg);
    }
    renderTick();
  }

  async function poll() {
    try {
      const q = new URLSearchParams({ id: tvId, label: urlTvLabel });
      const res = await fetch("/api/tv/state?" + q.toString(), { cache: "no-store" });
      if (res.ok) applyPayload(await res.json());
    } catch (e) {}
  }

  poll();
  setInterval(poll, 2000);
  setInterval(renderTick, 1000);
</script>
</body>
</html>
"""

ADMIN_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Biennale Director Control</title>
<style>
  :root {
    --bg: #0b101b; --card: #151d2e; --border: #26324a;
    --gold: #f5b942; --blue: #3b82f6; --green: #22c55e; --red: #ef4444;
    --text: #f1f5f9; --muted: #94a3b8;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 16px; background: var(--bg); color: var(--text);
    font-family: "Segoe UI", system-ui, sans-serif; max-width: 780px; margin: 0 auto;
  }
  h1 { font-size: 22px; margin: 0 0 14px; display: flex; align-items: center; justify-content: space-between; }
  .card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: 14px; padding: 14px; margin-bottom: 14px;
  }
  .label { font-size: 12px; text-transform: uppercase; letter-spacing: 1px; color: var(--muted); margin-bottom: 8px; display: block; font-weight: 700; }
  input[type="text"], input[type="password"], input[type="number"], select {
    width: 100%; padding: 10px 12px; border-radius: 9px;
    border: 1px solid var(--border); background: #0c1220; color: #fff; font-size: 15px;
    margin-bottom: 10px;
  }
  .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  .btn {
    padding: 11px 14px; border-radius: 9px; border: 0; font-weight: 700;
    font-size: 14px; cursor: pointer; background: var(--blue); color: #fff;
  }
  .btn.gold { background: var(--gold); color: #111; }
  .btn.green { background: #16a34a; }
  .btn.red { background: #dc2626; }
  .btn.gray { background: #334155; }
  .btn.sm { padding: 7px 10px; font-size: 12px; }

  .mode-tabs { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-bottom: 14px; }
  .mode-tab {
    padding: 13px 6px; border-radius: 10px; border: 2px solid var(--border);
    background: #0f1625; color: var(--muted); font-weight: 800; font-size: 13px;
    cursor: pointer; text-align: center;
  }
  .mode-tab.active { border-color: var(--gold); background: rgba(245, 185, 66, 0.14); color: #fde68a; }

  .cam-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; margin: 10px 0; }
  .cam-btn {
    padding: 13px; border-radius: 10px; border: 2px solid var(--border);
    background: #0e1523; color: #cbd5e1; font-weight: 700; font-size: 14px;
    display: flex; justify-content: space-between; align-items: center; cursor: pointer;
  }
  .cam-btn.on { background: #14532d; border-color: var(--green); color: #fff; }
  .cam-btn.main-cam.on { background: #713f12; border-color: var(--gold); color: #fef08a; }

  .tv-item {
    display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between;
    padding: 10px; border-radius: 10px; background: #0d1422; border: 1px solid var(--border);
    margin-bottom: 8px;
  }
  .dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; margin-right: 6px; }
  .dot.on { background: var(--green); }
  .dot.off { background: var(--red); }

  .toast {
    position: fixed; bottom: 16px; left: 50%; transform: translateX(-50%);
    background: #1e293b; border: 1px solid var(--gold); color: #fff;
    padding: 10px 18px; border-radius: 999px; font-size: 14px; font-weight: 700;
    display: none; z-index: 99;
  }
  .link-box {
    display: flex; justify-content: space-between; align-items: center; gap: 8px;
    background: #0c1220; padding: 8px 10px; border-radius: 8px; margin-bottom: 6px;
    font-size: 13px; word-break: break-all;
  }
  .panel { display: none; }
  .panel.active { display: block; }
  #lock-screen { max-width: 380px; margin: 12vh auto; text-align: center; }
</style>
</head>
<body>
  <div id="toast" class="toast"></div>

  <!-- PIN GATE -->
  <div id="lock-screen" class="card">
    <h2 style="margin-top:0;">Biennale Director Login</h2>
    <p style="color:#94a3b8;font-size:14px;">Enter your Admin PIN to control all Smart TVs.</p>
    <input id="login-pin" type="password" inputmode="numeric" placeholder="Admin PIN">
    <button class="btn gold" style="width:100%;" onclick="unlock()">Unlock Controller</button>
    <div id="login-err" style="color:#f87171;font-size:13px;margin-top:8px;"></div>
  </div>

  <!-- MAIN ADMIN UI -->
  <div id="app" style="display:none;">
    <h1>
      <span>Biennale Director Hub</span>
      <button class="btn sm gray" onclick="logout()">Lock</button>
    </h1>

    <!-- TARGET SELECTOR -->
    <div class="card">
      <span class="label">Who are you controlling right now?</span>
      <div class="row">
        <select id="target-select" style="flex:1;margin:0;" onchange="onTargetChange()"></select>
        <button class="btn sm gray" onclick="refreshAll()">Refresh</button>
      </div>
      <div id="override-note" style="font-size:12px;color:#fde68a;margin-top:8px;display:none;"></div>
    </div>

    <!-- SCREEN MODE TABS -->
    <div class="mode-tabs">
      <button class="mode-tab" data-mode="welcome" onclick="setMode('welcome')">Welcome</button>
      <button class="mode-tab" data-mode="cameras" onclick="setMode('cameras')">Live Cams</button>
      <button class="mode-tab" data-mode="video" onclick="setMode('video')">Video</button>
      <button class="mode-tab" data-mode="break" onclick="setMode('break')">Break</button>
    </div>

    <!-- PANEL: WELCOME -->
    <div id="panel-welcome" class="card panel">
      <span class="label">Welcome Screen Settings</span>
      <input id="w-school" type="text" placeholder="School Header">
      <input id="w-title" type="text" placeholder="Main Event Title">
      <input id="w-sub" type="text" placeholder="Subtitle / Tagline">
      <button class="btn gold" style="width:100%;" onclick="saveConfig('welcome')">Show Welcome Screen Live</button>
    </div>

    <!-- PANEL: CAMERAS -->
    <div id="panel-cameras" class="card panel">
      <span class="label">Quick Presets</span>
      <div class="row" style="margin-bottom:12px;">
        <button class="btn sm gold" onclick="applyPreset('main_only')">Chinmaya Only</button>
        <button class="btn sm" onclick="applyPreset('five_schools')">5 Schools Grid</button>
        <button class="btn sm" onclick="applyPreset('main_plus_5')">Main + 5 Schools</button>
        <button class="btn sm green" onclick="applyPreset('main_rotate')">Main + Rotate 5</button>
        <button class="btn sm gray" onclick="applyPreset('rotate_full')">Full Rotate</button>
      </div>

      <span class="label">Layout Mode</span>
      <select id="cam-layout" onchange="saveConfig('cameras')">
        <option value="grid">Grid — Show all checked cameras together</option>
        <option value="main_spotlight">Chinmaya Main Big + Checked Schools on Side</option>
        <option value="main_plus_rotate">Chinmaya Main Locked + Checked Schools Rotating</option>
        <option value="rotate_full">Full-Screen Rotation (1 camera at a time)</option>
      </select>

      <div class="row" style="margin-bottom:10px;">
        <div style="flex:1;">
          <span class="label">Rotate Every (seconds)</span>
          <input id="rot-sec" type="number" min="4" max="120" value="12" style="margin:0;">
        </div>
        <label style="display:flex;align-items:center;gap:8px;font-size:13px;padding-top:18px;">
          <input id="pin-main" type="checkbox"> Show Chinmaya between schools (Full Rotate)
        </label>
      </div>

      <span class="label">Tap Cameras ON / OFF</span>
      <div id="cam-buttons" class="cam-grid"></div>
      <button class="btn green" style="width:100%;margin-top:6px;" onclick="saveConfig('cameras')">Push Live Camera View</button>
    </div>

    <!-- PANEL: VIDEO -->
    <div id="panel-video" class="card panel">
      <span class="label">Play YouTube Link or Direct MP4 URL</span>
      <input id="v-url" type="text" placeholder="Paste YouTube link or MP4 URL here...">
      <label style="display:flex;align-items:center;gap:8px;font-size:13px;margin-bottom:12px;">
        <input id="v-muted" type="checkbox" checked> Keep Muted (recommended so Smart TVs autoplay reliably)
      </label>
      <button class="btn gold" style="width:100%;margin-bottom:14px;" onclick="saveConfig('video')">Play Video on TVs Now</button>

      <span class="label">Or Upload a Short MP4 Video (max 60 MB)</span>
      <div class="row">
        <input id="v-file" type="file" accept="video/mp4,video/webm,video/ogg" style="flex:1;color:#cbd5e1;">
        <button class="btn sm" onclick="uploadVideo()">Upload & Use</button>
      </div>
      <div style="font-size:12px;color:#94a3b8;margin-top:6px;">
        Tip: For permanent reliability even if Render restarts, upload your video as <b>Unlisted</b> on YouTube and paste its link above.
      </div>
    </div>

    <!-- PANEL: BREAK -->
    <div id="panel-break" class="card panel">
      <span class="label">Break / Intermission Screen</span>
      <input id="b-title" type="text" placeholder="Break Heading (e.g., Lunch Break)">
      <input id="b-sub" type="text" placeholder="Message for visitors">
      <span class="label">Optional Live Countdown Timer</span>
      <div class="row" style="margin-bottom:12px;">
        <button class="btn sm gray" onclick="setBreakTimer(5)">+5 Min</button>
        <button class="btn sm gray" onclick="setBreakTimer(10)">+10 Min</button>
        <button class="btn sm gray" onclick="setBreakTimer(15)">+15 Min</button>
        <button class="btn sm gray" onclick="setBreakTimer(30)">+30 Min</button>
        <button class="btn sm red" onclick="setBreakTimer(0)">No Timer</button>
      </div>
      <button class="btn gold" style="width:100%;" onclick="saveConfig('break')">Show Break Screen Now</button>
    </div>

    <!-- CONNECTED SMART TVS -->
    <div class="card">
      <div class="row" style="justify-content:space-between;margin-bottom:8px;">
        <span class="label" style="margin:0;">Connected Smart TVs (Live Status)</span>
        <button class="btn sm gray" onclick="tvAction('prune')">Remove Offline</button>
      </div>
      <div id="tv-list"></div>
    </div>

    <!-- RENAME CAMERAS -->
    <div class="card">
      <span class="label">Rename Cameras (Shows on TV badges)</span>
      <div id="cam-rename-list"></div>
      <button class="btn sm" onclick="saveCamNames()">Save Camera Names</button>
    </div>

    <!-- SHAREABLE LINKS -->
    <div class="card">
      <span class="label">Camera & TV Links (Tap Copy)</span>
      <div id="links-list"></div>
    </div>
  </div>

<script>
  let PIN = sessionStorage.getItem("biennale_pin") || "";
  let OVERVIEW = null;
  let TARGET = "global";
  let WORKING_CFG = null;
  const HOST = window.location.origin;

  function toast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.style.display = "block";
    clearTimeout(window._t);
    window._t = setTimeout(() => el.style.display = "none", 2400);
  }

  async function api(url, opts = {}) {
    opts.headers = Object.assign({ "X-Admin-Pin": PIN }, opts.headers || {});
    return fetch(url, opts);
  }

  async function unlock() {
    const input = document.getElementById("login-pin").value.trim();
    if (!input) return;
    PIN = input;
    const res = await api("/api/admin/overview");
    if (!res.ok) {
      document.getElementById("login-err").textContent = "Wrong PIN. Try again.";
      PIN = "";
      return;
    }
    sessionStorage.setItem("biennale_pin", PIN);
    document.getElementById("lock-screen").style.display = "none";
    document.getElementById("app").style.display = "block";
    OVERVIEW = await res.json();
    hydrateUI(true);
    setInterval(() => refreshAll(false), 4000);
  }

  function logout() {
    sessionStorage.removeItem("biennale_pin");
    location.reload();
  }

  async function refreshAll(syncForm = true) {
    if (!PIN) return;
    const res = await api("/api/admin/overview");
    if (!res.ok) return;
    OVERVIEW = await res.json();
    hydrateUI(syncForm);
  }

  function getTargetConfig() {
    if (TARGET === "global") return OVERVIEW.global;
    const tv = OVERVIEW.tvs.find(t => t.id === TARGET);
    if (tv && tv.override && tv.config) return tv.config;
    return OVERVIEW.global;
  }

  function hydrateUI(syncForm) {
    // Target dropdown
    const sel = document.getElementById("target-select");
    const prev = TARGET;
    sel.innerHTML = '<option value="global">ALL TVs (Global Sync)</option>';
    OVERVIEW.tvs.forEach(tv => {
      const opt = document.createElement("option");
      opt.value = tv.id;
      opt.textContent = `${tv.online ? "🟢" : "🔴"} ${tv.name}${tv.override ? " [Custom]" : " [Global]"}`;
      sel.appendChild(opt);
    });
    if (prev !== "global" && !OVERVIEW.tvs.some(t => t.id === prev)) TARGET = "global";
    sel.value = TARGET;

    const note = document.getElementById("override-note");
    if (TARGET === "global") {
      note.style.display = "none";
    } else {
      const tv = OVERVIEW.tvs.find(t => t.id === TARGET);
      note.style.display = "block";
      note.textContent = tv && tv.override
        ? `Editing ONLY "${tv.name}" (independent from Global).`
        : `Saving changes here will switch "${tv ? tv.name : TARGET}" into Custom Mode.`;
    }

    if (syncForm) {
      WORKING_CFG = JSON.parse(JSON.stringify(getTargetConfig()));
      fillFormFromConfig();
    }
    renderTvList();
    renderCamRenameAndLinks();
  }

  function fillFormFromConfig() {
    const c = WORKING_CFG;
    document.querySelectorAll(".mode-tab").forEach(b => b.classList.toggle("active", b.dataset.mode === c.mode));
    document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
    const activePanel = document.getElementById("panel-" + c.mode);
    if (activePanel) activePanel.classList.add("active");

    document.getElementById("w-school").value = c.welcome_school || "";
    document.getElementById("w-title").value = c.welcome_title || "";
    document.getElementById("w-sub").value = c.welcome_subtitle || "";
    document.getElementById("cam-layout").value = c.cam_layout || "grid";
    document.getElementById("rot-sec").value = c.rotate_seconds || 12;
    document.getElementById("pin-main").checked = !!c.pin_main_in_rotate;
    document.getElementById("v-url").value = c.video_url || "";
    document.getElementById("v-muted").checked = !!c.video_muted;
    document.getElementById("b-title").value = c.break_title || "";
    document.getElementById("b-sub").value = c.break_subtitle || "";

    renderCamButtons();
  }

  function renderCamButtons() {
    const wrap = document.getElementById("cam-buttons");
    wrap.innerHTML = "";
    OVERVIEW.cam_order.forEach(cid => {
      const isOn = WORKING_CFG.active_cams.includes(cid);
      const btn = document.createElement("button");
      btn.className = "cam-btn" + (cid === "main" ? " main-cam" : "") + (isOn ? " on" : "");
      btn.innerHTML = `<span>${OVERVIEW.cam_names[cid]}</span><span>${isOn ? "ON" : "OFF"}</span>`;
      btn.onclick = () => {
        if (isOn) WORKING_CFG.active_cams = WORKING_CFG.active_cams.filter(x => x !== cid);
        else WORKING_CFG.active_cams.push(cid);
        renderCamButtons();
        saveConfig("cameras");
      };
      wrap.appendChild(btn);
    });
  }

  function onTargetChange() {
    TARGET = document.getElementById("target-select").value;
    hydrateUI(true);
  }

  function setMode(mode) {
    WORKING_CFG.mode = mode;
    fillFormFromConfig();
    saveConfig(mode);
  }

  function applyPreset(name) {
    if (name === "main_only") {
      WORKING_CFG.cam_layout = "grid";
      WORKING_CFG.active_cams = ["main"];
    } else if (name === "five_schools") {
      WORKING_CFG.cam_layout = "grid";
      WORKING_CFG.active_cams = ["1", "2", "3", "4", "5"];
    } else if (name === "main_plus_5") {
      WORKING_CFG.cam_layout = "main_spotlight";
      WORKING_CFG.active_cams = ["main", "1", "2", "3", "4", "5"];
    } else if (name === "main_rotate") {
      WORKING_CFG.cam_layout = "main_plus_rotate";
      WORKING_CFG.active_cams = ["main", "1", "2", "3", "4", "5"];
    } else if (name === "rotate_full") {
      WORKING_CFG.cam_layout = "rotate_full";
      WORKING_CFG.active_cams = ["main", "1", "2", "3", "4", "5"];
      WORKING_CFG.pin_main_in_rotate = true;
    }
    WORKING_CFG.mode = "cameras";
    fillFormFromConfig();
    saveConfig("cameras");
  }

  function setBreakTimer(mins) {
    WORKING_CFG.break_until = mins > 0 ? Math.floor(Date.now() / 1000) + mins * 60 : 0;
    saveConfig("break");
  }

  async function saveConfig(forcedMode) {
    WORKING_CFG.mode = forcedMode || WORKING_CFG.mode;
    WORKING_CFG.welcome_school = document.getElementById("w-school").value;
    WORKING_CFG.welcome_title = document.getElementById("w-title").value;
    WORKING_CFG.welcome_subtitle = document.getElementById("w-sub").value;
    WORKING_CFG.cam_layout = document.getElementById("cam-layout").value;
    WORKING_CFG.rotate_seconds = Number(document.getElementById("rot-sec").value) || 12;
    WORKING_CFG.pin_main_in_rotate = document.getElementById("pin-main").checked;
    WORKING_CFG.video_url = document.getElementById("v-url").value.trim();
    WORKING_CFG.video_muted = document.getElementById("v-muted").checked;
    WORKING_CFG.break_title = document.getElementById("b-title").value;
    WORKING_CFG.break_subtitle = document.getElementById("b-sub").value;

    const res = await api("/api/admin/update_config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target: TARGET, config: WORKING_CFG })
    });
    if (res.ok) {
      toast(TARGET === "global" ? "Updated ALL TVs!" : "Updated Selected TV!");
      refreshAll(false);
    } else {
      toast("Update failed");
    }
  }

  async function uploadVideo() {
    const fileInput = document.getElementById("v-file");
    if (!fileInput.files.length) { toast("Pick a video file first"); return; }
    const fd = new FormData();
    fd.append("file", fileInput.files[0]);
    toast("Uploading video...");
    const res = await api("/api/admin/upload_video", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) { toast(data.error || "Upload failed"); return; }
    document.getElementById("v-url").value = data.url;
    WORKING_CFG.video_url = data.url;
    toast("Uploaded! Pushing to TVs...");
    saveConfig("video");
  }

  function renderTvList() {
    const box = document.getElementById("tv-list");
    if (!OVERVIEW.tvs.length) {
      box.innerHTML = '<div style="color:#94a3b8;font-size:13px;">No Smart TVs connected yet. Open the main site link on any TV.</div>';
      return;
    }
    box.innerHTML = "";
    OVERVIEW.tvs.forEach(tv => {
      const div = document.createElement("div");
      div.className = "tv-item";
      div.innerHTML = `
        <div>
          <span class="dot ${tv.online ? "on" : "off"}"></span>
          <b>${tv.name}</b>
          <span style="font-size:12px;color:#94a3b8;margin-left:6px;">
            (${tv.override ? "Custom: " + tv.effective_mode : "Following Global"})
          </span>
        </div>
        <div class="row">
          <button class="btn sm gray" onclick="renameTv('${tv.id}', '${tv.name.replace(/'/g, "")}')">Rename</button>
          <button class="btn sm" onclick="selectTv('${tv.id}')">Control</button>
          ${tv.override ? `<button class="btn sm green" onclick="tvAction('follow_global', '${tv.id}')">Sync Global</button>` : ""}
        </div>
      `;
      box.appendChild(div);
    });
  }

  function selectTv(id) {
    TARGET = id;
    hydrateUI(true);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  async function renameTv(id, currentName) {
    const next = prompt("Enter TV location name (e.g., User 1 - Auditorium TV):", currentName);
    if (!next || !next.trim()) return;
    await tvAction("rename", id, next.trim());
  }

  async function tvAction(action, tvId = "", name = "") {
    const res = await api("/api/admin/tv_action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, tv_id: tvId, name })
    });
    if (res.ok) { toast("Updated TV list"); refreshAll(true); }
  }

  let renameBuilt = false;
  function renderCamRenameAndLinks() {
    if (!renameBuilt) {
      renameBuilt = true;
      const rBox = document.getElementById("cam-rename-list");
      rBox.innerHTML = "";
      OVERVIEW.cam_order.forEach(cid => {
        const inp = document.createElement("input");
        inp.type = "text";
        inp.id = "cname-" + cid;
        inp.value = OVERVIEW.cam_names[cid];
        inp.placeholder = cid === "main" ? "Main School Camera" : "School " + cid;
        rBox.appendChild(inp);
      });
    }
    const lBox = document.getElementById("links-list");
    lBox.innerHTML = "";
    const addLink = (label, url) => {
      const row = document.createElement("div");
      row.className = "link-box";
      row.innerHTML = `<span><b>${label}:</b> ${url}</span><button class="btn sm gray">Copy</button>`;
      row.querySelector("button").onclick = () => { navigator.clipboard.writeText(url); toast("Copied " + label); };
      lBox.appendChild(row);
    };
    addLink("Smart TV (Auto ID)", HOST + "/");
    addLink("Named TV Example", HOST + "/?tv=Auditorium");
    OVERVIEW.cam_order.forEach(cid => addLink(OVERVIEW.cam_names[cid], `${HOST}/cam/${cid}`));
  }

  async function saveCamNames() {
    const names = {};
    OVERVIEW.cam_order.forEach(cid => {
      names[cid] = document.getElementById("cname-" + cid).value.trim() || OVERVIEW.cam_names[cid];
    });
    const res = await api("/api/admin/update_cams", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cam_names: names })
    });
    if (res.ok) { toast("Camera names saved!"); refreshAll(false); }
  }

  if (PIN) {
    document.getElementById("login-pin").value = PIN;
    unlock();
  }
</script>
</body>
</html>
"""


@app.route("/")
def tv_page():
    return render_template_string(TV_HTML)


@app.route("/admin")
def admin_page():
    return render_template_string(ADMIN_HTML)


@app.route("/cam/<cam_id>")
def return redirect(f"https://vdo.ninja/?push={STREAM_PREFIX}_cam_{cam_id}&quality=1&maxframerate=25&label={label}")(cam_id):
    if cam_id not in CAM_NAMES:
        return "Invalid camera ID (use main, 1, 2, 3, 4, or 5)", 404
    label = CAM_NAMES[cam_id].replace(" ", "_")
    return redirect(f"https://vdo.ninja/?push={STREAM_PREFIX}_cam_{cam_id}&quality=0&maxframerate=30&label={label}")


@app.route("/media/<path:filename>")
def serve_media(filename):
    return send_from_directory(UPLOAD_DIR, filename)


@app.route("/api/tv/state")
def tv_state():
    global TV_COUNTER
    tv_id = (request.args.get("id") or "tv_default").strip()[:40]
    url_label = (request.args.get("label") or "").strip()[:40]
    now = time.time()

    with LOCK:
        if tv_id not in TVS:
            TV_COUNTER += 1
            default_name = f"User {TV_COUNTER} - {url_label}" if url_label else f"User {TV_COUNTER} - Smart TV"
            TVS[tv_id] = {
                "id": tv_id,
                "name": default_name,
                "last_seen": now,
                "override": False,
                "config": None,
            }
        else:
            TVS[tv_id]["last_seen"] = now

        tv = TVS[tv_id]
        effective = tv["config"] if (tv["override"] and tv["config"]) else GLOBAL_CONFIG
        return jsonify({
            "prefix": STREAM_PREFIX,
            "cam_names": CAM_NAMES,
            "tv_name": tv["name"],
            "server_time": now,
            "config": effective,
        })


@app.route("/api/admin/overview")
def admin_overview():
    if not check_pin():
        return jsonify({"error": "Invalid PIN"}), 403
    now = time.time()
    with LOCK:
        tv_list = []
        for tv in TVS.values():
            eff = tv["config"] if (tv["override"] and tv["config"]) else GLOBAL_CONFIG
            tv_list.append({
                "id": tv["id"],
                "name": tv["name"],
                "online": (now - tv["last_seen"]) < 12,
                "override": tv["override"],
                "config": tv["config"],
                "effective_mode": eff["mode"],
            })
        return jsonify({
            "global": GLOBAL_CONFIG,
            "cam_names": CAM_NAMES,
            "cam_order": CAM_ORDER,
            "tvs": tv_list,
        })


@app.route("/api/admin/update_config", methods=["POST"])
def admin_update_config():
    if not check_pin():
        return jsonify({"error": "Invalid PIN"}), 403
    data = request.get_json(force=True)
    target = data.get("target", "global")
    raw_cfg = data.get("config", {})

    with LOCK:
        if target == "global":
            GLOBAL_CONFIG.update(sanitize_config(raw_cfg, GLOBAL_CONFIG))
        elif target in TVS:
            base = TVS[target]["config"] or GLOBAL_CONFIG
            TVS[target]["config"] = sanitize_config(raw_cfg, base)
            TVS[target]["override"] = True
        else:
            return jsonify({"error": "TV not found"}), 404
    return jsonify({"ok": True})


@app.route("/api/admin/tv_action", methods=["POST"])
def admin_tv_action():
    if not check_pin():
        return jsonify({"error": "Invalid PIN"}), 403
    data = request.get_json(force=True)
    action = data.get("action")
    tv_id = data.get("tv_id", "")

    with LOCK:
        if action == "rename" and tv_id in TVS:
            TVS[tv_id]["name"] = str(data.get("name", ""))[:50] or TVS[tv_id]["name"]
        elif action == "follow_global" and tv_id in TVS:
            TVS[tv_id]["override"] = False
            TVS[tv_id]["config"] = None
        elif action == "prune":
            now = time.time()
            dead = [k for k, v in TVS.items() if (now - v["last_seen"]) > 15]
            for k in dead:
                del TVS[k]
    return jsonify({"ok": True})


@app.route("/api/admin/update_cams", methods=["POST"])
def admin_update_cams():
    if not check_pin():
        return jsonify({"error": "Invalid PIN"}), 403
    data = request.get_json(force=True)
    incoming = data.get("cam_names", {})
    with LOCK:
        for cid in CAM_ORDER:
            if cid in incoming and str(incoming[cid]).strip():
                CAM_NAMES[cid] = str(incoming[cid]).strip()[:40]
    return jsonify({"ok": True, "cam_names": CAM_NAMES})


@app.route("/api/admin/upload_video", methods=["POST"])
def admin_upload_video():
    if not check_pin():
        return jsonify({"error": "Invalid PIN"}), 403
    if "file" not in request.files:
        return jsonify({"error": "No file selected"}), 400
    f = request.files["file"]
    ext = os.path.splitext(f.filename or "")[1].lower()
    if ext not in ALLOWED_VIDEO_EXTS:
        return jsonify({"error": "Only MP4, WebM, OGG, or MOV allowed"}), 400
    safe_name = f"{uuid.uuid4().hex[:8]}_{secure_filename(f.filename)}"
    f.save(os.path.join(UPLOAD_DIR, safe_name))
    return jsonify({"url": f"/media/{safe_name}"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
