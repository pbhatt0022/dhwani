// Phone visual-confirmation node (plan section 6): getUserMedia + ROI frame-difference
// + Battery Status API + Wake Lock + WebSocket cue handling. Pure JS, no ML dependency.
// ROI = central 60% of the frame; SCALE kept in sync with pc_vision_fallback.py.
const SCALE = 5.0, W = 320, H = 240;
let reference = null, ws = null, battery = null;

const $ = id => document.getElementById(id);
const log = m => {
  $("log").textContent = new Date().toTimeString().slice(0, 8) + " " + m + "\n"
    + $("log").textContent.slice(0, 2000);
};

async function startCamera(){
  try {
    const stream = await navigator.mediaDevices.getUserMedia({video: {facingMode: "environment"}});
    $("video").srcObject = stream;
    $("saveRef").disabled = false;
    log("camera started — frame the machine inside the green box, then save the reference");
  } catch (e) {
    log("camera failed: " + e + " — getUserMedia needs HTTPS or localhost (see docs/hardware_setup.md)");
  }
  if (navigator.wakeLock) try { await navigator.wakeLock.request("screen"); } catch (e) {}
}

function grabROI(){
  const c = $("work"); c.width = W; c.height = H;
  const ctx = c.getContext("2d", {willReadFrequently: true});
  ctx.drawImage($("video"), 0, 0, W, H);
  const d = ctx.getImageData(W * 0.2, H * 0.2, W * 0.6, H * 0.6).data;
  const g = new Float32Array(d.length / 4);
  for (let i = 0; i < g.length; i++) g[i] = (d[i*4] + d[i*4+1] + d[i*4+2]) / 3;
  return g;
}

function diffScore(){
  if (!reference) return null;
  const cur = grabROI();
  let s = 0;
  for (let i = 0; i < cur.length; i++) s += Math.abs(cur[i] - reference[i]);
  return Math.min(1, (s / cur.length / 255) * SCALE);
}

function setVerdict(cls, word, detail){
  const v = $("verdict");
  v.className = cls;
  v.innerHTML = word + "<small>" + detail + "</small>";
  v.classList.remove("pulse");
  void v.offsetWidth;   // restart the one-shot pulse
  v.classList.add("pulse");
}

async function onCue(cue){
  const score = diffScore();
  const ev = {
    event_id: cue.event_id,
    machine_id: cue.machine_id,
    timestamp: new Date().toISOString(),
    source_device: "snapdragon_phone",
    device_role: "visual_confirmation_node",
    modality: "vision",
    placement: "phone",
    vision_score: score === null ? 0 : +score.toFixed(2),
    label: score === null ? "no_reference" : (score >= 0.6 ? "visible_change" : "no_visible_change"),
    battery_percent: battery,
    status: score !== null && score >= 0.6 ? "confirmed" : "not_confirmed",
    reason: score === null ? "No healthy reference saved yet"
                           : "ROI difference vs healthy reference: " + score.toFixed(2),
  };
  await fetch("/api/events", {method: "POST", headers: {"Content-Type": "application/json"},
                              body: JSON.stringify(ev)});
  if (score === null)
    setVerdict("", "NO REFERENCE", "tap Save healthy reference first");
  else if (score >= 0.6)
    setVerdict("v-change", "VISIBLE CHANGE ⚠", "vision score " + score.toFixed(2) + " — reported to AI PC");
  else
    setVerdict("v-ok", "NO VISIBLE CHANGE ✓", "vision score " + score.toFixed(2) + " — reported to AI PC");
  log(`cue ${cue.event_id}: vision_score ${ev.vision_score} (${ev.label})`);
}

function connect(){
  ws = new WebSocket((location.protocol === "https:" ? "wss" : "ws") + "://" + location.host + "/ws/phone");
  ws.onopen = () => { $("status").textContent = "Connected to AI PC hub"; };
  ws.onmessage = e => { const m = JSON.parse(e.data); if (m.type === "cue") onCue(m); };
  ws.onclose = () => { $("status").textContent = "Reconnecting…"; setTimeout(connect, 1500); };
}

async function heartbeat(){
  await fetch("/api/heartbeat", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({device: "phone", battery_percent: battery, source: "battery_status_api"})});
}

$("start").onclick = startCamera;
$("saveRef").onclick = () => {
  reference = grabROI();
  setVerdict("v-ok", "REFERENCE SAVED", "watching for inspection cues");
  log("healthy reference saved");
};
if (navigator.getBattery)
  navigator.getBattery().then(b => {
    battery = Math.round(b.level * 100);
    b.addEventListener("levelchange", () => { battery = Math.round(b.level * 100); });
  });
connect();
setInterval(() => { if (ws && ws.readyState === 1) ws.send("ping"); }, 20000);
setInterval(heartbeat, 30000);
setTimeout(heartbeat, 3000);
