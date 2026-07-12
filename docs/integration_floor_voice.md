# Dhwani — Factory Floor + Regional Voice Integration

This note covers the three things wired up in this build: the **Isolation Forest**
heat/sound/power detector (already in `device_playground/`), the **regional voice +
translation** layer, and the **live factory-floor dashboard** that ties them together.

## 1. Isolation Forest — heat / sound / power

`device_playground/anomaly_detector.py` is the unsupervised detector for the three
non-vibration factors:

- **temp_c** (heat), **sound_rms** (sound), **power_w** (power).
- **IsolationForest** (primary, unsupervised — learns healthy, flags departures of any
  shape) + a **rolling-mean self-baseline** (names which channel moved). Final score is
  `max(iso, baseline)`. Seeded at 42.
- `device_playground/forecaster.py` adds the LSTM predictive layer ("will it be
  anomalous, and why") — verdicts are advisory, they don't raise live alerts.

Verified: overheat / abnormal-sound / power faults each detected and attributed to the
correct channel; healthy stays clean. See `device_playground/README.md`.

## 2. Regional voice + translation (`pc_orchestrator/voice_alerts.py`)

Turns the alert Dhwani already generates into **regional-language text + a spoken clip**,
through a **swappable provider** so nothing blocks on the Sarvam integration landing:

| Provider | What it does | When |
| --- | --- | --- |
| `echo` (default) | Verified phrase table for canonical alerts + placeholder tone. No network. | Always works — demo-safe out of the box |
| `sarvam` | Sarvam Indian-language translate + TTS. Config via env. | Production path — fill in endpoint/keys after the Sarvam session |
| `local_slm` | On-device Phi-class SLM (Ollama) for translation. Zero cloud. | Edge fallback / Top-prize optimisation story |

Pick with `DHWANI_VOICE_PROVIDER=echo|sarvam|local_slm`. Target language via
`ALERT_LANGUAGE` in `api_server.py` (default `ta` = Tamil). Supported: hi, ta, te, kn,
mr, bn, gu, en.

**Canonical alert phrases are hand-checked** in `PHRASE_TABLE` (overheat, abnormal
sound, power anomaly, vibration anomaly, future anomaly) across all languages — so even
the no-config `echo` provider shows correct regional text in the demo. Anything outside
the table is machine-translated by the configured provider.

### Sarvam wiring (translate + TTS + STT — API surface confirmed)
Only one env var is required; setting it makes Sarvam the default provider:
```
SARVAM_API_KEY=...              # subscription key — that's it
# optional overrides:
SARVAM_TTS_MODEL=bulbul:v2      # or bulbul:v3
SARVAM_TTS_SPEAKER=anushka      # v2 voices: anushka, manisha, vidya, arya, ...
SARVAM_STT_MODEL=saaras:v3      # speech-to-text (auto language detection)
SARVAM_TRANSLATE_MODEL=mayura:v1
```
With the key set: alerts speak with real Sarvam TTS clips, the voicebot's 🎤 Ask
button records your question and transcribes it with Sarvam STT (any supported
language, auto-detected), and free-form answers are translated with mayura.
Without the key everything still works — browser speech recognition + speech
synthesis stand in, and canonical alerts use the verified phrase table.

### Interactive voicebot (`POST /api/voicebot/ask`)
Send raw audio (`Content-Type: audio/wav`) or JSON `{"text": "...", "language": "ta"}`.
Pipeline: Sarvam STT → **on-device SLM agent** (`pc_orchestrator/slm_agent.py`,
phi4-mini via Ollama) reasons over the live analysis output — both Isolation
Forest detectors' scores, fusion decisions, forecasts — → Sarvam translate →
Sarvam TTS. The response and the broadcast `voicebot_qa` event carry a `brain`
field (`slm:phi4-mini` or `rules`). If Ollama is down or slow, the rule-based
`_answer_question()` answers instead, so the voicebot never goes silent.
Config: `DHWANI_SLM_MODEL` / `OLLAMA_URL` / `DHWANI_SLM=off` in `.env`.

### Two Isolation Forests, one fleet view
Each sensing node trains its OWN unsupervised Isolation Forest on healthy data:
`device_playground` for the Adafruit heat/sound/power channels, and now
`device_unoq` for the accelerometer (`IsoDetector`, `model_<machine>_vib` bundle,
trained by `--learn-baseline`; falls back to the z-score baseline alone if
scikit-learn is missing). Both post the same event schema, the fusion engine
links them, and anomalous machines surface identically on the floor and in
`/api/machines` whichever detector fired.

### Website translation (Google Translate)
`dashboard/voicebot.js` embeds the Google Translate website widget on both pages
and drives it from the language selector, so picking Tamil translates the entire
UI — tiles, timeline, buttons — not just the alert strings. Needs internet; when
offline the page stays English and the phrase-table alerts still show regional text.

## 3. Live factory-floor dashboard (`dashboard/floor.html`)

The Claude Design plant-floor view, now **dual-mode**:

- **Offline mode** (always runs): in-browser z-score analysis of the vibration CSVs in
  `dashboard/floor_data/`. Machines colour green/amber/red from the CSV analysis. This
  is the b/ bulletproof demo fallback — needs no backend, no sensors.
- **Live mode** (auto-connects): a WebSocket to `/ws/dashboard`. Real detections from
  the hub override machine status in real time, drive a **live event feed**, show the
  **regional voice-alert banner**, and **play the spoken clip**. The header pill shows
  `LIVE · hub connected` vs `OFFLINE · CSV replay`, and auto-reconnects.

The original control-room dashboard is served at `/` (home page); the factory-floor
layout is at `/floor`, reachable via the home page's "Factory layout" button. Both
pages carry a voicebot toggle (speaks alerts aloud via the Web Speech API) and a
language selector that switches the hub's alert language at runtime
(`GET /api/languages`, `POST /api/language`). Per-machine live scores are exposed
at `GET /api/machines`, and `POST /api/voicebot/say` voices a free-form sentence —
the hook an SLM layer can use.

Machine id → floor label map (`fan_01` → `PUMP 1`, …) is in both `floor.html` (`MLABEL`)
and `api_server.py` (`machine_label`) — keep them in sync if you rename machines.

## Running the whole thing

```bash
# 1. install (hub)
pip install -r pc_orchestrator/requirements.txt
# device_playground needs scikit-learn (+ tensorflow-cpu for the forecaster):
pip install -r device_playground/requirements.txt

# 2. start the hub (serves the floor dashboard + WebSocket + audio)
uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000
#   open http://localhost:8000/       -> control-room dashboard (home)
#   open http://localhost:8000/floor  -> factory floor (offline mode shows immediately)

# 3. train the detector + forecaster once, then stream events to go LIVE
cd device_playground
python publish_event.py --simulate healthy --learn-baseline 30
python publish_event.py --server http://localhost:8000 --machine fan_03 --simulate overheat --predict
#   watch fan_03 go red on the floor, the feed fill, and a Tamil alert speak
```

Change the alert language from the dashboard's language dropdown (or
`POST /api/language`); the `ALERT_LANGUAGE` env var sets the startup default. Swap to
Sarvam by setting the env vars above — no code change.

## What was tested

- Isolation Forest detects heat/sound/power faults with correct channel attribution.
- 9/9 fusion + 4/4 policy unit tests pass.
- Full live path: sensor event → fusion → regional voice alert (Tamil) → audio served
  (HTTP 200) → forecast advisory → predictive alert. All received by a dashboard WS
  client.
- Floor page serves at `/` with both live and offline layers present; offline CSV data,
  classic dashboard, and phone app all serve.
