# Dhwani

Multi-modal edge intelligence for rotating machinery, built for the Snapdragon
Multiverse Hackathon (Bengaluru). **A single sensor creates alarms. Dhwani creates evidence.**

## What it does

An Arduino UNO Q with an I2C accelerometer detects vibration anomalies on a rotating
machine. When it does, a Snapdragon phone (running a zero-install web app) visually
confirms whether anything is physically wrong. The Snapdragon AI PC hosts the network,
fuses both signals, suppresses false alarms (a bench bump spikes vibration but shows no
visual change), and explains every decision on a live dashboard. When the phone's battery
runs low, a transparent placement policy moves the vision task to the AI PC's webcam.

## Why it matters

India's MSME manufacturers cannot afford SCADA-grade wired condition monitoring.
Dhwani builds it from devices an MSME already understands: a microcontroller, a phone,
and a PC — with no cloud dependency in the decision loop.

## Multi-device architecture

```
fan → [UNO Q + MPU6050: vibration features + anomaly score]
         │ HTTP (on the AI PC's own Wi-Fi hotspot — no internet)
         ▼
      [Snapdragon AI PC: FastAPI hub, fusion, placement policy, dashboard]
         │ WebSocket cue                    ▲ vision event
         ▼                                  │
      [Snapdragon phone: browser web app — camera ROI diff + real battery signal]

      [Qualcomm AI Cloud 100: batched fleet trends only — stretch, never real-time]
```

## Repository structure

- `device_unoq/` — sensor sampling (MPU6050 or simulator), features, z-score anomaly detection, event publisher
- `pc_orchestrator/` — FastAPI hub: events API, WebSockets, fusion engine, placement policy, tickets, PC vision fallback
- `phone_web/` — the phone web app (getUserMedia + ROI frame-difference + Battery Status API)
- `dashboard/` — live dashboard (state annunciator, live signal wave, device fabric, event timeline, tickets, QR codes); fonts are vendored, no CDN needed
- `demo/` — replay mode and sample data generators (full demo with zero hardware)
- `tests/` — fusion and placement-policy tests
- `docs/` — [hardware_setup.md](docs/hardware_setup.md) (hotspot, firewall, HTTPS, wiring, offline wheels), [demo_script.md](docs/demo_script.md) (5-scene run sheet + fallback ladder), [judge_qa.md](docs/judge_qa.md)

## Setup from scratch

Requires Python 3.11+ (validated on 3.13 and 3.14).

```bash
git clone https://github.com/pbhatt0022/dhwani.git
cd dhwani
python -m venv .venv
.venv\Scripts\activate            # Windows (source .venv/bin/activate on Linux)
pip install --only-binary :all: -r pc_orchestrator/requirements.txt
pip install --only-binary :all: -r device_unoq/requirements.txt   # only needed for live/simulated sensing
```

`--only-binary :all:` guarantees a wheels-only install (no compiler needed). All
packages ship win_arm64 wheels for Python 3.13, so this works on the Snapdragon AI PC;
a fully offline install procedure is in [docs/hardware_setup.md](docs/hardware_setup.md).
On the Snapdragon AI PC also: enable the mobile hotspot and open the firewall port —
same doc.

Note: `smbus2` (I2C driver) imports only on Linux; on Windows the sensor code
automatically falls back to the built-in simulator, so `--simulate` mode works anywhere.

## Running replay mode (no hardware)

```bash
uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000
# open http://localhost:8000 in a browser, then in a second terminal:
python demo/replay_demo.py --fresh
```

The dashboard plays all four demo scenes: healthy baseline, confirmed alert,
suppressed bench bump, and the battery-driven placement switch.

## Running live mode

1. Start the server as above. Note the PC's hotspot IP.
2. **Phone:** scan the dashboard QR (or open `http://<pc-ip>:8000/phone/`), start the
   camera, frame the machine, tap *Save healthy reference*. getUserMedia needs a secure
   context — see docs/hardware_setup.md for the two options.
3. **UNO Q** (or any laptop for now):
   ```bash
   cd device_unoq
   python publish_event.py --server http://<pc-ip>:8000 --simulate healthy --learn-baseline 20
   python publish_event.py --server http://<pc-ip>:8000 --simulate fault
   ```
   Drop `--simulate` on the UNO Q with a wired MPU6050 to go fully live.

## Message schema

One JSON schema across all devices; see the samples in `demo/replay_demo.py`
(sensor, vision, fusion, and policy events). The event log is append-only JSONL at
`pc_orchestrator/events.jsonl`.

## Tests

```bash
python tests/test_fusion_engine.py
python tests/test_policy.py        # or: pytest tests/
```

## Notes

Most real-time components run locally on the UNO Q, Snapdragon phone, and Snapdragon
AI PC. Qualcomm AI Cloud 100 receives only batched, non-real-time fleet aggregates.
The phone thermal signal is simulated and labeled as such; battery is real
(Battery Status API) with a disclosed demo override.

## Known limitations

Demo-grade I2C accelerometer (not vibration-grade), fixed camera framing, heuristic
fusion thresholds tuned to a desk fan, baseline must be re-learned per machine/mounting.

## Roadmap

IIS3DWB vibration-grade sensor, learned placement policy, Qualcomm AI Hub optimized
vision model variants per device, AI Cloud 100 fleet trend log.

## Team

<!-- Names + emails required by the submission rules -->
- Priyanka Bhatt — priyankabhatt0022@gmail.com
- TODO — add remaining members before submitting

## License

MIT — see [LICENSE](LICENSE).
