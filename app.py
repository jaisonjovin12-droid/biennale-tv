from flask import Flask, jsonify, redirect, render_template_string, request

app = Flask(__name__)

# --- EDIT THESE BEFORE UPLOADING ---
ADMIN_PIN = "2026"
STREAM_PREFIX = "biennale_secret_9482"  # Change to any unique random word/number
CAM_NAMES = {
    "1": "Cam 1 - Main Stage",
    "2": "Cam 2 - Entrance",
    "3": "Cam 3 - Hall",
    "4": "Cam 4 - Courtyard",
    "5": "Cam 5 - Roaming",
}
# -----------------------------------

STATE = {
    "active": ["1"],
    "spotlight": False,
    "standby": "Biennale Live Feed — Starting Soon",
}

TV_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Biennale Live TV</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body { width: 100%; height: 100%; background: #090b10; color: #fff; font-family: Arial, sans-serif; overflow: hidden; }
  #grid {
    display: grid;
    width: 100vw;
    height: 100vh;
    gap: 6px;
    padding: 6px;
    background: #090b10;
  }
  #grid.count-1 { grid-template-columns: 1fr; grid-template-rows: 1fr; }
  #grid.count-2 { grid-template-columns: 1fr 1fr; grid-template-rows: 1fr; }
  #grid.count-3 { grid-template-columns: 1fr 1fr; grid-template-rows: 1fr 1fr; }
  #grid.count-3 .tile:first-child { grid-column: span 2; }
  #grid.count-4 { grid-template-columns: 1fr 1fr; grid-template-rows: 1fr 1fr; }
  #grid.count-5 { grid-template-columns: repeat(6, 1fr); grid-template-rows: 1fr 1fr; }
  #grid.count-5 .tile:nth-child(-n+3) { grid-column: span 2; }
  #grid.count-5 .tile:nth-child(n+4) { grid-column: span 3; }

  /* Spotlight mode: 1st active camera big on left, rest stacked on right */
  #grid.spotlight { grid-template-columns: 2.3fr 1fr; grid-auto-rows: 1fr; }
  #grid.spotlight .tile { grid-column: auto !important; }
  #grid.spotlight .tile:first-child { grid-row: 1 / span 4; }

  .tile {
    position: relative;
    width: 100%;
    height: 100%;
    background: #121620;
    border-radius: 8px;
    overflow: hidden;
    border: 1px solid #232a3a;
  }
  .tile iframe { width: 100%; height: 100%; border: 0; display: block; }
  .badge {
    position: absolute;
    left: 10px;
    bottom: 10px;
    background: rgba(0, 0, 0, 0.72);
    padding: 5px 10px;
    border-radius: 6px;
    font-size: 14px;
    font-weight: bold;
    pointer-events: none;
  }
  #standby {
    position: fixed;
    inset: 0;
    display: none;
    align-items: center;
    justify-content: center;
    text-align: center;
    padding: 40px;
    font-size: 42px;
    font-weight: bold;
    background: radial-gradient(circle at center, #182033, #090b10);
  }
</style>
</head>
<body>
  <div id="grid"></div>
  <div id="standby"></div>

<script>
  const PREFIX = {{ prefix | tojson }};
  const CAM_NAMES = {{ cam_names | tojson }};
  const grid = document.getElementById("grid");
  const standbyEl = document.getElementById("standby");
  let lastSig = "";

  function makeTile(id) {
    const tile = document.createElement("div");
    tile.className = "tile";
    tile.dataset.cam = id;

    const iframe = document.createElement("iframe");
    iframe.allow = "camera;microphone;fullscreen;display-capture;autoplay;";
    iframe.src = `https://vdo.ninja/?view=${encodeURIComponent(PREFIX + "_cam" + id)}&solo&autoplay&cleanoutput&mute`;

    const badge = document.createElement("div");
    badge.className = "badge";
    badge.textContent = CAM_NAMES[id] || ("Cam " + id);

    tile.appendChild(iframe);
    tile.appendChild(badge);
    return tile;
  }

  function applyState(data) {
    const sig = JSON.stringify(data);
    if (sig === lastSig) return;
    lastSig = sig;

    const active = data.active || [];
    if (active.length === 0) {
      grid.innerHTML = "";
      grid.style.display = "none";
      standbyEl.textContent = data.standby || "Standby";
      standbyEl.style.display = "flex";
      return;
    }

    standbyEl.style.display = "none";
    grid.style.display = "grid";

    // Remove cameras that were turned off
    Array.from(grid.children).forEach(el => {
      if (!active.includes(el.dataset.cam)) el.remove();
    });

    // Insert newly enabled cameras in order without reloading active ones
    active.forEach(id => {
      if (grid.querySelector(`.tile[data-cam="${id}"]`)) return;
      const tile = makeTile(id);
      const nextEl = Array.from(grid.children).find(el => Number(el.dataset.cam) > Number(id));
      if (nextEl) grid.insertBefore(tile, nextEl);
      else grid.appendChild(tile);
    });

    grid.className = "";
    if (data.spotlight && active.length >= 2) {
      grid.classList.add("spotlight");
    } else {
      grid.classList.add("count-" + active.length);
    }
  }

  async function poll() {
    try {
      const res = await fetch("/api/state", { cache: "no-store" });
      if (res.ok) applyState(await res.json());
    } catch (e) {}
  }

  poll();
  setInterval(poll, 2000);
</script>
</body>
</html>
"""

ADMIN_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Biennale TV Controller</title>
<style>
  body { background: #0f131c; color: #f1f5f9; font-family: Arial, sans-serif; padding: 18px; max-width: 520px; margin: 0 auto; }
  h2 { margin-bottom: 12px; }
  .card { background: #1a2130; padding: 14px; border-radius: 12px; margin-bottom: 14px; }
  label { display: block; font-size: 13px; color: #94a3b8; margin-bottom: 6px; }
  input { width: 100%; padding: 10px; border-radius: 8px; border: 1px solid #334155; background: #0f131c; color: #fff; font-size: 16px; box-sizing: border-box; }
  .cams { display: grid; gap: 10px; }
  .cam-btn {
    padding: 16px; border-radius: 10px; border: 2px solid #334155;
    background: #111827; color: #cbd5e1; font-size: 16px; font-weight: bold;
    cursor: pointer; text-align: left; display: flex; justify-content: space-between;
  }
  .cam-btn.on { background: #14532d; border-color: #22c55e; color: #fff; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; }
  .action-btn {
    flex: 1; padding: 12px; border-radius: 8px; border: 0;
    background: #2563eb; color: #fff; font-weight: bold; font-size: 14px; cursor: pointer;
  }
  .action-btn.gray { background: #334155; }
  .action-btn.red { background: #b91c1c; }
  .status { font-size: 14px; color: #38bdf8; min-height: 20px; margin-top: 8px; }
  .links a { display: block; color: #60a5fa; margin: 6px 0; word-break: break-all; font-size: 14px; }
</style>
</head>
<body>
  <h2>TV Screen Controller</h2>

  <div class="card">
    <label>Admin PIN</label>
    <input id="pin" type="password" inputmode="numeric" placeholder="Enter PIN">
  </div>

  <div class="card">
    <label>Tap cameras to turn ON or OFF on the TVs</label>
    <div class="cams" id="cams"></div>
    <div class="status" id="status"></div>
  </div>

  <div class="card">
    <label>Quick Layouts</label>
    <div class="row">
      <button class="action-btn" onclick="setPreset(['1','2','3','4','5'])">All 5</button>
      <button class="action-btn gray" id="spotBtn" onclick="toggleSpotlight()">Spotlight: OFF</button>
      <button class="action-btn red" onclick="setPreset([])">Clear (0)</button>
    </div>
  </div>

  <div class="card">
    <label>Standby Text (shown when 0 screens are ON)</label>
    <div class="row">
      <input id="standby" type="text" placeholder="Welcome to the Biennale">
      <button class="action-btn" style="flex:0 0 auto;" onclick="save()">Update</button>
    </div>
  </div>

  <div class="card links">
    <label>Send these links to your 5 camera friends</label>
    {% for cid, name in cam_names.items() %}
      <a href="/cam/{{ cid }}" target="_blank">{{ name }}: {{ host }}cam/{{ cid }}</a>
    {% endfor %}
  </div>

<script>
  const CAM_NAMES = {{ cam_names | tojson }};
  let state = { active: [], spotlight: false, standby: "" };

  function render() {
    const wrap = document.getElementById("cams");
    wrap.innerHTML = "";
    Object.keys(CAM_NAMES).forEach(id => {
      const isOn = state.active.includes(id);
      const btn = document.createElement("button");
      btn.className = "cam-btn" + (isOn ? " on" : "");
      btn.innerHTML = `<span>${CAM_NAMES[id]}</span><span>${isOn ? "ON" : "OFF"}</span>`;
      btn.onclick = () => {
        if (isOn) state.active = state.active.filter(x => x !== id);
        else state.active.push(id);
        state.active.sort((a, b) => Number(a) - Number(b));
        render();
        save();
      };
      wrap.appendChild(btn);
    });
    document.getElementById("spotBtn").textContent = "Spotlight: " + (state.spotlight ? "ON" : "OFF");
  }

  function setPreset(list) {
    state.active = list;
    render();
    save();
  }

  function toggleSpotlight() {
    state.spotlight = !state.spotlight;
    render();
    save();
  }

  async function save() {
    const pin = document.getElementById("pin").value.trim();
    const status = document.getElementById("status");
    state.standby = document.getElementById("standby").value;
    if (!pin) { status.textContent = "Enter your Admin PIN first."; return; }
    const res = await fetch("/api/update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin, ...state })
    });
    status.textContent = res.ok ? `Updated TVs (${state.active.length} active)` : "Wrong PIN!";
  }

  async function load() {
    const res = await fetch("/api/state");
    state = await res.json();
    document.getElementById("standby").value = state.standby || "";
    render();
  }
  load();
</script>
</body>
</html>
"""


@app.route("/")
def tv():
    return render_template_string(TV_HTML, prefix=STREAM_PREFIX, cam_names=CAM_NAMES)


@app.route("/admin")
def admin():
    return render_template_string(ADMIN_HTML, cam_names=CAM_NAMES, host=request.host_url)


@app.route("/cam/<cam_id>")
def camera_redirect(cam_id):
    if cam_id not in CAM_NAMES:
        return "Invalid camera number (use 1 to 5)", 404
    url = f"https://vdo.ninja/?push={STREAM_PREFIX}_cam{cam_id}&quality=1&label=Cam{cam_id}"
    return redirect(url)


@app.route("/api/state")
def get_state():
    return jsonify(STATE)


@app.route("/api/update", methods=["POST"])
def update_state():
    data = request.get_json(force=True)
    if str(data.get("pin", "")) != ADMIN_PIN:
        return jsonify({"error": "Invalid PIN"}), 403
    active = [str(c) for c in data.get("active", []) if str(c) in CAM_NAMES]
    STATE["active"] = sorted(set(active), key=int)
    STATE["spotlight"] = bool(data.get("spotlight", False))
    if "standby" in data:
        STATE["standby"] = str(data["standby"])[:120]
    return jsonify(STATE)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)