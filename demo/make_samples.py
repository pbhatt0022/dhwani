"""Generate healthy/fault/bump vibration CSVs from the simulator (plan section 15, July 4-5).
Run from the repo root: python demo/make_samples.py"""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "device_unoq"))
from sensor_reader import SimulatedSensor  # noqa: E402

RATE, SECONDS = 500, 10
OUT = Path(__file__).resolve().parent

for mode in ("healthy", "fault", "bump"):
    sensor = SimulatedSensor(mode)
    path = OUT / f"{mode}_sample.csv"
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t_s", "accel_g"])
        for second in range(SECONDS):
            for i, v in enumerate(sensor.sample(RATE, RATE)):
                w.writerow([round(second + i / RATE, 4), round(v, 5)])
    print(f"wrote {path}")
