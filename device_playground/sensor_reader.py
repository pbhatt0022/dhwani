"""Adafruit Circuit Playground Express/Bluefruit sampling — the SECOND edge node.

Where the UNO Q is THE EAR (vibration), the Playground is THE SKIN: it reads three
slow channels — thermal (onboard TMP36 / thermistor), sound (onboard MEMS mic
envelope), and power (external INA219 on the Qwiic/STEMMA line, or the USB rail).

Mirrors device_unoq/sensor_reader.py: a real hardware class plus a pure-software
SimulatedSensor so the whole pipeline runs on any laptop with no hardware. Each
sample() call returns ONE reading per channel (these are slow signals — 4 Hz is
plenty), so a "window" here is N seconds of per-channel readings rather than an
audio waveform. That keeps the feature stage (rolling mean/std) identical to the
30-day rolling-baseline idea from the AC-fleet work, just at bench timescale.
"""
import math
import random
import time

CHANNELS = ("temp_c", "sound_rms", "power_w")


class CircuitPlayground:
    """Reads the Playground over USB serial. The board runs a tiny CircuitPython
    loop (see firmware/code.py) that prints one CSV line 'temp_c,sound_rms,power_w'
    per sample; this class just parses it. Serial keeps us off I2C-address clashes
    with the UNO Q and works the same on Windows/Linux/macOS."""

    def __init__(self, port=None, baud=115200):
        import serial  # pyserial; only needed for live hardware
        from serial.tools import list_ports
        if port is None:
            for p in list_ports.comports():
                # Circuit Playground shows up as Adafruit / USB VID 0x239A
                if (p.vid == 0x239A) or ("Playground" in (p.description or "")):
                    port = p.device
                    break
        if port is None:
            raise RuntimeError("no Circuit Playground found on any serial port")
        self.ser = serial.Serial(port, baud, timeout=1.0)
        self.ser.reset_input_buffer()

    def _read_line(self):
        raw = self.ser.readline().decode("utf-8", "ignore").strip()
        parts = raw.split(",")
        if len(parts) != 3:
            raise ValueError(f"bad serial line: {raw!r}")
        return tuple(float(x) for x in parts)

    def sample(self, n, rate_hz):
        """Return n readings per channel as a dict of lists, paced at rate_hz."""
        period = 1.0 / rate_hz
        cols = {c: [] for c in CHANNELS}
        for _ in range(n):
            t0 = time.perf_counter()
            temp_c, sound_rms, power_w = self._read_line()
            cols["temp_c"].append(temp_c)
            cols["sound_rms"].append(sound_rms)
            cols["power_w"].append(power_w)
            time.sleep(max(0.0, period - (time.perf_counter() - t0)))
        return cols


class SimulatedSensor:
    """Healthy machine: steady ~34 C case temp, low fan hum, ~11 W draw, all with
    small noise. Fault modes model the three things that actually go wrong on a
    small rotating asset and that heat/sound/power can catch that vibration alone
    can miss:

      'overheat' — bearing friction: temp ramps up and power creeps with it.
      'noise'    — dry bearing / rubbing: sound RMS climbs, slight power rise.
      'power'    — electrical fault / stalling load: power spikes and gets erratic.
      'bump'     — bench knock: a one-window sound blip with NO thermal/power shift
                   (the false-alarm scene — sound spikes but the machine is fine).
    """

    def __init__(self, mode="healthy"):
        self.mode = mode
        self.t = 0.0
        self.calls = 0

    def sample(self, n, rate_hz):
        self.calls += 1
        dt = 1.0 / rate_hz
        cols = {c: [] for c in CHANNELS}
        # progress ramps 0->1 across the run so faults worsen over time, like a
        # real degradation rather than a step change
        ramp = min(1.0, self.calls / 25.0)
        for i in range(n):
            self.t += dt
            temp = 34.0 + 0.3 * math.sin(2 * math.pi * 0.02 * self.t) + random.gauss(0, 0.05)
            sound = 0.12 + 0.01 * math.sin(2 * math.pi * 0.5 * self.t) + abs(random.gauss(0, 0.01))
            power = 11.0 + 0.2 * math.sin(2 * math.pi * 0.05 * self.t) + random.gauss(0, 0.08)

            if self.mode == "overheat":
                temp += 9.0 * ramp + random.gauss(0, 0.2)
                power += 1.5 * ramp
            elif self.mode == "noise":
                sound += 0.32 * ramp + abs(random.gauss(0, 0.03))
                power += 0.5 * ramp
            elif self.mode == "power":
                power += 4.0 * ramp + random.gauss(0, 0.6 * ramp)
            elif self.mode == "bump" and self.calls % 10 == 0 and i < n // 4:
                sound += 0.5 * math.exp(-4 * i * dt)  # transient blip, no temp/power change

            cols["temp_c"].append(temp)
            cols["sound_rms"].append(sound)
            cols["power_w"].append(power)
        return cols


def make_sensor(simulate=None, port=None):
    if simulate:
        return SimulatedSensor(simulate)
    try:
        return CircuitPlayground(port)
    except Exception as exc:
        print(f"Circuit Playground unavailable ({exc}); falling back to simulator")
        return SimulatedSensor("healthy")
