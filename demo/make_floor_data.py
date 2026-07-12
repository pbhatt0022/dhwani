"""Generate per-fan vibration CSVs for the plant-floor view (dashboard/floor_data/).

Each of the 8 floor fans gets its own sample file with a distinct random seed, so
every machine shows an individual signature instead of three shared files. Profiles
mirror the demo storyline: fan_03 and fan_07 carry the 47 Hz imbalance fault,
fan_05 has the bench-bump transient, the rest are healthy. healthy.csv is kept as
the shared baseline reference the floor page fits its z-scores against.

Run from the repo root: python demo/make_floor_data.py
"""
import csv
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "device_unoq"))
from sensor_reader import SimulatedSensor  # noqa: E402

RATE, SECONDS = 500, 10
OUT = Path(__file__).resolve().parent.parent / "dashboard" / "floor_data"

FAN_PROFILES = {
    "fan_01": ("healthy", 11),
    "fan_02": ("healthy", 22),
    "fan_03": ("fault", 33),
    "fan_04": ("healthy", 44),
    "fan_05": ("bump", 55),
    "fan_06": ("healthy", 67),  # 66 produced a spurious near-threshold window
    "fan_07": ("fault", 77),
    "fan_08": ("healthy", 88),
}


def write_csv(path, sensor):
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t_s", "accel_g"])
        for second in range(SECONDS):
            for i, v in enumerate(sensor.sample(RATE, RATE)):
                w.writerow([round(second + i / RATE, 4), round(v, 5)])
    print(f"wrote {path}")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for fan, (mode, seed) in FAN_PROFILES.items():
        random.seed(seed)
        write_csv(OUT / f"{fan}.csv", SimulatedSensor(mode))
    # baseline reference the floor page fits against
    random.seed(0)
    write_csv(OUT / "healthy.csv", SimulatedSensor("healthy"))
