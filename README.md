# Dhwani

**A single sensor creates alarms. Dhwani creates evidence.**

Snapdragon Multiverse Hackathon (Bengaluru) submission.

## What this is

When a fan, pump, or motor on a factory floor fails without warning, the cost is
never just the part — it's the hours of stopped production, the rush repair, and
the operator who gets blamed for not noticing. Most small Indian manufacturers
face this with two bad options: wired monitoring systems priced for large plants,
or cheap single-sensor alarms that go off every time a forklift drives past —
until everyone learns to ignore them, and then the real failure is missed too.

Dhwani watches a machine the way an experienced fitter does: it **feels** the
vibration continuously, and when something feels wrong it **looks** at the
machine before raising its hand. A small sensor board strapped to the machine
notices the shake; a phone on a tripod checks whether anything is visibly wrong;
a PC weighs both and answers in one plain sentence — either an alert with a
concrete instruction ("Stop the machine, isolate power, inspect the rotating
assembly — per SOP 4.1") or, just as importantly, *"Vibration spike detected,
but visual confirmation was negative and the anomaly lasted only 1.2 seconds"*
— a false alarm, suppressed, with the reasoning shown. Everything runs on
devices already in the room, over the PC's own Wi-Fi hotspot, with no internet
required and no machine data leaving the premises.

## Who does what — four devices, one job each

The point of this system is that no single device could do this job alone. Each
one does the thing it is naturally good at:

| Device | Role | What it does |
| --- | --- | --- |
| **Arduino UNO Q** | The Ear | Strapped to the machine. Its microcontroller samples an accelerometer 250 times a second, around the clock; its Linux side scores each second against a learned "healthy" signature and reports over Wi-Fi. Cheap enough to leave on the machine forever. |
| **Snapdragon phone** | The Eye | Sits on a tripod framing the machine. It stays idle until the Ear reports something suspicious — then the hub cues it, it compares the camera view against a saved healthy reference, and answers "I see a change" or "nothing visibly wrong". No app install: it runs in the browser. |
| **Snapdragon AI PC** | The Brain | Hosts the private Wi-Fi network, receives every signal, fuses vibration + vision into one decision, writes maintenance tickets grounded in an SOP, and serves a live dashboard that explains every decision in a sentence. |
| **Circuit Playground** | The Skin | A palm-sized board streaming sound level and temperature — the two other senses a fitter uses (a bearing you can hear, a motor you can't touch). Streams into the same event log. |

And they genuinely cooperate: when the phone's battery runs low, the Brain's
placement policy moves the looking job to the PC's own webcam and says so on the
dashboard — the monitoring never stops because one device is tired. When vision
is unavailable entirely, the system escalates for human review rather than
alerting blind. A vibration spike alone **never** triggers an alert; that single
rule is what kills the false alarms that make workers stop listening.

```
 machine (USB fan in the demo)
    │ vibration                      sound + heat
    ▼                                ▼
 [UNO Q — the Ear]              [Circuit Playground — the Skin]
  STM32 samples @250 Hz          mic RMS + thermistor, 2×/s
  Linux scores vs baseline       over USB serial
    │ HTTPS events                   │
    ▼                                ▼
 [Snapdragon AI PC — the Brain]  ← everything meets here, on the PC's own
  fusion · placement policy        Wi-Fi hotspot; no internet in the loop
  tickets · live dashboard
    │ cue ("go look")   ▲ confirmation + battery
    ▼                   │
 [Snapdragon phone — the Eye]
  browser app, camera vs healthy reference

 [Cloud — planned, not in the decision loop]: batched fleet aggregates only;
  raw sensor and camera data never leave the room.
```

## Why we built it this way

- **All decisions on the edge, no cloud in the loop.** A factory's Wi-Fi dies,
  its internet dies more often, and machine data is commercially sensitive. The
  full sense→look→decide→ticket path runs on the three devices in the room, so
  it works in a basement and nothing private leaves the building.
- **A learned baseline instead of a neural network.** The anomaly detector is a
  weighted z-score against a 25-second recording of the machine running healthy.
  It trains at the bench in half a minute, runs on anything, and — critically —
  can always explain itself ("rms 7.9 sigma from healthy baseline"). An operator
  will not trust a verdict that comes without a reason.
- **Two senses before one alarm.** Vibration alone cannot tell a failing bearing
  from a bumped bench. The camera check costs a second and removes the false
  alarms that destroy trust in monitoring systems.
- **The phone is a browser tab, not an app.** Any phone on the hotspot becomes
  the Eye by scanning a QR code — nothing to install, nothing to maintain.
- **Battery-aware task placement.** A transparent cost function (latency,
  battery, thermal, availability) decides whether the phone or the PC webcam
  does the looking, with hysteresis so it never flaps. The dashboard shows the
  costs — the policy is inspectable, not magic.
- **Tickets are grounded in an SOP, not generated freely.** Every recommended
  action comes from a fixed maintenance SOP table keyed by severity. An optional
  on-device SLM hook may rewrite the wording, but it can never invent an action
  — the SOP reference always survives.

## Team

- Priyanka Bhatt — priyankabhatt0022@gmail.com · [GitHub](https://github.com/pbhatt0022) · [LinkedIn](https://www.linkedin.com/in/priyanka-bhatt-57b90528b/)
- Shreya Vidyadhar — shrevidh03@gmail.com · [GitHub](https://github.com/shrevid03) · [LinkedIn](https://www.linkedin.com/in/shreyavidyadhar003/)
- Sharalee Padikkala — sharupd06@gmail.com · [GitHub](https://github.com/CodeSSP) · [LinkedIn](https://linkedin.com/in/sharalee-padikkala)

## Setup from scratch

Full reference: [docs/hardware_setup.md](docs/hardware_setup.md) · sequenced
venue runbook with checkpoints: [docs/event_day_bringup.md](docs/event_day_bringup.md).

### 1. AI PC (the Brain) — Windows, Python 3.11+ (3.13 ARM64 validated)

```bash
git clone https://github.com/pbhatt0022/dhwani.git
cd dhwani
python -m venv .venv
.venv\Scripts\activate                # Windows; source .venv/bin/activate on Linux
pip install --only-binary :all: -r pc_orchestrator/requirements.txt
pip install --only-binary :all: -r device_unoq/requirements.txt
```

Wheels-only install — no compiler needed; all packages ship win_arm64 wheels
(offline copies in `wheels/win_arm64-cp313/`, see hardware_setup.md).

TLS certificates (the phone camera requires HTTPS; self-signed is fine):
generate `key.pem`/`cert.pem` with the openssl one-liner in hardware_setup.md §3
and place them in the repo root.

Network (live mode only): turn on Windows Mobile Hotspot with **Band = 2.4 GHz**
and **Power saving = Off**, then in an elevated prompt:

```
netsh advfirewall firewall add rule name="Dhwani" dir=in action=allow protocol=TCP localport=8000
```

### 2. Arduino UNO Q (the Ear)

Wire the MPU6050 accelerometer (hardware-verified pinout — the dedicated
SDA/SCL pins, **not** A4/A5):

| MPU6050 | UNO Q |
| --- | --- |
| VCC | 3.3 V (never 5 V) |
| GND | GND |
| SDA | SDA (dedicated pin, digital header, next to AREF) |
| SCL | SCL (dedicated pin, digital header, outermost) |

Mount the sensor rigidly on the machine housing near the motor. Then:

1. Install **Arduino App Lab** (Windows ARM installer) on the PC; connect the
   UNO Q over USB-C.
2. Build the app package: `python device_unoq/make_app_zip.py`
3. App Lab → My Apps → Import → `dhwani-edge-node.zip`
4. From the board shell, join the hotspot:
   `sudo nmcli d wifi connect "<SSID>" password "<PASSWORD>"`
5. With the machine running healthy, hit **Run**. Each start learns the healthy
   baseline (~25 s), then streams one scored event per second.

### 3. Snapdragon phone (the Eye)

No install. Join the hotspot, open `https://192.168.137.1:8000/phone/` (or scan
the dashboard QR), accept the certificate warning, start the camera, mount the
phone on a tripod framing the machine, then tap **Save healthy reference**.

### 4. Circuit Playground Classic (the Skin) — optional

1. Arduino IDE → board *Adafruit Circuit Playground* → library
   *"Adafruit Circuit Playground"* → flash
   [device_playground/sketch/playground_env.ino](device_playground/sketch/playground_env.ino).
2. On the PC: `pip install pyserial`, then
   `python device_playground/stream_events.py --watch` to test the sensors
   (clap → LOUD, fingertip on the thermistor → HOT).

## Running it

### Fastest path — replay mode, zero hardware, ~2 minutes

```bash
python -m uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000 --ssl-keyfile key.pem --ssl-certfile cert.pem
# open https://localhost:8000 (accept the certificate warning), then in a second terminal:
python demo/replay_demo.py --fresh --server https://localhost:8000
```

The dashboard plays the full story: healthy baseline → confirmed alert with
ticket → **suppressed false alarm** (the bench bump) → battery-driven placement
switch to the PC webcam.

### Live mode

1. Start the hub (same uvicorn command) on the hotspot PC.
2. Start the UNO Q app (setup §2) — dashboard "UQ" circle lights, healthy scores
   ~0.1–0.2 scroll in the signal wave.
3. Set up the phone (setup §3) — "PH" circle turns green with a real battery %.
4. Optional: `python device_playground/stream_events.py --server https://192.168.137.1:8000`
   to add the sound/heat stream.
5. Cause a fault: press a blu-tacked coin onto a fan blade **tip** → vibration
   anomaly → phone confirms → **maintenance alert + SOP-grounded ticket**.
6. Prove the suppression: bump the *bench* (not the fan) → vibration spikes,
   camera sees no change → **suppressed**, with the reason in a sentence.
7. Reset between runs: `curl -k -X DELETE https://127.0.0.1:8000/api/events`

## Performance and efficiency

All numbers measured on real hardware (July 11), reproducible via
[docs/bringup_test_results.md](docs/bringup_test_results.md):

- **Edge footprint.** The UNO Q sketch uses 78 KB flash (9%) and 30 KB RAM (11%)
  of its microcontroller while sampling at 250 Hz nonstop. The Circuit
  Playground firmware fits in 16 KB (55% of a 28 KB part). Feature extraction +
  scoring on the UNO Q's Linux side is windowed FFT + z-scores at 1 Hz — a
  rounding error for even that small CPU.
- **Detection quality.** Healthy machine scores 0.07–0.20; a real blade
  imbalance scores 0.70–0.91 and held ≥ 0.70 for 38 of 42 consecutive seconds
  in testing — clean separation with no threshold tuning beyond the learned
  baseline. Recovery back to healthy readings within ~15 s of removing the fault.
- **Latency.** Vibration windows are 1 s; a suspicious window cues the phone
  immediately over WebSocket; visual confirmation typically lands within 1–2 s
  (8 s timeout, after which the system escalates rather than alerts). Fusion and
  ticket generation are pure functions — effectively instant (the ticket records
  its own `latency_ms`; the deterministic backend logs 0.0).
- **On-device vs cloud split: 100 / 0 in the decision loop.** Sensing, scoring,
  vision, fusion, tickets, and the dashboard all run on the three local devices
  over the PC's hotspot. The cloud's only planned role is batched fleet
  aggregates — never real-time, and raw data never leaves the room.
- **Energy awareness is a feature, not a footnote.** The placement policy moves
  the vision task off the phone below ~25% battery (weighted cost: 35% latency,
  25% battery, 20% thermal, 15% availability, 5% network) and back when
  recharged — demonstrated live with the dashboard battery slider.
- **Honest labels.** The phone battery signal is real (Battery Status API); the
  thermal signal is simulated and labeled as such on the dashboard. On Windows
  ARM64 there is no opencv wheel, so the PC-webcam fallback emits clearly
  labeled SIMULATED confirmations on the Snapdragon PC (the real webcam path ran
  on an x64 laptop).

## Testing

```bash
python tests/test_fusion_engine.py   # 6 tests — alert / suppress / watch rules
python tests/test_policy.py         # 4 tests — placement policy
```

10/10 pass on the Snapdragon AI PC (Python 3.13 ARM64). Replay mode
(`demo/replay_demo.py`) doubles as an end-to-end integration test of the full
event pipeline. Hardware-verified results and the exact test procedure:
[docs/bringup_test_results.md](docs/bringup_test_results.md).

## Notes, limitations, references

- Demo-grade I2C accelerometer (not vibration-grade); fixed camera framing;
  baseline must be re-learned per machine/mounting (each app start re-learns
  automatically). The acoustic stream is logged and displayed but not yet wired
  into the fusion decision (the fusion function already reserves a 20% audio
  weight for it).
- Every solved problem, pitfall, and deliberate design decision — with
  rationale: [docs/known_issues.md](docs/known_issues.md). Full documentation
  index: [docs/README.md](docs/README.md).
- Message schema with real event samples: [docs/architecture.md](docs/architecture.md).
  Demo run sheet with fallback ladder: [docs/demo_script.md](docs/demo_script.md).
- Hardware: [Arduino UNO Q docs](https://docs.arduino.cc/hardware/uno-q/) ·
  [Adafruit Circuit Playground](https://learn.adafruit.com/introducing-circuit-playground).

## License

MIT — see [LICENSE](LICENSE).
