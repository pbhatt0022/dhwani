"""Dhwani UNO Q app — Linux (Python) side, run via Arduino App Lab.

The STM32 sketch (../sketch) samples the MPU6050 into a ring buffer; this script
pulls a 1 s window each second over the Bridge RPC, computes features and the
anomaly score (reusing the shared device_unoq modules), and POSTs events to the
AI PC hub over the hotspot.

First run learns the healthy baseline automatically (fan must be running
normally for ~25 s), then streaming starts.

Set the hub URL via env if it is not the default Windows hotspot IP:
    DHWANI_SERVER=http://192.168.137.1:8000
"""
import json
import os
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))  # device_unoq/
from arduino.app_utils import App, Bridge  # available inside App Lab on the UNO Q

from anomaly_detector import Baseline
from feature_extractor import extract

SERVER = os.environ.get("DHWANI_SERVER", "http://192.168.137.1:8000")
MACHINE = os.environ.get("DHWANI_MACHINE", "fan_01")
RATE_HZ = 250            # keep in sync with SAMPLE_INTERVAL_US in the sketch
BASELINE_WINDOWS = 20
ANOMALY_THRESHOLD = 0.70
BASELINE_PATH = Path(__file__).resolve().parent.parent.parent / f"baseline_{MACHINE}.json"

baseline = None
seq = 0


def fetch_window():
    csv = Bridge.call("read_window")
    return [float(v) for v in csv.split(",")]


def post(path, payload):
    req = urllib.request.Request(SERVER + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=5)


def ensure_baseline():
    global baseline
    if BASELINE_PATH.exists():
        baseline = Baseline.load(BASELINE_PATH)
        print(f"baseline loaded from {BASELINE_PATH}")
        return
    print(f"no baseline found — learning from {BASELINE_WINDOWS} healthy windows "
          f"(keep the fan running normally)...")
    windows = []
    for i in range(BASELINE_WINDOWS):
        windows.append(extract(fetch_window(), RATE_HZ))
        print(f"  baseline window {i + 1}/{BASELINE_WINDOWS}")
        time.sleep(1.0)
    baseline = Baseline.fit(windows)
    baseline.save(BASELINE_PATH)
    print(f"baseline saved to {BASELINE_PATH}")


def loop():
    global seq
    if baseline is None:
        status = Bridge.call("sensor_status")
        if status != "ok":
            print(f"sensor problem: {status} — check wiring (VCC->3.3V GND SDA->A4 SCL->A5)")
            time.sleep(2.0)
            return
        ensure_baseline()
    t0 = time.time()
    features = extract(fetch_window(), RATE_HZ)
    score, reason, _ = baseline.score(features)
    seq += 1
    event = {
        "event_id": f"evt_{MACHINE}_{int(t0 * 1000)}",
        "machine_id": MACHINE,
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_device": "uno_q",
        "device_role": "edge_sensing_node",
        "modality": "vibration",
        "window_ms": 1000,
        "features": features,
        "baseline_reference": BASELINE_PATH.stem,
        "anomaly_score": score,
        "status": "anomaly_suspected" if score >= ANOMALY_THRESHOLD else "ok",
        "reason": reason if score >= ANOMALY_THRESHOLD else "within healthy baseline",
    }
    try:
        post("/api/events", event)
        print(f"[{seq:04d}] score={score:.3f} {event['status']} ({reason})")
    except Exception as exc:
        print(f"[{seq:04d}] POST failed: {exc} — event dropped, continuing")
    time.sleep(max(0.0, 1.0 - (time.time() - t0)))


App.run(user_loop=loop)
