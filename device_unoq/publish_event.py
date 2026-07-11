"""UNO Q main loop: sample -> features -> anomaly score -> HTTP POST to the AI PC hub.
Runs identically on a laptop with --simulate. Run from this directory:

    python publish_event.py --simulate healthy --learn-baseline 20   # once, at demo start
    python publish_event.py --simulate fault    # continuous anomaly -> confirmed ALERT (scene 2)
    python publish_event.py --simulate bump     # transient spike every ~10th window -> SUPPRESSED
                                                 # (scene 3 - a sustained 'fault' will NOT stay
                                                 # suppressed past 3s; use 'bump' for that scene)
"""
import argparse
import json
import ssl
import time
import urllib.request
from datetime import datetime

from anomaly_detector import Baseline
from feature_extractor import extract
from sensor_reader import make_sensor

ANOMALY_THRESHOLD = 0.70


def post(server, path, payload):
    req = urllib.request.Request(server + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    # ponytail: hub uses a self-signed cert (phone camera needs HTTPS); skip
    # verification — private hotspot, demo-only. Pin the cert if this outlives the demo.
    ctx = ssl._create_unverified_context() if server.startswith("https") else None
    urllib.request.urlopen(req, timeout=5, context=ctx)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--server", default="http://localhost:8000", help="AI PC hub URL")
    ap.add_argument("--machine", default="fan_01")
    ap.add_argument("--simulate", choices=["healthy", "fault", "bump"],
                    help="use the software simulator instead of the MPU6050")
    ap.add_argument("--rate", type=int, default=500, help="sample rate Hz")
    ap.add_argument("--window", type=float, default=1.0, help="window seconds")
    ap.add_argument("--learn-baseline", type=int, metavar="N",
                    help="capture N healthy windows, save the baseline, exit")
    args = ap.parse_args()

    sensor = make_sensor(args.simulate)
    n = int(args.rate * args.window)
    baseline_path = f"baseline_{args.machine}.json"

    if args.learn_baseline:
        print(f"learning baseline from {args.learn_baseline} windows...")
        windows = [extract(sensor.sample(n, args.rate), args.rate)
                   for _ in range(args.learn_baseline)]
        Baseline.fit(windows).save(baseline_path)
        print(f"saved {baseline_path}")
        return

    baseline = Baseline.load(baseline_path)  # run --learn-baseline first if this fails
    seq = 0
    while True:
        t0 = time.time()
        features = extract(sensor.sample(n, args.rate), args.rate)
        score, reason, _ = baseline.score(features)
        seq += 1
        event = {
            "event_id": f"evt_{args.machine}_{int(t0 * 1000)}",
            "machine_id": args.machine,
            "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
            "source_device": "uno_q",
            "device_role": "edge_sensing_node",
            "modality": "vibration",
            "window_ms": int(args.window * 1000),
            "features": features,
            "baseline_reference": baseline_path.removesuffix(".json"),
            "anomaly_score": score,
            "status": "anomaly_suspected" if score >= ANOMALY_THRESHOLD else "ok",
            "reason": reason if score >= ANOMALY_THRESHOLD else "within healthy baseline",
        }
        try:
            post(args.server, "/api/events", event)
            print(f"[{seq:04d}] score={score:.3f} {event['status']} ({reason})")
        except Exception as exc:
            print(f"[{seq:04d}] POST failed: {exc} — event dropped, continuing")
        time.sleep(max(0.0, args.window - (time.time() - t0)))


if __name__ == "__main__":
    main()
