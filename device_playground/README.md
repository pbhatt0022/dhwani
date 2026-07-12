# device_playground — THE SKIN (heat / sound / power node)

A second edge node for Dhwani, built on the **Adafruit Circuit Playground**. Where
the UNO Q is the *ear* (fast vibration, spectral features, z-score baseline), the
Playground is the *skin*: three slow channels — **temperature, sound envelope, and
power draw** — scored with **Isolation Forest + a per-channel rolling-mean baseline**.

The point: a bearing can **overheat** or pull **abnormal power** *before* it rattles,
and a dry bearing gets **louder** before vibration spikes. These signals catch
failures vibration alone misses, and they corroborate real vibration anomalies so
the hub can tell a genuine fault from a bench bump.

## Files

| File | Role | Mirrors |
| --- | --- | --- |
| `sensor_reader.py` | Circuit Playground serial driver + software simulator | `device_unoq/sensor_reader.py` |
| `feature_extractor.py` | per-channel rolling mean / std / slope / range | `device_unoq/feature_extractor.py` |
| `anomaly_detector.py` | **Isolation Forest** (unsupervised, healthy-only) + **rolling-mean self-baseline** | `device_unoq/anomaly_detector.py` |
| `publish_event.py` | sample → features → score → POST to the hub (`--predict` adds forecasts) | `device_unoq/publish_event.py` |
| `forecaster.py` | **multivariate LSTM** forecast → re-screen against healthy band → future verdict | the fleet dual-LSTM + closing-loop |
| `firmware/code.py` | CircuitPython: streams `temp_c,sound_rms,power_w` over USB serial | `device_unoq/app/sketch/sketch.ino` |

## Detector design (why these choices)

Two detectors combined, following the AC-fleet predictive-maintenance approach:

1. **Isolation Forest** — the primary scorer, and **unsupervised** by design. It
   learns only what healthy looks like from the baseline-capture windows and flags
   anything that sits apart, *regardless of failure shape*. No labels, no synthetic
   fault class, no assumption about how the machine will fail — which is the whole
   point of anomaly detection, and exactly why the fleet system used Isolation Forest
   (0.94 F1 across 538 units with no failure labels). Its raw path-length score is
   calibrated against the healthy distribution and squashed to `P(anomaly)`.

   *Why not a supervised classifier here:* a Random Forest would need a fault class,
   and with no real bench fault data we'd have to synthesise one by hand-shifting
   channels — which only teaches the model the failure shapes we guessed. Isolation
   Forest makes no such assumption, so it catches faults nobody anticipated.
2. **Rolling-mean baseline** — each channel judged against **its own** recent median
   and IQR over the last `ROLLING_WINDOW` windows. The bar is self-set per machine,
   not a global threshold — the direct descendant of *"a day only flags if it beats
   the device's own historical median"* from the fleet work. It also names **which**
   channel moved, which the Isolation Forest score alone can't.

Final `anomaly_score = max(iso_score, baseline_score)` — either detector firing raises
suspicion, and the baseline supplies the human-readable reason. Seeded at 42 end to
end, like the fleet models.

## Predictive layer — "will it be anomalous, and why?"

Live detection answers *is this machine faulty now*. The predictive layer answers
*is it heading for a fault* — the closing-the-loop move from the AC-fleet system: an
LSTM forecasts the signals forward, then the forecast is re-screened for anomaly, so
the output is a future **verdict**, not just a future value.

- **One multivariate LSTM** (`forecaster.py`): all three channels in, all three out,
  because on a real asset they move together (a hot bearing draws more power and gets
  louder). Lookback of 12 steps → autoregressive rollout to any `--horizon`.
- **Trained on healthy + synthetic degradation.** A model shown only healthy data
  clips any rising input back to normal (it never saw a ramp), so it can't forecast a
  developing fault. We inject synthetic drift trajectories at fit time so it learns
  both regimes — steady, and trending-toward-trouble — and can extrapolate an early
  rise. The synthetic degradation is the bench stand-in for the real cross-fleet
  degradation the AC-fleet LSTM learned from; it's disclosed, not hidden.
- **Re-screened against the healthy band, on level not noise.** An LSTM predicts the
  conditional mean, so its output is smoother than real sensor noise — screening on
  std/range would false-flag every forecast. So the forecast is judged on whether a
  channel's *level* leaves the healthy band (median ± k·IQR, learned from real healthy
  capture), which is exactly what a maintenance call turns on. The verdict names the
  channel and the step it first crosses.

The forecast emits `modality: "thermal_acoustic_power_forecast"`. The hub treats it
as an **early-warning advisory** — it appears on the dashboard with lead time and the
offending channel, but it does **not** raise an alert or drive fusion. A prediction
should warn; the live detectors still make the actual call if the fault materialises.

```bash
# --learn-baseline trains the forecaster too (needs tensorflow-cpu installed)
python publish_event.py --simulate healthy --learn-baseline 30

# stream live events AND periodic future verdicts
python publish_event.py --server http://localhost:8000 --simulate overheat \
    --predict --horizon 24 --predict-every 5
```

Note: forecast quality depends on baseline capture length and the horizon; the
synthetic-degradation shapes are tuned to the simulator, so on real hardware the
`k` band-multiplier in `predict_future_anomaly` may want adjusting after a real
healthy capture. Live detection needs no such tuning.

## Run it (simulator, no hardware)

```bash
cd device_playground
pip install --only-binary :all: -r requirements.txt

# 1) learn the healthy profile once (trains RF + primes the baseline), then exit
python publish_event.py --simulate healthy --learn-baseline 25

# 2) stream events — try each fault mode against a running hub
python publish_event.py --server http://localhost:8000 --simulate overheat
python publish_event.py --server http://localhost:8000 --simulate noise
python publish_event.py --server http://localhost:8000 --simulate power
python publish_event.py --server http://localhost:8000 --simulate bump      # false-alarm blip
```

Fault modes: `healthy | overheat | noise | power | bump`. `bump` injects a one-window
sound blip with **no** thermal/power shift — the machine is fine, the node stays quiet.

## Run it (real hardware)

1. Copy `firmware/code.py` to the Playground's `CIRCUITPY` drive (needs the
   `adafruit_circuitplayground` library on the board; `adafruit_ina219` too if you
   wire an INA219 power monitor on the STEMMA/Qwiic line — otherwise power falls back
   to a clearly-labelled stand-in from the light sensor).
2. Plug the Playground in by USB. `sensor_reader.py` auto-detects the port (Adafruit
   USB VID `0x239A`).
3. Same two commands as above without `--simulate` (add `--port COM5` to force a port).

## How it plugs into the hub

The node POSTs the **same event schema** as every other Dhwani device, with
`modality: "thermal_acoustic_power"`. In `pc_orchestrator/api_server.py`:

- `_handle_hsp()` stores the latest score per machine and, if this node fires while
  vibration is quiet, raises a **standalone watch** (an early thermal/electrical
  signal shouldn't be swallowed).
- When a vibration anomaly is being fused, the stored heat/sound/power score is
  passed into `fusion_engine.fuse(thermal_acoustic_power_score=...)` as
  **corroboration** — a temp/power shift alongside vibration lifts a borderline case
  over the alert line.

The fusion weights keep vibration in the lead (`0.70·vibration + 0.10·persistence`),
with audio + heat/sound/power adding up to `0.20` of corroboration on top — so all
existing fusion behaviour is unchanged and the new modality only ever helps.
