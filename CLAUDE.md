# Dhwani — agent guide

Multi-device edge condition-monitoring demo (Snapdragon Multiverse Hackathon).
UNO Q senses vibration → phone visually confirms → AI PC hub fuses, suppresses
false alarms, serves the dashboard. Humans start at [README.md](README.md);
the full doc map is [docs/README.md](docs/README.md), and
[docs/project_context.md](docs/project_context.md) is the current-state map of
the whole project.

## Read before changing anything

- **[docs/known_issues.md](docs/known_issues.md)** — every solved problem,
  the fix, and the rationale. Items marked **DECISION** are intentional
  (self-signed-TLS bypass, heuristic thresholds, per-start baseline re-learn,
  vendored modules in `device_unoq/app/python/`). Do not "fix" them.
- **[docs/bringup_test_results.md](docs/bringup_test_results.md)** — measured,
  hardware-verified results (July 11) incl. healthy/fault score bands. If a
  proposed change contradicts these numbers, the change is wrong.
- **[docs/event_day_bringup.md](docs/event_day_bringup.md)** — the sequenced
  venue runbook with checkpoints; [docs/hardware_setup.md](docs/hardware_setup.md)
  is the reference detail behind it.
- **[docs/architecture.md](docs/architecture.md)** — message schema, fusion
  rules, device split.

## Hard-won facts (violating these costs hours)

- **MPU6050 wiring:** dedicated SDA/SCL pins on the digital header (next to
  AREF), **not A4/A5** — on the UNO Q's Zephyr core A4/A5 is not the `Wire`
  bus. VCC→3.3 V, never 5 V.
- **Hotspot:** Band must be 2.4 GHz (board can't see 5 GHz SSID); Power saving
  OFF; firewall rule for TCP 8000 required.
- **App Lab:** runs on the host PC; import is zip-only with forward-slash
  entries — build with `python device_unoq/make_app_zip.py`. The Python side
  runs in a Docker container on the board (`docker logs
  dhwani-edge-node-main-1` from the board shell); container FS is fresh per
  run, so the baseline re-learns each start.
- **Hub is always HTTPS** (self-signed; phone camera needs it). Device posters
  deliberately skip cert verification.
- **Fusion never alerts on vibration alone** — `watch` without visual
  confirmation is correct behavior, not a bug.
- `device_unoq/app/python/anomaly_detector.py` and `feature_extractor.py` are
  vendored copies; canonical versions are in `device_unoq/`. Edit both or
  regenerate the app zip after editing the canonical ones.
- `device_playground/` is the sound+heat node (Circuit Playground **Classic** —
  Arduino IDE, not App Lab). Primary link is USB serial to the PC
  (`stream_events.py`); its TX/RX→UNO Q D0/D1 wiring is an UNVERIFIED stretch
  path. The hub logs its `acoustic`/`thermal` events but fusion and the
  dashboard deliberately ignore unknown modalities.

## Commands

```bash
# venv is Python 3.13 ARM64; offline install:
pip install --no-index --find-links wheels/win_arm64-cp313 -r pc_orchestrator/requirements.txt -r device_unoq/requirements.txt
# tests (10 total):
python tests/test_fusion_engine.py && python tests/test_policy.py
# hub (TLS certs gitignored — see event_day_bringup.md Phase 0):
python -m uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000 --ssl-keyfile key.pem --ssl-certfile cert.pem
# zero-hardware demo:
python demo/replay_demo.py --fresh --server https://localhost:8000
# reset event log between runs:
curl -k -X DELETE https://127.0.0.1:8000/api/events
```

After hardware-affecting changes, append findings to
[docs/bringup_test_results.md](docs/bringup_test_results.md) and new
issues/decisions to [docs/known_issues.md](docs/known_issues.md).
