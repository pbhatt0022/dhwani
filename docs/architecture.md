# Dhwani architecture

One sentence: the Arduino UNO Q feels vibration continuously, the Snapdragon phone
looks only when asked, the Snapdragon AI PC decides and explains, and Qualcomm
Cloud AI 100 sees only batched fleet aggregates — never the real-time loop.

## Devices and their jobs

| Device | Role | Why it must be this device |
| --- | --- | --- |
| Arduino UNO Q + MPU6050 | Continuous vibration sensing, anomaly scoring | Cheap, rigidly mountable, always-on — a phone is neither |
| Snapdragon phone | On-demand visual confirmation + real battery signal | Has the camera and the mobility; vision is only needed on cue |
| Snapdragon AI PC | Hotspot host, fusion, placement policy, dashboard, PC vision fallback | The always-powered hub with the compute and the screen |
| Qualcomm Cloud AI 100 | Fleet trend summaries from batched aggregates (stretch) | Long-term analytics don't belong in an edge decision loop |

The split is the point: this workflow is impossible on any single device.

## Data flow

```
 USB fan (rotating asset)
      │ vibration
      ▼
 UNO Q ─ STM32 MCU: samples MPU6050 @250 Hz over I2C (Wire, dedicated SDA/SCL pins)
      │            ring buffer → Bridge RPC "read_window"
      │ Linux side: Python fetches 1 s windows, computes features,
      │            scores vs healthy baseline
      │ HTTP POST /api/events            (everything on the AI PC's own
      ▼                                   Wi-Fi hotspot — no internet)
 AI PC hub (FastAPI)
      │ anomaly_suspected → cue via WebSocket /ws/phone
      ▼
 Phone web app: ROI frame-diff vs saved healthy reference
      │ HTTP POST /api/events (vision event, + battery heartbeats)
      ▼
 AI PC fusion: alert / suppress / watch  →  ticket, dashboard timeline
      │ (placement policy may move the vision task to the PC webcam
      │  when phone battery is low — same event schema, placement field flips)
      ▼
 Cloud AI 100 (stretch): hourly aggregates only, via Cirrascale
                         OpenAI-compatible inference endpoints
```

## UNO Q internal split (important, verified against Arduino docs)

The UNO Q is two processors. The **STM32U585 MCU owns the header pins and the
Qwiic connector** (`Wire` = the dedicated SDA/SCL pins on the digital header —
**not A4/A5**, verified on hardware July 11; Qwiic = I2C4 on PD12/PD13 = `Wire1`,
3.3 V only). The **Qualcomm QRB2210 runs Debian Linux** and owns networking and
Python. They communicate through Arduino's Bridge RPC. So sensing is split:
the sketch ([device_unoq/app/sketch](../device_unoq/app/sketch/sketch.ino))
samples; Python ([device_unoq/app/python](../device_unoq/app/python/main.py))
scores and ships events. On a laptop, the same Python modules run against a
software simulator instead ([device_unoq/sensor_reader.py](../device_unoq/sensor_reader.py)).

## Signal processing (device_unoq)

Every 1 s window: RMS, peak-to-peak, std, crest factor, dominant frequency,
spectral entropy. A healthy baseline (per-feature mean/std, learned in ~25 s at
startup) turns each window into z-scores; the anomaly score is a weighted-z
sigmoid: `sigmoid(0.45·z_rms + 0.35·z_peak + 0.20·z_entropy − 3)`. Deliberately
not a neural model: robust, explainable, trainable at the bench.

## Fusion rules (pc_orchestrator/fusion_engine.py)

```
suspicion        = 0.70·vibration + 0.20·audio + 0.10·persistence
visual_confirmed = vision_score ≥ 0.60
suppress         = vibration ≥ 0.70 AND vision < 0.40 AND duration < 3 s
alert            = suspicion ≥ 0.70 AND visual_confirmed
```

Persistence ramps over 3 consecutive anomalous windows, so a confirmed anomaly
escalates watch → watch → alert (~3 s) rather than alarming on the first window.
Severity: normal / watch / medium / high / critical. Every decision carries a
plain-language explanation; the suppression sentence is the product.

## Placement policy (pc_orchestrator/placement_policy.py)

`cost = 0.35·latency + 0.25·battery + 0.20·thermal + 0.15·availability + 0.05·network`
per device; lowest cost wins, with hysteresis so it never flaps. Battery only
penalizes below 25% (real Battery Status API readings, plus a disclosed demo
override). Thermal is simulated and labeled. When the phone loses, the PC webcam
runs the identical ROI-diff logic and emits the identical event schema with
`placement: "ai_pc"`.

## Message schema (one schema, all devices)

Sensor event (UNO Q → hub):

```json
{"event_id": "evt_fan_01_1783352452104", "machine_id": "fan_01",
 "timestamp": "2026-07-11T14:31:18+05:30", "source_device": "uno_q",
 "device_role": "edge_sensing_node", "modality": "vibration", "window_ms": 1000,
 "features": {"rms": 0.18955, "peak_to_peak": 0.78815, "std": 0.18955,
              "crest_factor": 2.143, "dominant_frequency_hz": 47.0,
              "spectral_entropy": 0.1295},
 "baseline_reference": "baseline_fan_01", "anomaly_score": 0.87,
 "status": "anomaly_suspected", "reason": "rms 3.2 sigma from healthy baseline"}
```

Vision event (phone or PC — only `placement` changes):

```json
{"event_id": "evt_fan_01_1783352452104", "machine_id": "fan_01",
 "timestamp": "2026-07-11T14:31:21+05:30", "source_device": "snapdragon_phone",
 "device_role": "visual_confirmation_node", "modality": "vision",
 "placement": "phone", "vision_score": 0.91, "label": "visible_change",
 "battery_percent": 78, "status": "confirmed",
 "reason": "ROI difference vs healthy reference: 0.91"}
```

Fusion event (hub decision):

```json
{"event_type": "fusion", "event_id": "evt_fan_01_1783352452104",
 "machine_id": "fan_01", "timestamp": "2026-07-11T14:31:22+05:30",
 "source_device": "snapdragon_ai_pc", "device_role": "fusion_orchestrator",
 "decision": "maintenance_alert", "severity": "high", "confidence": 0.89,
 "false_alarm_suppressed": false, "modalities_used": ["vibration", "vision"],
 "explanation": "Mechanical anomaly detected by vibration and corroborated visually."}
```

Policy event:

```json
{"event_type": "policy_update", "task": "visual_confirmation",
 "previous_placement": "phone", "new_placement": "ai_pc",
 "timestamp": "2026-07-11T14:33:04+05:30",
 "reason": "Phone battery 15% (battery_status_api); cost phone=0.27 vs ai_pc=0.22",
 "battery_phone": 15, "battery_source": "battery_status_api"}
```

Alerts additionally produce a `ticket` event (`ticket_id`, `severity`,
`recommended_action`, `sop_reference`) — the action is chosen from the demo
maintenance SOP ([demo_sop.md](demo_sop.md)) by severity; an optional SLM/NPU hook
may rewrite the wording but never the policy. All events land in an append-only JSONL log
(`pc_orchestrator/events.jsonl`) that survives restarts, and stream to the
dashboard over WebSocket.

## Edge-first stance

The entire decision loop is local to the hotspot. The stretch cloud integration
sends only `{machine_id, hour, mean_score, anomaly_count, alerts, suppressions}`
aggregates outward — raw signals never leave the edge.
