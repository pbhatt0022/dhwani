# device_playground - heat / sound / power node

A second Dhwani edge node for the Adafruit Circuit Playground. Where the UNO Q is the vibration ear, the Playground is the skin: temperature, sound envelope, and power draw scored with Isolation Forest plus a per-channel rolling baseline.

The point: a bearing can overheat, draw abnormal power, or get louder before vibration spikes. These signals catch failures vibration alone misses, and they corroborate real vibration anomalies so the hub can distinguish a real fault from a bench bump.

## Files

| File | Role | Mirrors |
| --- | --- | --- |
| `sensor_reader.py` | Circuit Playground serial driver + software simulator | `device_unoq/sensor_reader.py` |
| `feature_extractor.py` | per-channel rolling mean / std / slope / range | `device_unoq/feature_extractor.py` |
| `anomaly_detector.py` | Isolation Forest + rolling-mean self-baseline | `device_unoq/anomaly_detector.py` |
| `publish_event.py` | sample -> features -> score -> POST to the hub | `device_unoq/publish_event.py` |
| `firmware/code.py` | CircuitPython: streams `temp_c,sound_rms,power_w` over USB serial | `device_unoq/app/sketch/sketch.ino` |

## Detector design

Two detectors are combined:

1. Isolation Forest learns healthy windows and flags departures without needing fault labels.
2. Rolling-mean baseline compares each channel against its own recent median/IQR and names the channel that moved.

Final `anomaly_score = max(iso_score, baseline_score)`. Either detector can raise suspicion, and the baseline supplies the human-readable reason. The model is seeded at 42, matching the fleet models.

## Run it (simulator, no hardware)

```bash
cd device_playground
pip install --only-binary :all: -r requirements.txt

# 1) learn the healthy profile once, then exit
python publish_event.py --simulate healthy --learn-baseline 25

# 2) stream events against a running hub
python publish_event.py --server http://localhost:8000 --simulate overheat
python publish_event.py --server http://localhost:8000 --simulate noise
python publish_event.py --server http://localhost:8000 --simulate power
python publish_event.py --server http://localhost:8000 --simulate bump
```

Fault modes: `healthy | overheat | noise | power | bump`. `bump` injects a one-window sound blip with no thermal/power shift; the machine is fine, so the node should stay quiet.

## Run it (real hardware)

1. Copy `firmware/code.py` to the Playground's `CIRCUITPY` drive. It needs `adafruit_circuitplayground`; `adafruit_ina219` is needed only if you wire an INA219 power monitor.
2. Plug the Playground in by USB. `sensor_reader.py` auto-detects the Adafruit USB VID `0x239A`.
3. Run the same two commands without `--simulate`; add `--port COM5` to force a port.

## Hub wiring

The node POSTs the same event schema as every Dhwani device, with `modality: "thermal_acoustic_power"`.

- `_handle_hsp()` stores the latest score per machine and raises a standalone watch if this node fires while vibration is quiet.
- During vibration fusion, the stored HSP score is passed to `fusion_engine.fuse(thermal_acoustic_power_score=...)` as corroboration.

Fusion still keeps vibration in the lead: `0.70*vibration + 0.20*thermal_acoustic_power + 0.10*persistence`.
