# Dhwani heat/sound/power node — CircuitPython firmware for the Adafruit
# Circuit Playground Express / Bluefruit.
#
# Prints one CSV line per sample over USB serial:  temp_c,sound_rms,power_w
# The Linux/laptop side (sensor_reader.CircuitPlayground) parses these lines.
#
# temp_c    : onboard temperature sensor (thermistor), degrees C.
# sound_rms : onboard MEMS microphone, RMS of a short sound sample, normalised 0..~1.
# power_w   : external INA219 over STEMMA/Qwiic if present; else a labelled stand-in
#             derived from the light sensor so the demo runs with no extra hardware.
#
# Copy this file to the CIRCUITPY drive as code.py. It runs on boot.

import time
import math
import array

from adafruit_circuitplayground import cp

SAMPLE_HZ = 4          # matches --rate on the publisher (slow signals)
MIC_SAMPLES = 160      # samples per RMS estimate

# Optional INA219 power monitor on the STEMMA/Qwiic I2C line
_ina = None
try:
    import board
    import adafruit_ina219
    _ina = adafruit_ina219.INA219(board.I2C())
except Exception:
    _ina = None  # no INA219 — fall back to a labelled stand-in below


def read_sound_rms():
    buf = array.array("H", [0] * MIC_SAMPLES)
    cp.mic.record(buf, len(buf))
    mean = sum(buf) / len(buf)
    sq = sum((s - mean) ** 2 for s in buf) / len(buf)
    # 16-bit range -> normalise to roughly 0..1
    return math.sqrt(sq) / 32768.0


def read_power_w():
    if _ina is not None:
        # bus_voltage (V) * current (A); current_ma is milliamps
        return (_ina.bus_voltage + _ina.shunt_voltage) * (_ina.current / 1000.0)
    # STAND-IN (no INA219): map light level to a plausible 10-15 W band so the
    # pipeline has a third channel to reason over. Clearly not a real wattage.
    return 11.0 + (cp.light / 320.0)


period = 1.0 / SAMPLE_HZ
while True:
    t0 = time.monotonic()
    temp_c = cp.temperature
    sound_rms = read_sound_rms()
    power_w = read_power_w()
    print("%.3f,%.5f,%.3f" % (temp_c, sound_rms, power_w))
    dt = period - (time.monotonic() - t0)
    if dt > 0:
        time.sleep(dt)
