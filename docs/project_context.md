# Project context — read this first if you are a coding agent

Everything needed to be current on this project, big and small. Last updated July 7,
2026 (event minus 4 days). Deeper detail lives in the sibling docs; this file is the map.

## The event

- **Snapdragon Multiverse Hackathon, Bengaluru** — Qualcomm building, **July 11–12
  2026, 10:00 AM start**, ~50 teams.
- **All team members must register by July 8** (hard external deadline).
- Submission = this GitHub repo, submitted via a **Microsoft Form shared at event
  start**. Prize eligibility = compliant repo by deadline **+ a live demo**. Rules
  require: README with team names/emails + from-scratch setup + run instructions,
  open-source license, majority of components running at the edge. Tests are an
  explicitly listed nice-to-have (we have them).
- Judging emphasis (from the briefing call): impact, accessibility, scalability.
  Target category: **Multi-Device Innovation** — multiple provided devices, clearly
  distributed functionality, end-to-end workflow impossible on one device.
- Provided per team: Snapdragon X Copilot+ PC (**Windows ARM64**), a Snapdragon
  phone, an **Arduino UNO Q**, and Qualcomm Cloud AI 100 access. Modulino sensors
  available are buzzer/knob/thermal only — **no accelerometer, so we bring our own**.
- The full strategy/plan document lives OUTSIDE the repo:
  `C:\Users\priya\Downloads\Snapdragon Plan (1).md` (v2).

## The product in one paragraph

Dhwani = explainable predictive maintenance for India's MSMEs from three devices they
already understand. UNO Q + MPU6050 feels vibration continuously and scores anomalies
against a learned healthy baseline; a Snapdragon phone (zero-install web app) visually
confirms on cue; the Snapdragon AI PC hosts its own Wi-Fi hotspot, fuses the evidence,
suppresses false alarms (bench bump = vibration spike + no visual change → SUPPRESSED,
with a plain-sentence reason), issues tickets, and moves the vision task to its own
webcam when the phone battery runs low. Cloud gets batched aggregates only, never the
decision loop. Pitch line: *a single sensor creates alarms; Dhwani creates evidence.*
Demo = 5 scenes (see [demo_script.md](demo_script.md)); scene 3 (suppression) is the
money shot.

## Architecture constants (source of truth = code; these are current values)

- **Fusion** ([pc_orchestrator/fusion_engine.py](../pc_orchestrator/fusion_engine.py)):
  `suspicion = 0.70·vib + 0.20·audio + 0.10·persistence`; alert when suspicion ≥ 0.70
  AND vision ≥ 0.60; suppress when vib ≥ 0.70 AND vision < 0.40 AND duration < 3 s;
  persistence reaches 1.0 after 3 consecutive anomalous windows
  (`WINDOWS_TO_FULL_PERSISTENCE` in api_server.py) → a confirmed anomaly escalates
  watch → watch → ALERT over ~3 windows by design.
- **Vision timeout**: 8 s (`VISION_TIMEOUT_S`); no reply → fuse with
  `vision_available=False` → watch/medium, never an alert. The server auto-generates
  PC-fallback vision ONLY when placement == "ai_pc".
- **Placement** ([placement_policy.py](../pc_orchestrator/placement_policy.py)):
  weights 0.35 latency / 0.25 battery / 0.20 thermal / 0.15 availability / 0.05
  network; battery only penalizes below 25%; hysteresis margin 0.03; with defaults the
  phone→PC switch happens around ≤16% battery (demo uses 15).
- **Anomaly scoring** ([anomaly_detector.py](../device_unoq/anomaly_detector.py)):
  z-scores on rms/peak_to_peak/spectral_entropy weighted 0.45/0.35/0.20,
  `sigmoid(weighted − 3.0)`; `Z_SIGMOID_CENTER` and `ANOMALY_THRESHOLD` (0.70, in
  publish_event.py and app/python/main.py) are THE tuning knobs for real hardware.
- **Sampling**: UNO Q sketch 250 Hz / 256-sample window; laptop publish_event.py
  defaults 500 Hz / 1 s. Phone & PC vision share `SCALE = 5.0` (camera_roi.js ↔
  pc_vision_fallback.py — keep in sync).
- **Schema**: one JSON schema for sensor/vision/fusion/policy/ticket events, real
  samples in [architecture.md](architecture.md). Append-only JSONL log at
  `pc_orchestrator/events.jsonl` (gitignored). `DELETE /api/events` resets it.

## UNO Q — the finding that changed the design (July 7, verified vs Arduino docs)

The UNO Q's **header pins and Qwiic connector belong to the STM32U585 MCU**, not the
Linux processor (Qwiic = I2C4 on PD12/PD13, 3.3 V, `Wire1`; headers A4/A5 = `Wire`).
Linux (Qualcomm QRB2210, Debian) ↔ MCU via Arduino **Bridge RPC** (sketch:
`Bridge.provide(name, fn)`; Python: `Bridge.call(name)` via `arduino.app_utils`;
never call Bridge.call inside a provide handler — deadlock). So the primary sensing
path is the App Lab app in [device_unoq/app/](../device_unoq/app/): sketch samples →
ring buffer → Python fetches CSV windows → scores → POSTs. Direct `/dev/i2c` from
Linux MAY exist but is undocumented — treat `publish_event.py` without `--simulate`
as a venue-day fallback experiment only. Wi-Fi join from the UNO Q shell:
`sudo nmcli d wifi connect <SSID> password <PW>`. This app is **untested on hardware**
(no board until event day) — it compiles from documented APIs; expect to debug it in
event hour 1.

## SOP grounding layer (integrated July 11 — see docs/sop_grounding.md)

Tickets are SOP-grounded: `sop_rag.py` indexes `docs/SOP_EDGE_BLR_01.md`
(section-aware chunks, citable §refs, deterministic Appendix-A
`(fault_code, severity) → action` lookup), `grounded_agent.py` runs a
maker-checker SLM pass (Ollama phi4-mini by default, `DHWANI_SLM_URL` to swap),
and `ticket_generator.classify_fault` maps detector evidence onto the SOP §8
taxonomy. Any failure → verbatim SOP action ships. `POST /api/ask` answers
policy questions with §-citations. Ticket events now carry `fault_code`,
`sop_reference`, `generation_path` — both dashboards display them.
**chromadb has NO win_arm64 wheels** (verified on an ARM64 machine July 11) —
on the Snapdragon PC the layer runs on sop_rag's built-in pure-Python store
(hashing embeddings), zero extra deps; chromadb is an optional x64-only upgrade.

## Cloud AI 100 = Cirrascale inference (not storage)

"Register on Servascale for $3 credits" from the briefing = **Cirrascale Inference
Cloud**: OpenAI-compatible endpoints at `https://aisuite.cirrascale.com/apis/v2/`,
API keys from the account page, LLMs running on Cloud AI 100 Ultra. It does
**inference only** — so the stretch (event hours 12–18, only after scenes 2–3 are
green) is: PC batches hourly aggregates → Cloud AI 100 LLM writes the fleet
summary/maintenance report → dashboard cloud tile. Nothing implemented yet; ask
mentors in hour 1 for the model list.

## Environment constraints (will bite you if ignored)

- **Dev laptop**: Windows 11 x64, Python 3.14.3 (`py`). An **App Control policy
  blocks compiled-from-source builds** → every pip install MUST be
  `--only-binary :all:`. (numpy 2.3.1 had no cp314 wheel and tried to compile →
  fail; pins were re-frozen from a real wheels-only install: numpy 2.5.1,
  fastapi 0.139.0, pydantic 2.13.4, uvicorn 0.50.2, websockets 16.0, qrcode 8.2.)
- **Snapdragon PC (venue)**: ARM64 Windows. Install **Python 3.13 ARM64**;
  `wheels/win_arm64-cp313/` (gitignored — carry on 2 USB sticks) has the whole stack;
  verified every package incl. numpy + pydantic_core ships win_arm64 cp313 wheels.
  Offline install command in [hardware_setup.md](hardware_setup.md).
- **smbus2 imports only on Linux** (needs `fcntl`); on Windows `make_sensor()`
  catches it and falls back to the simulator — expected, not a bug.
- **opencv-python is optional**; without it pc_vision_fallback emits clearly-labeled
  SIMULATED confirmations (fine for rehearsal, install cv2 + webcam to make scene 4 real).
- **getUserMedia needs HTTPS**: `key.pem`/`cert.pem` exist locally (gitignored,
  generated July 6, 30-day validity). Git Bash gotcha: prefix openssl with
  `MSYS_NO_PATHCONV=1` or `-subj "/CN=..."` gets mangled into a Windows path.
- Repo lives in OneDrive (`C:\Users\priya\OneDrive\Documents\qualcomm`);
  `.claude/launch.json` runs uvicorn on port 8000 for preview tooling.
- Windows background processes: killing a Git-Bash background job does NOT kill the
  python child — a stray `publish_event.py --simulate fault` once flooded the server
  for 10 minutes. Kill via `Get-CimInstance Win32_Process` + Stop-Process.
- Venue networking: PC mobile hotspot (typically 192.168.137.1) + the netsh firewall
  one-liner (hardware_setup.md §2) — the classic silent failure.

## Design system (read docs/PRODUCT.md before changing any UI)

Veri-health-app-inspired bento (user-chosen reference), industrial-semantics
underneath: near-black `#0b0b0c`, 26px-radius tiles, **inverted aura** backgrounds
(dark center blooming to the tile's tint), tints ARE state (sage healthy / blue
investigating / amber watch+suppressed / red alert), Doto dot-matrix for annunciator
words, Instrument Sans for UI (both **vendored** in dashboard/fonts, OFL — venue has
no internet), chartreuse `#d7e05e` accent for the signal wave + markers. Motion only
at state changes (one pulse; a breathe while INVESTIGATING), `prefers-reduced-motion`
honored, aria-live regions on state/explanation/timeline, canvas colors read from CSS
tokens at load. Two-tier captions: tracked-uppercase on instrument tiles, quieter on
`#aside` utility tiles — deliberate, documented in PRODUCT.md.

## Conventions (user rules — do not violate)

1. **NEVER add AI attribution anywhere**: no Co-Authored-By, no "generated with"
   lines, no contributor credits. Commits are authored by Priyanka Bhatt only, plain
   descriptive messages.
2. Minimalism: stdlib first, no new dependencies without clear need; deliberate
   shortcuts carry `ponytail:` comments naming the ceiling and upgrade path.
3. Ask before committing/pushing — the user has interrupted commits to review.
4. Requirements stay pinned; constants that must match across files are commented as
   such (SCALE, sample rates).

## Verified vs. not (as of July 7)

**Verified working**: full 5-scene replay end-to-end (many runs); 10/10 tests; fresh
wheels-only venv install; dashboard + phone UI in browser incl. an a11y/design audit
(5 findings found and fixed: disabled-button specificity, state-word clamp overflow,
aria-live, canvas token colors, caption tiers); simulator fault/healthy separation
(healthy ≈ 0.16, fault = 1.0); ARM64 wheel availability.

**Not yet done/tested**: phone app on a real Android (HTTPS path prepared, untested);
any real accelerometer (not purchased yet); UNO Q app on hardware (no board until
event); Cirrascale API (no credits yet); cloud trend stretch (not implemented);
backup video; teammate names in README; dress rehearsal.

## Git state

Remote `https://github.com/pbhatt0022/dhwani`, branch `main`. Pushed: `dff34b0`
(v1 everything), `87a0571` (demo docs + wheels procedure), `da3a61c` (repo refs).
**Uncommitted in the working tree right now**: judge-first README rewrite,
docs/architecture.md, this file, device_unoq/app/ (UNO Q App Lab app),
hardware_setup UNO Q/Cirrascale sections, PRODUCT.md moved into docs/. The user
interrupted two commit attempts — get explicit approval before committing.

## Immediate TODO (owner: Priyanka, deadlines real)

1. **July 8 hard deadline**: every team member registered.
2. Buy: 2× GY-521 MPU6050 + 1× ADXL345 (**pre-soldered headers** — the classic trap),
   2× 5V USB fans, F-F + M-F jumpers, power bank, phone tripod, USB webcam, extension
   cord, blu-tack/coins (blade imbalance weight), USB-C cables, 2 USB sticks.
3. Test `/phone/` on a real Android over HTTPS (single most valuable remaining test).
4. Teammate names/emails → README Team section.
5. July 10: dress rehearsal ×5 + record the backup video.

## Key commands

```bash
# hub (add --ssl-keyfile key.pem --ssl-certfile cert.pem for the phone camera)
.venv\Scripts\python.exe -m uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000
# full zero-hardware demo (server must be running)
.venv\Scripts\python.exe demo\replay_demo.py --fresh
# tests
.venv\Scripts\python.exe tests\test_fusion_engine.py && .venv\Scripts\python.exe tests\test_policy.py
# simulated sensor stream (rehearsal / fallback ladder level 3)
cd device_unoq && ..\.venv\Scripts\python.exe publish_event.py --simulate fault
# offline install on the Snapdragon PC (Python 3.13 ARM64)
pip install --no-index --find-links wheels\win_arm64-cp313 -r pc_orchestrator\requirements.txt -r device_unoq\requirements.txt
```
