# Dhwani

Multi-modal edge intelligence for rotating machinery, built for the Snapdragon
Multiverse Hackathon (Bengaluru). **A single sensor creates alarms. Dhwani creates evidence.**

**Three ways into this repo:**

1. **See it run in 2 minutes, zero hardware** → [Running replay mode](#running-replay-mode-no-hardware)
2. **Understand how it works** → [docs/architecture.md](docs/architecture.md)
3. **What the live demo looks like** → [docs/demo_script.md](docs/demo_script.md)

## What it does

An Arduino UNO Q with an I2C accelerometer detects vibration anomalies on a rotating
machine. When it does, a Snapdragon phone (running a zero-install web app) visually
confirms whether anything is physically wrong. The Snapdragon AI PC hosts the network,
fuses both signals, suppresses false alarms — a bench bump spikes vibration but shows
no visual change — and explains every decision in a plain sentence on a live dashboard.
When the phone's battery runs low, a transparent placement policy moves the vision
task to the AI PC's webcam.

## Why it matters

India's MSME manufacturers cannot afford SCADA-grade wired condition monitoring, and
single-sensor threshold systems drown them in false alarms until nobody listens.
Dhwani builds condition monitoring from devices an MSME already understands — a
microcontroller, a phone, and a PC — with no cloud dependency in the decision loop.

## Repository tour

Each top-level folder is one device in the fabric:

```
dhwani/
├── device_unoq/          THE EAR — vibration edge node (Arduino UNO Q)
│   ├── app/                App Lab app: STM32 sketch samples the MPU6050 @250 Hz,
│   │                       Python scores windows via the Bridge RPC and ships events
│   ├── sensor_reader.py    MPU6050 driver + software simulator (runs on any laptop)
│   ├── feature_extractor.py, anomaly_detector.py   windowed features, z-score baseline
│   └── publish_event.py    direct/simulated runner for rehearsals and fallback
├── pc_orchestrator/      THE BRAIN — Snapdragon AI PC hub (FastAPI)
│   ├── api_server.py       events API, WebSockets, serves the dashboard + phone app
│   ├── fusion_engine.py    alert / suppress / watch rules (the false-alarm logic)
│   ├── placement_policy.py battery-aware task placement (phone ↔ PC webcam)
│   ├── pc_vision_fallback.py, ticket_generator.py, event_store.py
├── phone_web/            THE EYE — phone visual confirmer (zero-install browser app)
├── dashboard/            THE FACE — live control-room UI (served by the hub)
├── demo/                 replay mode: the full 5-scene demo with zero hardware
├── tests/                fusion + placement policy tests
└── docs/                 architecture, hardware setup, demo script, judge Q&A
```

## Multi-device architecture

```
fan → [UNO Q: STM32 samples MPU6050 → Bridge → Python scores vs baseline]
         │ HTTP (on the AI PC's own Wi-Fi hotspot — no internet)
         ▼
      [Snapdragon AI PC: FastAPI hub, fusion, placement policy, dashboard]
         │ WebSocket cue                    ▲ vision event + battery
         ▼                                  │
      [Snapdragon phone: browser web app — camera ROI diff vs healthy reference]

      [Qualcomm Cloud AI 100: batched fleet trends only — stretch, never real-time]
```

Full detail, message schema, and fusion rules: [docs/architecture.md](docs/architecture.md).

## Demo flow (5 scenes)

| # | Scene | What proves it |
| --- | --- | --- |
| 1 | Healthy baseline | Fan runs; dashboard HEALTHY; phone idle |
| 2 | Real anomaly | Blade weight → vibration anomaly → phone confirms → ALERT + ticket |
| 3 | **False-alarm suppression** | Bench bump → vibration spikes → phone sees no change → SUPPRESSED, with the reason in a sentence |
| 4 | Adaptive placement | Phone battery low → vision task moves to the PC webcam, monitoring continues |
| 5 | Fleet trend (stretch) | Cloud panel shows aggregates; raw data never left the room |

Run sheet with spoken lines and fallbacks: [docs/demo_script.md](docs/demo_script.md).

## Setup from scratch

Requires Python 3.11+ (validated on 3.13 and 3.14).

```bash
git clone https://github.com/pbhatt0022/dhwani.git
cd dhwani
python -m venv .venv
.venv\Scripts\activate            # Windows (source .venv/bin/activate on Linux)
pip install --only-binary :all: -r pc_orchestrator/requirements.txt
pip install --only-binary :all: -r device_unoq/requirements.txt   # only for live/simulated sensing
```

`--only-binary :all:` guarantees a wheels-only install (no compiler needed). All
packages ship win_arm64 wheels for Python 3.13, so this works on the Snapdragon AI PC;
a fully offline install procedure, hotspot setup, and firewall one-liner are in
[docs/hardware_setup.md](docs/hardware_setup.md).

Note: `smbus2` (I2C driver) imports only on Linux; on Windows the sensor code
automatically falls back to the built-in simulator, so `--simulate` mode works anywhere.

## Running replay mode (no hardware)

```bash
uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000
# open http://localhost:8000 in a browser, then in a second terminal:
python demo/replay_demo.py --fresh
```

The dashboard plays scenes 1–4: healthy baseline, escalating confirmed alert,
suppressed bench bump, and the battery-driven placement switch.

## Running live mode

1. Start the server as above (add `--ssl-keyfile key.pem --ssl-certfile cert.pem`
   for the phone camera; see hardware_setup.md §3). Note the PC's hotspot IP.
2. **Phone:** scan the dashboard QR (or open `https://<pc-ip>:8000/phone/`), start
   the camera, frame the machine, tap *Save healthy reference*.
3. **UNO Q:** flash the App Lab app in `device_unoq/app/` — the STM32 sketch samples
   the MPU6050 (headers A4/A5) and Python streams scored events to the hub
   ([docs/hardware_setup.md](docs/hardware_setup.md) §4 explains the split).
   **Or rehearse on any laptop with the simulator:**
   ```bash
   cd device_unoq
   python publish_event.py --server http://<pc-ip>:8000 --simulate healthy --learn-baseline 20
   python publish_event.py --server http://<pc-ip>:8000 --simulate fault
   ```

## Message schema

One JSON schema across all devices — sensor, vision, fusion, policy, and ticket
events, documented with real samples in [docs/architecture.md](docs/architecture.md).
The event log is append-only JSONL at `pc_orchestrator/events.jsonl`.

## Tests

```bash
python tests/test_fusion_engine.py
python tests/test_policy.py        # or: pytest tests/
```

## Notes

Most real-time components run locally on the UNO Q, Snapdragon phone, and Snapdragon
AI PC. Qualcomm AI Cloud 100 receives only batched, non-real-time fleet aggregates.
The phone thermal signal is simulated and labeled as such; battery is real
(Battery Status API) with a disclosed demo override. Dashboard fonts are vendored —
no internet needed anywhere.

## Known limitations

Demo-grade I2C accelerometer (not vibration-grade), fixed camera framing, heuristic
fusion thresholds tuned to a desk fan, baseline must be re-learned per machine/mounting.

## Roadmap

IIS3DWB vibration-grade sensor, learned placement policy, Qualcomm AI Hub optimized
vision model variants per device, Cloud AI 100 fleet trend log via Cirrascale
inference endpoints.

## Team

- Priyanka Bhatt — priyankabhatt0022@gmail.com · [GitHub](https://github.com/pbhatt0022) · [LinkedIn](https://www.linkedin.com/in/priyanka-bhatt-57b90528b/)
- Shreya Vidyadhar — shrevidh03@gmail.com · [GitHub](https://github.com/shrevid03) · [LinkedIn](https://www.linkedin.com/in/shreyavidyadhar003/)
- Sharalee Padikkala — sharupd06@gmail.com · [GitHub](https://github.com/CodeSSP) · [LinkedIn](https://linkedin.com/in/sharalee-padikkala)

## License

MIT — see [LICENSE](LICENSE).
