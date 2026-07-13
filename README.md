# Dhwani

**Dhwani catches early machine warnings before they become factory downtime.**

Dhwani is a multi-device edge predictive maintenance system for rotating machinery. It uses low-cost sensors and Qualcomm edge devices to detect early signs from vibration, temperature, sound, and power. It confirms suspicious signals with phone or PC vision, predicts maintenance risk, shows the affected machine on a plant-floor dashboard, creates SOP-backed maintenance tickets, and supports regional voice/text guidance for workers.

Built for the **Snapdragon Multiverse Hackathon Bangalore**.

## Problem

Small and mid-sized factories cannot always afford large SCADA systems or cloud-heavy monitoring. Cheaper single-sensor alarms often create false positives, so workers stop trusting them.

Machines usually show danger signs before visible failure: vibration drift, heat, abnormal sound, or power changes. Dhwani catches those warnings locally and turns them into clear maintenance action.

## What Dhwani Does

| Step | What happens |
| --- | --- |
| Sense | Low-cost sensors read vibration, temperature, sound, and power. |
| Check | A Snapdragon phone or AI PC camera confirms whether the machine visibly changed. |
| Predict | Local models flag abnormal behavior and estimate maintenance risk. |
| Explain | The dashboard shows the affected machine, cause, score, and timeline. |
| Resolve | Dhwani creates an SOP-backed ticket and gives regional text/voice guidance. |

The worker stays in control. Dhwani points to the problem and the recommended next step; it does not replace the maintenance decision.

## Why It Is Multi-Device

Dhwani is split across devices because each device does the job it is best at.

| Device | Role | Why it matters |
| --- | --- | --- |
| Arduino / MCU sensor nodes | Continuous sensing | Cheap, low-power monitoring near the machine. |
| Snapdragon phone | Camera confirmation and worker interface | Uses a phone already available on the floor. |
| Snapdragon AI PC | Local hub, dashboard, prediction, tickets | Runs the full workflow without needing cloud access. |
| Future Qualcomm edge tiers | Field deployment path | The same pattern can move to RUBIK Pi, QCS6490, RB5, or Dragonwing hardware based on cost and compute needs. |

## Simple Architecture

```mermaid
flowchart LR
  A[Inputs<br/>MPU6050 vibration<br/>NTC temperature<br/>MEMS microphone sound<br/>Power signal]
  B[Processing<br/>Arduino / MCU sensor nodes<br/>Snapdragon phone camera<br/>Snapdragon AI PC local hub]
  C[Models<br/>Anomaly detection<br/>LSTM prognosis<br/>Visual confirmation<br/>SOP-grounded recommendation<br/>Voice/text interface]
  D[Outputs<br/>Plant-floor status map<br/>Predictive maintenance report<br/>Maintenance ticket<br/>Regional worker guidance<br/>Human feedback loop]

  A -->|local sensor stream| B
  B -->|edge processing| C
  C -->|clear maintenance action| D
  D -->|worker feedback| C
```

## Demo Flow

| # | Scene | What it proves |
| --- | --- | --- |
| 1 | Healthy baseline | The system learns normal vibration, sound, and temperature for the machine. |
| 2 | Early fault | The model flags drift or a spike before visible failure. |
| 3 | Plant floor | The dashboard highlights the affected machine and the factor behind the warning. |
| 4 | Resolution | Dhwani creates an SOP-backed ticket and provides regional voice/text guidance. |
| 5 | False-alarm handling | Sensor spikes can be suppressed when visual confirmation does not support a real fault. |

Run sheet and spoken demo flow: [docs/demo_script.md](docs/demo_script.md).

## Key Features

- **Multi-sensor input:** vibration, temperature, sound, and power.
- **Edge-first workflow:** the real-time loop runs on local devices.
- **Visual confirmation:** phone or PC camera helps reduce false alarms.
- **Plant-floor dashboard:** shows which machine needs attention and why.
- **Predictive maintenance report:** shows cause, timeline, and days-to-maintenance estimate.
- **SOP-backed tickets:** recommendations are grounded in a factory maintenance SOP.
- **Regional worker guidance:** text/voice support helps workers who may not prefer English.
- **Human feedback loop:** workers can log resolutions so future guidance can reference practical fixes.

## How To Run

Requires Python 3.11+.

```bash
git clone https://github.com/pbhatt0022/dhwani.git
cd dhwani
python -m venv .venv
.venv\Scripts\activate
pip install --only-binary :all: -r requirements.txt
```

Start the local hub:

```bash
uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000
```

Open the dashboard:

```text
http://localhost:8000
```

Run the no-hardware replay:

```bash
python demo/replay_demo.py --fresh
```

Useful routes:

| Route | Purpose |
| --- | --- |
| `/` | Control-room dashboard |
| `/floor` | Plant-floor map and live stream |
| `/pm` | Predictive maintenance report |
| `/tickets` | Ticket workflow |
| `/resolve` | Resolution logging |
| `/phone/` | Phone camera confirmation app |

For live phone camera use, run the server with HTTPS. See [docs/hardware_setup.md](docs/hardware_setup.md).

## Repository Structure

```text
dhwani/
  dashboard/          Web dashboards: control room, floor, PM, tickets, resolution
  demo/               Replay scripts and sample-data generators
  device_unoq/        UNO Q / vibration node code and simulator
  device_playground/  Temperature, sound, and power node code
  docs/               Architecture, demo script, hardware setup, SOP notes
  pc_orchestrator/    FastAPI hub, fusion, PM analysis, tickets, voice, SOP logic
  phone_web/          Phone camera confirmation app
  testing/            Benchmark scripts and result summaries
  tests/              Regression tests
```

## Test Results And Evaluation

The prepared benchmark data includes multiple region and climate profiles, long-running streams, healthy behavior, drift, and anomalous behavior.

Current detector benchmark reaches about **0.98 F1** on the prepared regional/seasonal factory-stream dataset. This is a benchmark result on prepared data, not a claim of production factory deployment.

Run tests:

```bash
python -m pytest tests
```

Predictive maintenance is widely reported to reduce maintenance cost and breakdowns when deployed well. Dhwani focuses on making that workflow affordable and local for smaller factories.

## Field Deployment Path

The hackathon prototype runs on a Snapdragon phone and Snapdragon AI PC. For field deployment, the same design can move to more rugged or cost-optimized Qualcomm edge hardware.

| Stage | Hardware path |
| --- | --- |
| Prototype | Snapdragon phone + Snapdragon AI PC |
| Low-cost edge unit | RUBIK Pi / QCS6490-style device |
| Mid-range edge unit | RB5-style device |
| Higher compute industrial unit | Dragonwing tier |

The target deployment is simple: strap sensors to each motor, pump, or fan; learn a healthy baseline; run the local hub; show alerts and tickets on the plant-floor dashboard.

## Known Limitations

- Demo sensors are low-cost and not vibration-grade industrial sensors.
- Camera confirmation depends on stable framing and lighting.
- Thresholds and baselines must be learned per machine and mounting setup.
- The benchmark uses prepared regional/seasonal data, not a full live factory deployment.
- Cloud is not required for the real-time loop; batched fleet summaries are optional future work.
- Field deployment would need enclosure design, calibration, sensor hardening, and long-duration validation.

## Team

- Priyanka Bhatt - priyankabhatt0022@gmail.com - [GitHub](https://github.com/pbhatt0022) - [LinkedIn](https://www.linkedin.com/in/priyanka-bhatt-57b90528b/)
- Shreya Vidyadhar - shrevidh03@gmail.com - [GitHub](https://github.com/shrevid03) - [LinkedIn](https://www.linkedin.com/in/shreyavidyadhar003/)
- Sharalee Padikkala - sharupd06@gmail.com - [GitHub](https://github.com/CodeSSP) - [LinkedIn](https://linkedin.com/in/sharalee-padikkala)

## License

MIT - see [LICENSE](LICENSE).
