"""Circuit Playground main loop: sample -> per-channel features -> Isolation Forest +
rolling-baseline anomaly score -> HTTP POST to the AI PC hub. Runs identically on a
laptop with --simulate. Same event schema as the UNO Q node so the hub fuses both.

    python publish_event.py --simulate healthy --learn-baseline 30   # once, at demo start
    python publish_event.py --simulate overheat                       # then stream events
    python publish_event.py --simulate overheat --predict --horizon 24  # + future verdict

Fault modes for --simulate: healthy | overheat | noise | power | bump

--learn-baseline trains BOTH the live detector (Isolation Forest + rolling baseline)
and, if TensorFlow is available, the LSTM forecaster used by --predict.
"""
import argparse
import json
import time
import urllib.request
from collections import deque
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
                    help="capture N healthy windows, train detector + forecaster, save, exit")
    ap.add_argument("--predict", action="store_true",
                    help="also emit LSTM forecast verdicts (needs a trained forecaster)")
    ap.add_argument("--horizon", type=int, default=24,
                    help="forecast horizon in samples (with --predict)")
    ap.add_argument("--predict-every", type=int, default=5, metavar="N",
                    help="emit a forecast verdict every N windows (with --predict)")
    ap.add_argument("--port", help="serial port for the Playground (auto-detected if omitted)")
    args = ap.parse_args()

    sensor = make_sensor(args.simulate, args.port)
    n = max(2, int(args.rate * args.window))
    model_path = f"model_{args.machine}_hsp"       # detector bundle
    fc_path = f"forecaster_{args.machine}_hsp"     # LSTM forecaster bundle

    if args.learn_baseline:
        print(f"learning healthy profile from {args.learn_baseline} windows...")
        cols_list = [sensor.sample(n, args.rate) for _ in range(args.learn_baseline)]
        PlaygroundDetector.fit([extract(c) for c in cols_list]).save(model_path)
        print(f"saved {model_path}.iso.joblib (+ .json)")
        # train the forecaster too, if TensorFlow is present
        try:
            from forecaster import HSPForecaster
            print("training LSTM forecaster (healthy + synthetic degradation)...")
            HSPForecaster.fit(cols_list).save(fc_path)
            print(f"saved {fc_path}.keras (+ scaler, .fc.json)")
        except Exception as exc:
            print(f"forecaster not trained ({exc}); live detection still works, "
                  f"--predict will be unavailable")
        return

    detector = PlaygroundDetector.load(model_path)  # run --learn-baseline first if this fails

    forecaster = None
    recent = deque(maxlen=max(16, args.horizon))    # raw windows buffer for forecasting
    if args.predict:
        try:
            from forecaster import HSPForecaster
            forecaster = HSPForecaster.load(fc_path)
            print(f"forecaster loaded; emitting future verdicts every "
                  f"{args.predict_every} windows (horizon {args.horizon})")
        except Exception as exc:
            print(f"--predict requested but forecaster unavailable ({exc}); "
                  f"streaming live events only")

    seq = 0
    while True:
        t0 = time.time()
        cols = sensor.sample(n, args.rate)
        recent.append(cols)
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
            print(f"[{seq:04d}] POST failed: {exc} — event dropped, continuing")

        # periodic forecast verdict — 'will this be anomalous, and why?'
        if forecaster is not None and seq % args.predict_every == 0 \
                and len(recent) >= forecaster.model.input_shape[1] // n + 1:
            try:
                v = forecaster.predict_future_anomaly(list(recent), args.horizon, detector)
                pred_event = {
                    "event_id": f"pred_{args.machine}_hsp_{int(t0 * 1000)}",
                    "machine_id": args.machine,
                    "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "source_device": "circuit_playground",
                    "device_role": "edge_forecasting_node",
                    "modality": "thermal_acoustic_power_forecast",
                    "horizon_steps": v["horizon_steps"],
                    "will_be_anomalous": v["will_be_anomalous"],
                    "future_anomaly_score": v["future_anomaly_score"],
                    "first_anomalous_step": v["first_anomalous_step"],
                    "channel_flagged": v["channel"],
                    "forecast_summary": v["forecast_summary"],
                    "forecast_trend": v["forecast_trend"],
                    "status": "future_anomaly_predicted" if v["will_be_anomalous"] else "future_ok",
                    "reason": v["reason"],
                }
                post(args.server, "/api/events", pred_event)
                tag = "PREDICT ANOMALY" if v["will_be_anomalous"] else "future ok"
                print(f"        [forecast +{args.horizon}] {tag} "
                      f"(score={v['future_anomaly_score']}) {v['reason']}")
            except Exception as exc:
                print(f"        [forecast] skipped: {exc}")

        time.sleep(max(0.0, args.window - (time.time() - t0)))


if __name__ == "__main__":
    main()
