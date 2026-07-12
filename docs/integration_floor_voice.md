# Dhwani - Factory Floor + Regional Voice Integration

This note covers the Isolation Forest heat/sound/power detector, the regional voice layer, and the live factory-floor dashboard.

## 1. Heat / sound / power detector

`device_playground/anomaly_detector.py` scores three non-vibration channels:

- `temp_c` heat
- `sound_rms` sound envelope
- `power_w` power draw

It combines an unsupervised Isolation Forest with a rolling self-baseline. Final score is `max(iso, baseline)`, and the baseline names the channel that moved. Verified simulator fault modes detect overheat, abnormal sound, and power anomalies with the expected channel attribution; healthy stays clean.

## 2. Regional voice + translation

`pc_orchestrator/voice_alerts.py` turns alerts into regional-language text plus an audio clip through two providers:

| Provider | What it does | When |
| --- | --- | --- |
| `echo` | Verified phrase table + placeholder tone. No network. | Default, always works |
| `sarvam` | Sarvam Indian-language translate + TTS. Config via env. | Production voice path |

Pick with `DHWANI_VOICE_PROVIDER=echo|sarvam`. Target language is controlled by `ALERT_LANGUAGE` at startup or the dashboard language API. Supported: hi, ta, te, kn, mr, bn, gu, en.

Canonical alert phrases are hand-checked in `PHRASE_TABLE`, so the no-config `echo` provider still shows regional text in the demo. Anything outside the table is translated by the configured provider.

### Sarvam wiring

```text
SARVAM_API_KEY=...
SARVAM_TTS_MODEL=bulbul:v2
SARVAM_TTS_SPEAKER=anushka
SARVAM_TRANSLATE_MODEL=mayura:v1
```

With the key set, alerts use Sarvam translation/TTS. Without it, browser speech and the phrase table keep the demo running.

### Interactive voicebot

`POST /api/voicebot/ask` accepts JSON `{"text": "...", "language": "ta"}` or raw audio. Text questions go through the live-state answer path. Browser speech recognition covers the dashboard voice-input fallback.

## 3. Live factory-floor dashboard

`dashboard/floor.html` has two modes:

- Offline mode: in-browser replay from `dashboard/floor_data/`.
- Live mode: WebSocket `/ws/dashboard` receives real detections, updates machine status, shows the regional alert banner, and plays the generated clip.

The control-room dashboard is served at `/`; the factory floor is `/floor`. Both pages expose the voicebot and language selector.

Machine label mapping is in both `floor.html` (`MLABEL`) and `api_server.py` (`machine_label`); keep them in sync if machine ids change.

## Running the whole thing

```bash
pip install --only-binary :all: -r requirements.txt
uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000

cd device_playground
python publish_event.py --simulate healthy --learn-baseline 30
python publish_event.py --server http://localhost:8000 --machine fan_03 --simulate overheat
```

Open `http://localhost:8000/` for the control-room dashboard or `http://localhost:8000/floor` for the factory floor.

## What was tested

- Heat/sound/power simulator faults detect with correct channel attribution.
- Fusion, placement, PM analysis, and SOP grounding regression tests pass.
- Floor, control-room, phone, and PM dashboards are served by the hub.
