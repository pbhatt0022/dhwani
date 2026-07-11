# Bring-up test results — real hardware, July 11, 2026

Verified results from the first full bring-up on the hackathon-issued Snapdragon AI PC
with real UNO Q + MPU6050 hardware. Every number below was measured, not simulated.
This complements [event_day_bringup.md](event_day_bringup.md) (the runbook) — read this
for what actually happened and which documented assumptions had to be corrected.
Each correction below is expanded — with root cause, rationale, and the decisions
that must not be "fixed" — in [known_issues.md](known_issues.md).

## Environment

| Component | Detail |
| --- | --- |
| AI PC | Snapdragon (Windows 11 ARM64, `platform.machine()` = ARM64) |
| Python (hub) | 3.13.0 ARM64, fresh venv, wheels-only offline install from `wheels/win_arm64-cp313/` |
| UNO Q | hostname `dhwani`, App Lab 0.9.0 (Windows 11 ARM NSIS installer on the PC) |
| Board platform | arduino:zephyr 0.56.0; sketch 78,100 bytes (9% flash), 30,218 bytes RAM (11%) |
| Sensor | MPU6050 (GY-521 style breakout), headers hand-soldered at the bench |
| Network | PC Mobile Hotspot `192.168.137.1`, band **2.4 GHz** (see fixes), WPA2/WPA3 |
| Hub | uvicorn + TLS (self-signed), port 8000, firewall rule "Dhwani" (inbound TCP 8000) |

## Phase results (all checkpoints met)

### Phase 1 — AI PC software

- Offline wheels install: all 18 packages from `wheels/win_arm64-cp313/`, no internet.
- Tests: **10/10 pass** (`test_fusion_engine.py` 6, `test_policy.py` 4) under the
  3.13 ARM64 venv.
- Hub serves dashboard (HTTP 200, ~18.5 KB) and phone app (200) over HTTPS.
- Full 5-scene replay demo ran end-to-end against the TLS hub; fusion produced
  `maintenance_alert` (scene 2), `suppressed` (scene 3), `watch`, and the
  battery-driven placement flip (scene 4). 39 events total.

### Phase 2 — hotspot + firewall

- Hotspot IP came up as `192.168.137.1` (matches the code default — no
  `DHWANI_SERVER` override needed anywhere).
- `netsh advfirewall ... localport=8000` rule added; hub reachable from another
  device (`curl -k` from the UNO Q → **HTTP 200**).

### Phase 4 — UNO Q edge node (the checkpoint that matters)

App Lab flow that worked: import the app as a **zip** (see fixes), ▶ Run.
The Python side runs in a Docker container on the board
(`dhwani-edge-node-main-1`); logs via
`docker logs --tail 20 dhwani-edge-node-main-1` on the board shell.

Board joined the hotspot with
`sudo nmcli d wifi connect "<SSID>" password "<PW>"` → `192.168.137.35`.

**Healthy baseline (fan at demo speed, rigid mount on housing near motor):**

| Metric | Measured |
| --- | --- |
| Anomaly score, healthy | **0.07–0.20** (target band 0.1–0.2 ✓) |
| RMS | ~0.014–0.037 g (speed-dependent, stable per speed) |
| Dominant frequency | **locked ~79–87 Hz** — real rotation signature, steady |
| Event rate | 1/s sustained over Wi-Fi to the TLS hub, zero drops observed |

**Fault injection — coin blu-tacked to blade TIP (final method):**

| Metric | Measured |
| --- | --- |
| Score under fault | **0.70–0.91 sustained**; 38/42 consecutive windows ≥ 0.70 over ~40 s |
| RMS under fault | ~0.31 g vs ~0.015 healthy (≈ 20×), no decay |
| Reason strings | `rms 5.8–8.6 sigma from healthy baseline` |
| Fusion (no phone yet) | `watch` — correct: anomaly without visual confirmation never alerts |
| Recovery after coin off | scores back to 0.07–0.19 within ~15 s |

Earlier attempt with the coin **mid-blade** peaked at 0.91 but decayed to ~0.35
within 30 s (blu-tack crept toward the hub under centrifugal force → imbalance
torque shrank). **Tip placement is the demo method; press hard.**

## Corrections discovered (docs elsewhere may still say otherwise)

1. **MPU6050 wiring: use the dedicated SDA/SCL pins, NOT A4/A5.** On the UNO Q
   (STM32U585 + Zephyr core) the classic-UNO assumption "A4/A5 = I2C" does not
   hold: with SDA→A4/SCL→A5 a full-bus I2C scan found **zero devices**. Moving
   the same two jumpers to the dedicated **SDA/SCL pins on the digital-side
   header (next to AREF)** made the sensor answer at 0x68 immediately.
   VCC→3.3 V and GND are unchanged. Matches UNO Q forum reports.
2. **Hotspot must be forced to 2.4 GHz.** With Band = "Any available" the UNO Q
   could not see the SSID at all (`No network with SSID ... found`). Settings →
   Mobile hotspot → Edit → Band → 2.4 GHz fixed the scan instantly. Also turn
   **Power saving OFF** or the hotspot silently self-disables when 0 devices are
   connected.
3. **Baseline save path inside the App Lab container.** `main.py` resolved the
   baseline three directories up, which inside the container is `/` (read-only)
   → `PermissionError` crash after learning. Fixed: save next to `main.py`
   (`Path(__file__).resolve().parent`). Note: the container filesystem is fresh
   per run, so **the baseline re-learns (~25 s) on every app start** — plan for
   it in the demo timeline.
4. **App Lab import is zip-only, and the zip must use forward slashes.** A
   PowerShell `Compress-Archive` zip (backslash entries) fails with
   "main python file missing". Zip with Python `zipfile` or any spec-compliant
   tool; layout at zip root: `app.yaml`, `python/`, `sketch/`, plus
   `python/requirements.txt` (App Lab auto-installs it — this is how numpy gets
   onto the board) and `sketch/sketch.yaml` (fqbn `arduino:zephyr:unoq`).
5. **The app folder must be self-contained.** The container only receives the
   app folder, so `anomaly_detector.py` and `feature_extractor.py` are vendored
   into `app/python/` beside `main.py` (canonical copies remain in
   `device_unoq/`).
6. **The sketch now runs a live I2C bus scan when the sensor is missing**
   (`sensor_status()`): logs distinguish dead bus / wrong address (0x69, AD0
   strapped) / wake failure, and it retries the wake so a reseated jumper
   recovers without a re-flash.
7. **`replay_demo.py` needed the self-signed-TLS bypass** (same
   `ssl._create_unverified_context()` fix as `publish_event.py`/`main.py`) —
   it is the level-4 fallback and must work against the HTTPS hub.

## Operational notes for event day

- Sketch probes the sensor **once at boot**; after any rewiring, re-Run the app
  (the scan/retry in `sensor_status()` softens this, but re-Run is the sure path).
- Baseline is specific to **fan speed and mount position**. Mount the sensor in
  its final position, pick the demo speed, then let it learn. Re-learn after any
  change (restart the app — fresh container = fresh learn).
- One OpenOCD `verify failed` + self-corrected retry was observed during
  flashing; harmless once, but re-Run if the sketch acts dead after flashing.
- Hub-side liveness check used throughout (PC, venv):
  `GET https://127.0.0.1:8000/api/events` — count `source_device == "uno_q"`.
- Reset between runs: `curl -k -X DELETE https://127.0.0.1:8000/api/events`.

## Environment node — Circuit Playground Classic (added later on July 11)

Sound (onboard mic) + heat (onboard thermistor) node in
[device_playground/](../device_playground/): firmware streams
`ENV,<temp_c>,<sound_rms>,<sound_p2p>` at 2 Hz on USB serial **and** the TX/RX
pads simultaneously.

- Flash: Arduino IDE (the Classic is not an App Lab board), board "Adafruit
  Circuit Playground", library "Adafruit Circuit Playground". Sketch 15,774
  bytes (55% of 28 KB flash).
- **Verified:** clap → `sound_rms` spike flagged `<< LOUD`; fingertip on the
  thermistor → temperature climb flagged `<< HOT` (`stream_events.py --watch`,
  ambient baseline learned from first 20 windows).
- Integration: `stream_events.py --server ...` posts `acoustic` + `thermal`
  events; the hub logs/broadcasts them without touching vibration/vision
  fusion; the dashboard deliberately skips unknown modalities (no crash).
- TX/RX → UNO Q D0/D1 is wired but the UNO Q-side UART mapping is
  **unverified** (same risk class as the A4/A5 I2C trap) — USB to the PC is
  the primary link.

## Not yet covered here

Phase 5 (phone visual confirmer), Phase 6 (full dress run), and the combined
two-device stream soak test — results to be appended after the phone rehearsal.
