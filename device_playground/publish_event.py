"""Circuit Playground main loop: sample -> per-channel features -> Isolation Forest +
rolling-baseline anomaly score -> HTTP POST to the AI PC hub. Runs identically on a
laptop with --simulate. Same event schema as the UNO Q node so the hub fuses both.

    python publish_event.py --simulate healthy --learn-baseline 30   # once, at demo start
    python publish_event.py --simulate overheat                       # then stream events

Fault modes for --simulate: healthy | overheat | noise | power | bump
"""
import argparse
import json
import time
import urllib.request
from datetime import datetime

from anomaly_detector import PlaygroundDetector
from feature_extractor import extract
from sensor_reader import make_sensor

ANOMALY_THRESHOLD = 0.70


def post(server, path, payload):
    req = urllib.request.Request(server + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=5)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--server", default="http://localhost:8000", help="AI PC hub URL")
    ap.add_argument("--machine", default="fan_01")
    ap.add_argument("--simulate", choices=["healthy", "overheat", "noise", "power", "bump"],
                    help="use the software simulator instead of the Playground")
    ap.add_argument("--rate", type=int, default=4, help="samples per second per channel")
    ap.add_argument("--window", type=float, default=1.0, help="window seconds")
    ap.add_argument("--learn-baseline", type=int, metavar="N",
                    help="capture N healthy windows, train detector, save, exit")
    ap.add_argument("--port", help="serial port for the Playground (auto-detected if omitted)")
    args = ap.parse_args()

    sensor = make_sensor(args.simulate, args.port)
    n = max(2, int(args.rate * args.window))
    model_path = f"model_{args.machine}_hsp"

    if args.learn_baseline:
        print(f"learning healthy profile from {args.learn_baseline} windows...")
        cols_list = [sensor.sample(n, args.rate) for _ in range(args.learn_baseline)]
        PlaygroundDetector.fit([extract(c) for c in cols_list]).save(model_path)
        print(f"saved {model_path}.iso.joblib (+ .json)")
        return

    detector = PlaygroundDetector.load(model_path)  # run --learn-baseline first if this fails
    seq = 0
    while True:
        t0 = time.time()
        cols = sensor.sample(n, args.rate)
        features = extract(cols)
        score, reason, detail = detector.score(features)
        seq += 1
        event = {
            "event_id": f"evt_{args.machine}_hsp_{int(t0 * 1000)}",
            "machine_id": args.machine,
            "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
            "source_device": "circuit_playground",
            "device_role": "edge_sensing_node",
            "modality": "thermal_acoustic_power",
            "window_ms": int(args.window * 1000),
            "features": features,
            "channel_flagged": detail["channel"],
            "detector_detail": detail,
            "model_reference": model_path,
            "anomaly_score": score,
            "status": "anomaly_suspected" if score >= ANOMALY_THRESHOLD else "ok",
            "reason": reason if score >= ANOMALY_THRESHOLD else "within healthy profile",
        }
        try:
            post(args.server, "/api/events", event)
            print(f"[{seq:04d}] score={score:.3f} {event['status']} "
                  f"(iso={detail['iso_prob']:.2f} base={detail['baseline_score']:.2f}) {reason}")
        except Exception as exc:
            print(f"[{seq:04d}] POST failed: {exc} - event dropped, continuing")

        time.sleep(max(0.0, args.window - (time.time() - t0)))


if __name__ == "__main__":
    main()
