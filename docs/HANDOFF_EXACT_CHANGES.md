# Exact Code Changes Handoff

This file captures the exact code blocks that were changed during this session,
grouped by file.

## 1. `pc_orchestrator/api_server.py`

### Added UI translation cache near app state

```python
state = {
    "placement": "phone",
    "language": ALERT_LANGUAGE,   # current alert language (see /api/language)
    "phone": {"battery": 100, "battery_source": "unknown", "last_seen": 0.0},
    "uno_q": {"last_seen": 0.0},
    "playground": {"last_seen": 0.0},
    "consecutive_anomalies": {},  # machine_id -> count
    "pending": {},                # event_id -> sensor event awaiting visual confirmation
    "vib_score": {},              # machine_id -> latest vibration anomaly score
    "vib_event": {},              # machine_id -> latest vibration event
    "hsp_score": {},              # machine_id -> latest heat/sound/power anomaly score
    "hsp_event": {},              # machine_id -> latest heat/sound/power event (for context)
    "hsp_forecast": {},           # machine_id -> latest LSTM forecast verdict
    "fusion": {},                 # machine_id -> latest fusion result
    "last_voice": {},             # machine_id -> latest voice_alert event
    "fleet_ready": False,         # workflow-fleet PM analysis warmed up
}
ui_translation_cache = {}          # (language, english_text) -> translated_text
```

### Added Sarvam-backed batch translation endpoint

```python
@app.get("/api/languages")
async def get_languages():
    """Supported alert languages, the one currently active, and which voice
    provider is live (the pages use sarvam_configured to decide between server
    STT and the browser's own speech recognition)."""
    return {"languages": voice_alerts.LANGUAGES, "current": state["language"],
            "provider": voice_alerts.get_provider().name,
            "sarvam_configured": bool(os.environ.get("SARVAM_API_KEY"))}


@app.post("/api/language")
async def set_language(request: Request):
    """Switch the regional alert language at runtime (dashboard language button)."""
    body = await request.json()
    lang = (body.get("language") or "").lower()
    if lang not in voice_alerts.LANGUAGES:
        return {"ok": False, "error": f"unsupported language '{lang}'",
                "supported": list(voice_alerts.LANGUAGES)}
    state["language"] = lang
    await _send_all(dash_clients, status_snapshot())  # sync every open dashboard
    return {"ok": True, "language": lang,
            "language_name": voice_alerts.LANGUAGES[lang]}


@app.post("/api/translate/batch")
async def translate_batch(request: Request):
    """Translate a batch of short UI strings to the selected language using the
    configured voice provider (Sarvam when configured)."""
    body = await request.json()
    lang = (body.get("language") or state["language"] or "en").lower()
    if lang not in voice_alerts.LANGUAGES:
        return {"ok": False, "error": f"unsupported language '{lang}'"}
    texts = body.get("texts") or []
    if not isinstance(texts, list):
        return {"ok": False, "error": "texts_must_be_list"}

    clean = []
    for t in texts:
        if not isinstance(t, str):
            continue
        s = " ".join(t.split())
        if not s or len(s) > 220:
            continue
        clean.append(s)
    # preserve order while deduping
    clean = list(dict.fromkeys(clean))[:240]
    if not clean or lang == "en":
        return {"ok": True, "language": lang,
                "translations": {t: t for t in clean}}

    provider = voice_alerts.get_provider()
    sem = asyncio.Semaphore(6)

    async def _translate_one(text: str):
        key = (lang, text)
        if key in ui_translation_cache:
            return text, ui_translation_cache[key]
        async with sem:
            translated = await asyncio.to_thread(
                provider.translate,
                voice_alerts.Alert(machine="plant", message_id="",
                                   language=lang, raw_english=text),
            )
        translated = translated or text
        ui_translation_cache[key] = translated
        return text, translated

    pairs = await asyncio.gather(*(_translate_one(t) for t in clean))
    return {"ok": True, "language": lang,
            "provider": provider.name,
            "translations": {k: v for k, v in pairs}}
```

### Updated voicebot ask route for fast mode

```python
@app.post("/api/voicebot/ask")
async def voicebot_ask(request: Request):
    """Interactive voicebot. Send audio (Content-Type: audio/*, raw body) for
    Sarvam speech-to-text, or JSON {"text": ...} — then the question is answered
    from live fleet state, translated to the active language, and spoken via the
    configured TTS. Returns the answer + audio URL and broadcasts a voicebot_qa
    event so every open dashboard sees the exchange."""
    ctype = request.headers.get("content-type", "")
    language = request.query_params.get("language") or state["language"]
    fast_tts = str(request.query_params.get("fast", "0")).lower() in ("1", "true", "yes", "on")
    provider = voice_alerts.get_provider()
    question = None
    if ctype.startswith("audio/"):
        audio = await request.body()
        stt = getattr(provider, "transcribe", None)
        result = await asyncio.to_thread(stt, audio, ctype) if stt else None
        if not result or not result.get("transcript"):
            return {"ok": False, "error": "stt_unavailable",
                    "detail": "Sarvam STT not configured (set SARVAM_API_KEY); "
                              "the page falls back to browser speech recognition."}
        question = result["transcript"].strip()
    else:
        body = await request.json()
        question = (body.get("text") or "").strip()
        language = body.get("language") or language
    if not question:
        return {"ok": False, "error": "empty_question"}

    snaps = [machine_snapshot(m) for m in _known_machines()]
    brain, mid, answer_en = "rules", None, None
    slm = await asyncio.to_thread(slm_agent.answer, question, snaps)
    if slm and slm.get("answer_en"):
        answer_en = slm["answer_en"]
        mid = slm.get("machine_id")
        brain = f"slm:{slm['model']}"
    if not answer_en:
        mid, answer_en = _answer_question(question)

    answer = answer_en
    if language != "en":
        answer = await asyncio.to_thread(provider.translate, voice_alerts.Alert(
            machine=machine_label(mid or "plant"), message_id="",
            language=language, raw_english=answer_en))
    audio_url = None
    if not fast_tts:
        fname = f"qa_{int(time.time() * 1000)}.wav"
        audio_path = await asyncio.to_thread(
            provider.speak, answer, language, str(_AUDIO_DIR / fname))
        audio_url = f"/audio/{fname}" if audio_path else None
    payload = {
        "ok": True, "question": question, "answer": answer,
        "answer_english": answer_en, "machine_id": mid,
        "language": language,
        "language_name": voice_alerts.LANGUAGES.get(language, language),
        "provider": provider.name, "brain": brain, "audio_url": audio_url,
        "fast_tts": bool(fast_tts),
    }
    await publish({
        "event_type": "voicebot_qa", "machine_id": mid or "fleet",
        "timestamp": now_iso(), "source_device": "snapdragon_ai_pc",
        "device_role": "voicebot",
        "question": question, "answer": answer, "language": language,
        "provider": provider.name, "brain": brain, "audio_url": audio_url,
    })
    return payload
```

## 2. `pc_orchestrator/fleet_stream.py`

### Added real anomalous sample loader and persistent live anomaly override

```python
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from . import csv_analysis, final_detector

CHANNELS = final_detector.CHANNELS
FAULT_START_IDX = 22176            # benchmark fault onset (last 14 of 91 days)
LEAD_DAYS = 4                      # start streaming this many days earlier
ROWS_PER_DAY = final_detector.ROWS_PER_DAY
TRAIL = 2 * ROWS_PER_DAY           # rolling status window (2 days)
T0 = datetime(2025, 3, 1)          # fleet epoch (5-min packets)
DEMO_ANOMALOUS_FANS = {"fan_01", "fan_05"}


def _load_demo_anomaly_samples():
    """Load highly anomalous sample rows to drive the two demo fans.
    We replay only rows marked anomalous so the stream looks realistic while
    staying in persistent alert mode."""
    base = Path(__file__).resolve().parent.parent / "dashboard" / "fleet_data"
    source_files = {
        "fan_01": "fan_067_mumbai_humid.csv",
        "fan_05": "fan_020_reykjavik_cold.csv",
    }
    out = {}
    for mid, fname in source_files.items():
        path = base / fname
        if not path.exists():
            continue
        df = pd.read_csv(path)
        cols = [c for c in CHANNELS if c in df.columns]
        if len(cols) != len(CHANNELS):
            continue
        if "is_anomaly" in df.columns:
            sample = df.loc[df["is_anomaly"] == 1, CHANNELS]
        else:
            sample = pd.DataFrame(columns=CHANNELS)
        if sample.empty:
            sample = df[CHANNELS].tail(min(512, len(df)))
        out[mid] = sample.to_numpy(dtype=np.float32)
    return out


DEMO_ANOMALY_SAMPLES = _load_demo_anomaly_samples()
```

```python
def _apply_demo_anomaly_override(payload: dict) -> None:
    """Force a couple of demo machines to stay fully anomalous in the replay.
    This is a lightweight demo override so the floor view keeps two fans in a
    perpetual alert state instead of fading in and out with the benchmark data."""
    mid = payload.get("machine_id")
    if mid not in DEMO_ANOMALOUS_FANS:
        return
    n = int(payload["score"].shape[0])
    t = np.arange(n, dtype=np.float32)

    payload["status"] = np.full(payload["status"].shape, 2, dtype=np.int8)
    # Keep both machines constantly anomalous, but with realistic live variation.
    live_score = 0.90 + 0.06 * np.sin(0.11 * t) + 0.03 * np.sin(0.037 * t + 1.3)
    payload["score"] = np.clip(live_score, 0.78, 0.99).astype(np.float32)
    payload["flags"] = np.ones(payload["flags"].shape, dtype=np.int8)
    payload["spike"] = np.ones(payload["spike"].shape, dtype=np.int8)
    if "channel_flags" in payload:
        payload["channel_flags"] = np.ones(payload["channel_flags"].shape, dtype=np.int8)
    if "values" in payload:
        src_rows = DEMO_ANOMALY_SAMPLES.get(mid)
        if src_rows is not None and len(src_rows) > 0:
            idx = (np.arange(n, dtype=np.int64) % len(src_rows))
            src = src_rows[idx].astype(np.float32, copy=True)
        else:
            src = payload["values"].astype(np.float32, copy=True)
        src[:, 0] = src[:, 0] * 1.30 + 140.0 + 55.0 * np.sin(0.10 * t)
        src[:, 1] = np.maximum(0.8, src[:, 1] * 3.1 + 0.6 + 0.25 * np.sin(0.15 * t + 0.4))
        src[:, 2] = src[:, 2] + 16.0 + 3.0 * np.sin(0.07 * t + 1.1)
        src[:, 3] = src[:, 3] + 12.0 + 3.5 * np.cos(0.09 * t + 0.2)
        payload["values"] = src.astype(np.float32)
    if "z" in payload:
        payload["z"] = np.column_stack([
            5.8 + 1.2 * np.sin(0.10 * t + 0.1),
            6.7 + 1.1 * np.cos(0.08 * t + 0.9),
            5.1 + 0.9 * np.sin(0.06 * t + 1.7),
            5.6 + 1.0 * np.cos(0.12 * t + 0.5),
        ]).astype(np.float32)
    if "share" in payload:
        z = payload["z"] if "z" in payload else np.full((n, 4), 1.0, dtype=np.float32)
        payload["share"] = (z / np.maximum(z.sum(axis=1, keepdims=True), 1e-9)).astype(np.float32)
```

## 3. `pc_orchestrator/voice_alerts.py`

### Expanded language registry to full Sarvam set

```python
LANGUAGES = {
    "as": "Assamese",
    "bn": "Bengali",
    "brx": "Bodo",
    "doi": "Dogri",
    "gu": "Gujarati",
    "hi": "Hindi",
    "kn": "Kannada",
    "ks": "Kashmiri",
    "kok": "Konkani",
    "mai": "Maithili",
    "ml": "Malayalam",
    "mni": "Manipuri",
    "mr": "Marathi",
    "ne": "Nepali",
    "or": "Odia",
    "pa": "Punjabi",
    "sa": "Sanskrit",
    "sat": "Santali",
    "sd": "Sindhi",
    "ta": "Tamil",
    "te": "Telugu",
    "ur": "Urdu",
    "en": "English",
}
```

### Updated canonical phrase resolution fallback

```python
def resolve_text(self, alert: Alert) -> str:
    table = PHRASE_TABLE.get(alert.message_id)
    if table:
        tmpl = table.get(alert.language)
        if tmpl:
            return tmpl.format(machine=alert.machine)
        # For languages not hand-coded in the phrase table, translate the
        # English canonical phrase through the active provider.
        base = (table.get("en") or "Alert on {machine}.").format(
            machine=alert.machine)
        if alert.language == "en":
            return base
        return self.translate(Alert(machine=alert.machine, message_id="",
                                    language=alert.language,
                                    raw_english=base))
```

### Expanded Sarvam language mapping

```python
def _sarvam_lang(code: str) -> str:
    """Map our short codes to Sarvam's *-IN style codes. Confirm exact codes at the
    Sarvam session; this is the commonly-documented pattern."""
    return {
        "as": "as-IN", "bn": "bn-IN", "brx": "brx-IN", "doi": "doi-IN",
        "gu": "gu-IN", "hi": "hi-IN", "kn": "kn-IN", "ks": "ks-IN",
        "kok": "kok-IN", "mai": "mai-IN", "ml": "ml-IN", "mni": "mni-IN",
        "mr": "mr-IN", "ne": "ne-IN", "or": "or-IN", "pa": "pa-IN",
        "sa": "sa-IN", "sat": "sat-IN", "sd": "sd-IN", "ta": "ta-IN",
        "te": "te-IN", "ur": "ur-IN", "en": "en-IN",
    }.get(code, "en-IN")
```

## 4. `dashboard/voicebot.js`

### Replaced Google Translate path with Sarvam batch translation and expanded locale map

```javascript
(function(){
  "use strict";
  const B47 = {
    as:"as-IN", bn:"bn-IN", brx:"brx-IN", doi:"doi-IN", gu:"gu-IN",
    hi:"hi-IN", kn:"kn-IN", ks:"ks-IN", kok:"kok-IN", mai:"mai-IN",
    ml:"ml-IN", mni:"mni-IN", mr:"mr-IN", ne:"ne-IN", or:"or-IN",
    pa:"pa-IN", sa:"sa-IN", sat:"sat-IN", sd:"sd-IN", ta:"ta-IN",
    te:"te-IN", ur:"ur-IN", en:"en-IN"
  };
  const langsel = document.getElementById("langsel");
  const voicebtn = document.getElementById("voicebtn");
  if (!langsel || !voicebtn) return;

  let SARVAM_ON = false;
  fetch("/api/languages").then(r => r.json())
    .then(d => { SARVAM_ON = !!d.sarvam_configured; }).catch(() => {});

  /* ---------------- Sarvam page translation ---------------- */
  const TRANS = {nodes: [], cache: {}, initialized: false, seq: 0};

  function shouldTranslateText(text){
    if (!text) return false;
    const t = text.trim();
    if (!t || t.length > 220) return false;
    if (!/[A-Za-z]/.test(t)) return false;
    if (/^[0-9\s.,:%()\[\]{}+\-_/]+$/.test(t)) return false;
    return true;
  }

  function initTranslatableNodes(){
    if (TRANS.initialized) return;
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
      acceptNode(node){
        const parent = node.parentElement;
        if (!parent) return NodeFilter.FILTER_REJECT;
        const tag = parent.tagName;
        if (tag === "SCRIPT" || tag === "STYLE" || tag === "NOSCRIPT" ||
            tag === "TEXTAREA" || tag === "INPUT" || tag === "OPTION"){
          return NodeFilter.FILTER_REJECT;
        }
        return shouldTranslateText(node.nodeValue || "")
          ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT;
      }
    });
    let n;
    while ((n = walker.nextNode())){
      n.__dhwaniOriginal = n.nodeValue;
      TRANS.nodes.push(n);
    }
    TRANS.initialized = true;
  }

  function restoreEnglish(){
    for (const n of TRANS.nodes){
      if (typeof n.__dhwaniOriginal === "string") n.nodeValue = n.__dhwaniOriginal;
    }
  }

  async function translatePageWithSarvam(code){
    initTranslatableNodes();
    if (code === "en"){
      restoreEnglish();
      return;
    }
    const originals = [];
    for (const n of TRANS.nodes){
      const base = (typeof n.__dhwaniOriginal === "string" ? n.__dhwaniOriginal : n.nodeValue || "").trim();
      if (!shouldTranslateText(base)) continue;
      originals.push(base);
    }
    const uniq = Array.from(new Set(originals)).slice(0, 240);
    if (!uniq.length) return;

    const key = code + "::" + uniq.join("\n");
    let map = TRANS.cache[key];
    if (!map){
      const run = ++TRANS.seq;
      const r = await fetch("/api/translate/batch", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({language: code, texts: uniq}),
      });
      const j = await r.json();
      if (run !== TRANS.seq) return;
      if (!j.ok || !j.translations) return;
      map = j.translations;
      TRANS.cache[key] = map;
    }
    for (const n of TRANS.nodes){
      const base = (typeof n.__dhwaniOriginal === "string" ? n.__dhwaniOriginal : n.nodeValue || "").trim();
      if (!shouldTranslateText(base)) continue;
      n.nodeValue = map[base] || base;
    }
  }

  langsel.addEventListener("change", e => {
    translatePageWithSarvam(e.target.value).catch(() => {});
  });

  translatePageWithSarvam(langsel.value || "en").catch(() => {});
```

### Updated ask flow for fast mode and immediate browser speech

```javascript
  function showQA(d){
    const tile = document.getElementById("voice-tile");
    if (tile){
      tile.style.display = "block";
      const t = document.getElementById("voice-text");
      t.textContent = d.answer || "";
      t.style.color = "";
      document.getElementById("voice-meta").textContent =
        `🎙 “${d.question}” · ${(d.language_name || d.language || "").toUpperCase()} · via ${d.provider}${d.brain ? " · " + d.brain : ""}`;
    }
    // Speak immediately in-browser so QA stays responsive even if remote TTS
    // is slow or blocked by autoplay policy.
    sayLocal(d.answer, d.language);
    if (d.audio_url && !d.fast_tts){
      try { new Audio(d.audio_url).play().catch(() => {}); }
      catch(e){}
    }
  }

  function showVoiceNotice(message, detail){
    const tile = document.getElementById("voice-tile");
    if (!tile) return;
    tile.style.display = "block";
    const textEl = document.getElementById("voice-text");
    if (textEl){
      textEl.textContent = message || "";
      textEl.style.color = "";
    }
    const metaEl = document.getElementById("voice-meta");
    if (metaEl) metaEl.textContent = detail || "VOICEBOT";
  }

  async function askWithText(text){
    const r = await fetch("/api/voicebot/ask?fast=1", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({text, language: currentLang()}),
    });
    return r.json();
  }

  async function askWithAudio(blob){
    const r = await fetch("/api/voicebot/ask?fast=1&language=" + encodeURIComponent(currentLang()),
      {method: "POST", headers: {"Content-Type": "audio/wav"}, body: blob});
    return r.json();
  }
```

## 5. `dashboard/floor.html`

### Fixed live watch diagnosis wording

```javascript
  if(p && p.status==="alert"){
    const worst=CHANNELS.reduce((a,b)=>p.attribution[a]>=p.attribution[b]?a:b);
    diag.classList.remove("okv");
    document.getElementById("d-diagk").textContent="Live diagnosis";
    document.getElementById("d-diagt").textContent =
      `Live packet is over the cutoff. The dominant factor is ${CH_NAME[worst]} (${Math.round(p.attribution[worst]*100)}%). `
      + (p.spike ? "A cross-channel spike is active. " : "")
      + (pm && pm.verdict==="ANOMALOUS" ? `Baseline PM verdict: ${pm.fault_code}. ` : "")
      + `Current score ${p.score.toFixed(2)}.`;
  } else if(p && p.status==="watch"){
    diag.classList.remove("okv");
    const worst=CHANNELS.reduce((a,b)=>p.attribution[a]>=p.attribution[b]?a:b);
    document.getElementById("d-diagk").textContent="Watch";
    document.getElementById("d-diagt").textContent =
      `The current packet is flagged, but it is still below the full-record alert cutoff. `
      + `Top factor ${CH_NAME[worst]} is ${Math.round((p.attribution[worst]||0)*100)}% of the packet score.`;
```

### Expanded floor-page speech locale map

```javascript
const BCP47={
  as:"as-IN",bn:"bn-IN",brx:"brx-IN",doi:"doi-IN",gu:"gu-IN",
  hi:"hi-IN",kn:"kn-IN",ks:"ks-IN",kok:"kok-IN",mai:"mai-IN",
  ml:"ml-IN",mni:"mni-IN",mr:"mr-IN",ne:"ne-IN",or:"or-IN",
  pa:"pa-IN",sa:"sa-IN",sat:"sat-IN",sd:"sd-IN",ta:"ta-IN",
  te:"te-IN",ur:"ur-IN",en:"en-IN"
};
```

### Current script include

```html
<script src="/voicebot.js?v=2026071205"></script>
```

## 6. `dashboard/index.html`

### Expanded home-page speech locale map

```javascript
const BCP47 = {
  as:"as-IN", bn:"bn-IN", brx:"brx-IN", doi:"doi-IN", gu:"gu-IN",
  hi:"hi-IN", kn:"kn-IN", ks:"ks-IN", kok:"kok-IN", mai:"mai-IN",
  ml:"ml-IN", mni:"mni-IN", mr:"mr-IN", ne:"ne-IN", or:"or-IN",
  pa:"pa-IN", sa:"sa-IN", sat:"sat-IN", sd:"sd-IN", ta:"ta-IN",
  te:"te-IN", ur:"ur-IN", en:"en-IN"
};
```

### Current script include

```html
<script src="/voicebot.js?v=2026071205"></script>
```