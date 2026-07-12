# Project context

Current source of truth for coding agents and maintainers. The repo is one unified Dhwani codebase: live multi-device demo, predictive-maintenance workflow fleet, factory-floor stream, regional voice alerts, and SOP-grounded tickets.

## Product

Dhwani is explainable predictive maintenance for rotating machinery. The UNO Q listens continuously for vibration anomalies, the Snapdragon phone confirms visual change on cue, and the Snapdragon AI PC hosts the hub, dashboard, fusion logic, placement policy, predictive-maintenance analysis, voicebot, and SOP-grounded tickets. Cloud AI 100 remains a stretch/optional fleet-summary path only; the real-time decision loop is local.

## Runtime surfaces

- `/` control-room dashboard.
- `/floor` factory-floor view with offline CSV fallback and live WebSocket stream.
- `/pm` predictive-maintenance view over `dashboard/fleet_data/`.
- `/phone/` zero-install phone camera app.
- `/api/events`, `/ws/dashboard`, `/ws/phone` live event fabric.
- `/api/pm`, `/api/machines`, `/api/voicebot/*`, `/api/ask` analysis, voice, and SOP APIs.

## Code layout

- `device_unoq/`: vibration node, simulator, UNO Q App Lab sketch/Python app, shipped demo baselines/models.
- `device_playground/`: heat/sound/power node, simulator, Isolation Forest detector.
- `pc_orchestrator/`: FastAPI hub, fusion, placement, PM detector, SOP grounding, voice, fleet stream.
- `dashboard/`: control-room, PM, and floor dashboards plus vendored fonts and demo CSVs.
- `phone_web/`: phone visual confirmation app.
- `demo/`: zero-hardware replay and sample-data generators.
- `testing/`: detector benchmark methodology/results.
- `tests/`: current regression suite.

## Current logic

- Fusion: `suspicion = 0.70*vibration + 0.20*thermal_acoustic_power + 0.10*persistence`. Alert requires suspicion >= 0.70 and vision >= 0.60. Short vibration spikes with negative vision are suppressed; persistent unconfirmed anomalies escalate to watch.
- Placement: battery/thermal/availability/network/latency heuristic with hysteresis. Low phone battery moves visual confirmation to the AI PC path.
- Final detector: per-channel profile deviation + Isolation Forest + frozen anchor, healthy-max fan cutoffs, cross-channel spike detector, and numpy LSTM prognosis.
- SOP grounding: deterministic Appendix-A action lookup first; maker-checker SLM text is optional. If grounding/model calls fail, tickets use verbatim SOP text.
- Voice: default `echo` provider works offline. `SARVAM_API_KEY` enables Sarvam translation/TTS. `DHWANI_SLM=off` disables SLM generation.

## Dependencies

Use the root `requirements.txt` to install the unified codebase. Device-specific files stay available for lean hardware installs:

```bash
pip install --only-binary :all: -r requirements.txt
```

The hub requirements include the PM detector stack (`pandas`, `scikit-learn`, `joblib`) because `api_server.py` imports and warms `csv_analysis` at startup. `opencv-python` remains optional for the PC webcam vision fallback.

## Tests

```bash
python -m pytest tests
```

Current suite covers final detector/PM analysis, fusion, placement, and SOP grounding.

## Operational notes

- `pc_orchestrator/events.jsonl`, `pc_orchestrator/fleet_cache/`, `.env`, certs, local agent folders, and temp/cache folders are ignored runtime/local artifacts.
- The repo may live in OneDrive; some files can be read-only until touched.
- `DHWANI_IFOREST_JOBS` controls IsolationForest parallelism. Default is `1` for reliable Windows execution; raise it on machines where joblib workers are allowed.
- Phone camera needs HTTPS off localhost. Use `key.pem`/`cert.pem` locally or generate fresh self-signed certs as described in `docs/hardware_setup.md`.
