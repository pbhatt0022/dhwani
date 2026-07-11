# device_playground — THE SKIN — sound + heat environment node

Adafruit **Circuit Playground Classic** streaming its onboard MEMS microphone
(sound level) and NTC thermistor (temperature) into the Dhwani hub as
`acoustic` and `thermal` events. The hub logs and broadcasts them without
touching the proven vibration/vision fusion path.

```
Circuit Playground Classic
  ├── USB serial  ──> AI PC ──> stream_events.py ──> POST /api/events   (primary)
  └── TX/RX pads ──> UNO Q D0/D1                                        (stretch —
        UNO Q-side UART mapping unverified; same risk class as the A4/A5
        I2C trap, see docs/known_issues.md #1)
```

## Flash the firmware (once)

1. Arduino IDE (arduino.cc) — the Classic is **not** an App Lab board.
2. Tools → Board → **Arduino AVR Boards → Adafruit Circuit Playground**.
3. Library Manager → install **"Adafruit Circuit Playground"**.
4. Open [sketch/playground_env.ino](sketch/playground_env.ino), select the
   board's COM port, Upload.
5. Serial Monitor @ 115200 should show `ENV,<temp_c>,<sound_rms>,<sound_p2p>`
   twice a second, and NeoPixel 0 blinks green as a heartbeat.

## Test the sensors

```bash
pip install pyserial
python device_playground/stream_events.py --watch
```

First ~10 s learn the ambient baseline (keep quiet, ambient temp), then:
- **Sound test:** clap or snap next to the board → `sound_rms` spikes, `<< LOUD`
- **Heat test:** press a fingertip on the thermistor (marked with a
  thermometer icon, near the pads) → temperature climbs, `<< HOT` at +5 °C

## Stream into Dhwani

```bash
python device_playground/stream_events.py --server https://192.168.137.1:8000
```

Posts two events per window (modality `acoustic` and `thermal`) in the standard
schema. Thresholds: sound ≥ 4σ above ambient, temp ≥ +5 °C over ambient — tune
`SOUND_SIGMA` / `TEMP_DELTA_C` in [stream_events.py](stream_events.py).

Baseline re-learns on every script start (first 20 windows), same philosophy as
the vibration node: cheap, explainable, re-learnable at the bench.
