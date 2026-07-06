"""Accelerometer sampling on the UNO Q Linux side (I2C MPU6050), plus a pure-software
simulator so the whole pipeline runs on any laptop with no hardware (plan section 4.2)."""
import math
import random
import time


class MPU6050:
    ADDR = 0x68

    def __init__(self, bus_num=1):
        from smbus2 import SMBus
        self.bus = SMBus(bus_num)
        self.bus.write_byte_data(self.ADDR, 0x6B, 0)  # wake from sleep

    def _read_word(self, reg):
        hi = self.bus.read_byte_data(self.ADDR, reg)
        lo = self.bus.read_byte_data(self.ADDR, reg + 1)
        v = (hi << 8) | lo
        return v - 65536 if v > 32767 else v

    def read_g(self):
        return tuple(self._read_word(r) / 16384.0 for r in (0x3B, 0x3D, 0x3F))

    def sample(self, n, rate_hz):
        """n magnitude samples at rate_hz. ponytail: sleep-paced sampling tops out around
        1 kHz on the QRB2210 — plenty for a desk fan; kernel IIO is the upgrade path."""
        period = 1.0 / rate_hz
        out = []
        for _ in range(n):
            t0 = time.perf_counter()
            x, y, z = self.read_g()
            out.append(math.sqrt(x * x + y * y + z * z))
            time.sleep(max(0.0, period - (time.perf_counter() - t0)))
        return out


class SimulatedSensor:
    """Healthy fan: ~30 Hz fundamental + noise. 'fault' adds imbalance energy at 47 Hz.
    'bump' injects a short decaying transient every 10th window (bench-bump scene)."""

    def __init__(self, mode="healthy"):
        self.mode = mode
        self.t = 0.0
        self.calls = 0

    def sample(self, n, rate_hz):
        self.calls += 1
        dt = 1.0 / rate_hz
        out = []
        for i in range(n):
            self.t += dt
            v = 1.0 + 0.05 * math.sin(2 * math.pi * 30 * self.t) + random.gauss(0, 0.01)
            if self.mode == "fault":
                v += 0.25 * math.sin(2 * math.pi * 47 * self.t) + random.gauss(0, 0.05)
            elif self.mode == "bump" and self.calls % 10 == 0 and i < n // 8:
                v += 0.8 * math.exp(-30 * i * dt)
            out.append(v)
        return out


def make_sensor(simulate=None, bus=1):
    if simulate:
        return SimulatedSensor(simulate)
    try:
        return MPU6050(bus)
    except Exception as exc:
        print(f"MPU6050 unavailable ({exc}); falling back to simulator")
        return SimulatedSensor("healthy")
