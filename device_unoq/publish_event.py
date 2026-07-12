"""UNO Q main loop: sample -> features -> anomaly score -> HTTP POST to the AI PC hub.
Runs identically on a laptop with --simulate. Run from this directory:

    python publish_event.py --simulate healthy --learn-baseline 20   # once, at demo start
    python publish_event.py --simulate fault                          # then stream events
"""
import argparse
import json
import time
import urllib.request
from datetime import datetime

from anomaly_detector import Baseline, IsoDetector
from feature_extractor import extract
from sensor_reader import make_sensor

ANOMALY_THRESHOLD = 0.70


def _sklearn_available():
    try:
        import sklearn  # noqa: F401
        return True
    except ImportError:
        return False


def post(server, path, payload):
    req = urllib.request.Request(server + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=5)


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
    iso_path = f"model_{args.machine}_vib"  # Isolation Forest bundle (own model,
    #                                          separate from the playground's hsp one)

    if args.learn_baseline:
        print(f"learning baseline from {args.learn_baseline} windows...")
        windows = [extract(sensor.sample(n, args.rate), args.rate)
                   for _ in range(args.learn_baseline)]
        Baseline.fit(windows).save(baseline_path)
        print(f"saved {baseline_path}")
        if _sklearn_available():
            IsoDetector.fit(windows).save(iso_path)
            print(f"saved {iso_path}.iso.joblib (+ .json) — Isolation Forest active")
        else:
            print("scikit-learn not installed — z-score baseline only "
                  "(pip install scikit-learn to add the Isolation Forest)")
        return

    # prefer the Isolation Forest bundle when trained; degrade to z-score alone
    try:
        detector = IsoDetector.load(iso_path)
        model_ref = iso_path
        print(f"detector: isolation forest + z-score ({iso_path})")
    except Exception:
        detector = Baseline.load(baseline_path)  # run --learn-baseline first if this fails
        model_ref = baseline_path.removesuffix(".json")
        print("detector: z-score baseline only")
    seq = 0
    while True:
        t0 = time.time()
        features = extract(sensor.sample(n, args.rate), args.rate)
        score, reason, detail = detector.score(features)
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
            "baseline_reference": model_ref,
            "detector_detail": detail,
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
