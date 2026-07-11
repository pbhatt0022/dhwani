# Known issues, resolutions, and decisions

Every non-obvious problem hit on this project, what fixed it, and **why that fix
was chosen** — so nobody (human or AI agent) re-debugs a solved problem or
"corrects" a deliberate decision. Ordered by layer. Measured evidence lives in
[bringup_test_results.md](bringup_test_results.md).

> **For AI coding agents:** read this file before changing wiring guidance,
> network/TLS code, App Lab packaging, baseline logic, or thresholds. Items
> marked **DECISION** are intentional; do not "fix" them without asking.

## Hardware / wiring

### 1. MPU6050 not detected on A4/A5 — use the dedicated SDA/SCL pins
- **Symptom:** `mpu6050_not_found`; a full I2C bus scan (0x08–0x77) finds zero
  devices, sensor power LED lit.
- **Root cause:** on the UNO Q (STM32U585, Zephyr core) the classic-UNO rule
  "A4/A5 = I2C" does not hold. `Wire` maps to the **dedicated SDA/SCL pins on
  the digital header next to AREF**.
- **Resolution (verified July 11):** move SDA/SCL jumpers to the dedicated
  pins; sensor answers at `0x68` immediately. VCC→3.3 V, GND unchanged.
- **Rationale for 3.3 V (never 5 V):** both sides are 3.3 V logic; the
  breakout's pull-ups reference VCC, so 5 V would drag SDA/SCL above the
  STM32's tolerance. At 3.3 V no level shifter is needed.

### 2. Sketch probes the sensor only at boot
- **Symptom:** wiring fixed, but status stays `mpu6050_not_found` forever.
- **Root cause:** `mpuWake()` ran only in `setup()`.
- **Resolution:** `sensor_status()` now runs a live bus scan when the sensor is
  missing and retries the wake, so a reseated jumper recovers without a
  re-flash. The scan output also names the failure class: `i2c_scan_empty`
  (wiring/power/solder) / `i2c_found:0x69` (AD0 strapped high → change
  `MPU_ADDR`) / `found_0x68_but_wake_failed` (bad chip → use the spare).
- **DECISION:** keep the scan in the demo build — costs nothing when healthy
  (early-returns `ok`) and is the single best field diagnostic.

### 3. Coin placement: blade TIP, pressed hard
- **Symptom:** fault score peaked 0.91 then decayed to ~0.35 in 30 s with the
  coin still on.
- **Root cause:** blu-tack creeps toward the hub under centrifugal force;
  imbalance torque scales with radius.
- **Resolution (verified):** coin at the blade tip → 38/42 windows ≥ 0.70
  sustained 40 s+ with no decay.
- **ADXL345 note:** the spare ADXL345 is **not supported** — different address
  (0x53), registers, byte order, and scale. Porting is ~45 min of untestable
  firmware risk; the decision was to solder the MPU6050 instead.

## Network

### 4. UNO Q cannot see the hotspot SSID — force 2.4 GHz
- **Symptom:** `Error: No network with SSID '...' found` from nmcli; phone sees
  the network fine.
- **Root cause:** Windows Mobile Hotspot "Band = Any available" picks 5/6 GHz;
  the board's scan misses it.
- **Resolution:** Settings → Mobile hotspot → Edit → **Band = 2.4 GHz**. SSID
  appeared on the very next scan.
- Also: **Power saving = OFF**, or the hotspot auto-disables whenever 0 devices
  are connected (guaranteed mid-setup outage).

### 5. Devices can't reach the hub — it's always the firewall
- **Resolution:** the elevated `netsh advfirewall ... localport=8000` rule from
  [event_day_bringup.md](event_day_bringup.md) §2. Existing "Python" allow
  rules cover other interpreters, not this venv.
- **Verify end-to-end from the client device**, not the PC:
  `curl -k -s -o /dev/null -w "%{http_code}\n" https://192.168.137.1:8000/` → `200`.

### 6. DECISION — self-signed TLS with verification disabled in device clients
- The hub must run HTTPS (`key.pem`/`cert.pem`, gitignored — carry on USB)
  because the phone camera API requires a secure context.
- Device-side posters (`main.py`, `publish_event.py`, `replay_demo.py`) use
  `ssl._create_unverified_context()` when the server is https.
- **Rationale:** private hotspot, demo-only, no internet in the loop; cert
  pinning is the post-demo upgrade path. Do not "fix" this by enabling
  verification — a fresh venue cert would break every device at the worst time.
- All three posters carry the same fix; `replay_demo.py` was the one initially
  missed (found July 11 — it crashed against the TLS hub).

## App Lab / UNO Q platform

### 7. App Lab import: zip-only, forward-slash paths, strict layout
- **Symptom:** "invalid app: bad request: main python file missing from app".
- **Root cause:** PowerShell `Compress-Archive` writes backslash entry names;
  App Lab (cross-platform) requires `python/main.py` with forward slashes.
- **Resolution:** build the zip with [make_app_zip.py](../device_unoq/make_app_zip.py)
  (Python `zipfile`, spec-compliant). Required layout at zip root: `app.yaml`,
  `python/` (with `main.py` + `requirements.txt`), `sketch/` (with `sketch.ino`
  + `sketch.yaml`, fqbn `arduino:zephyr:unoq`).
- Apps live **on the board** (`/home/arduino/arduinoApps`), not the PC —
  re-flashing the board OS erases them; keep the zip as the source of truth.

### 8. Python runs in a container on the board — three consequences
- **Self-containment:** the container gets only the app folder, so
  `anomaly_detector.py` and `feature_extractor.py` are **vendored into
  `app/python/`**. Canonical copies stay in `device_unoq/`; `main.py`'s
  sys.path insert prefers the canonical ones when run from the repo, so the
  copies only take effect on the board. Keep both in sync when editing.
- **Baseline path:** resolving three dirs up lands on `/` (read-only) →
  `PermissionError` crash after learning. Fixed: save next to `main.py`
  (`Path(__file__).resolve().parent`).
- **No persistence:** the container filesystem is fresh per run → **the
  baseline re-learns (~25 s) on every app start**. DECISION: acceptable —
  re-learning per start is actually desirable at the venue (new mount, new
  fan); budget the 25 s in the demo timeline.
- **Dependencies:** `python/requirements.txt` is auto-installed by App Lab on
  deploy (needs internet once). Offline fallback: `sudo apt install
  python3-numpy` on the board.
- **Logs:** `docker logs --tail 20 dhwani-edge-node-main-1` on the board shell.
  An unhandled exception in the user loop shuts the whole app down — if "the
  app keeps stopping", read the traceback here first.

## AI PC (Windows ARM64)

### 9. venv breaks when the Python it wrapped disappears
- **Symptom:** `did not find executable at 'C:\Python314\python.exe'`.
- **Root cause:** venvs hard-code the interpreter path; the machine had moved
  from Python 3.14 to 3.13 ARM64.
- **Resolution:** delete and rebuild the venv, then offline-install:
  `pip install --no-index --find-links wheels\win_arm64-cp313 -r
  pc_orchestrator\requirements.txt -r device_unoq\requirements.txt`
  (all 18 wheels ship in `wheels/`, no internet needed).

### 10. No opencv-python wheel for Windows ARM64
- Scene-4 PC-vision fallback on the Snapdragon PC emits clearly-labeled
  SIMULATED confirmations. The real webcam+cv2 path ran on the x64 dev laptop
  (July 10). **Disclose it exactly that way if asked.**

## Detection / tuning

### 11. Baseline quality gates everything
- The z-score baseline is specific to **fan speed, mount position, and mount
  stiffness**. Learn it: final mount position, demo speed, hands off, fan
  healthy. Re-learn (restart the app) after any change. A baseline learned
  during a disturbed period widens std and numbs the detector.
- **DECISION — thresholds stay heuristic** (`Z_SIGMOID_CENTER=3.0`,
  `ANOMALY_THRESHOLD=0.70` in `app/python/main.py`): explainable, trainable in
  30 s at the bench, and the demo narrative depends on the "reason" sentence.
  Re-learn the baseline before touching either knob.
- Verified bands (this fan): healthy 0.07–0.20; coin-at-tip fault 0.70–0.91.

### 12. Fusion never alerts on vibration alone — by design
- An `anomaly_suspected` stream without visual confirmation produces `watch`
  (or escalation), never `maintenance_alert`. If "the alert doesn't fire" while
  only the UNO Q is running, that is correct behavior, not a bug — the phone
  (or PC-vision fallback) must confirm. See
  [fusion_engine.py](../pc_orchestrator/fusion_engine.py) and its tests.
