"""Scripted 5-scene demo against a running api_server — zero hardware needed (fallback
ladder level 4, plan section 19). Start the server, open http://localhost:8000, then:

    python demo/replay_demo.py
"""
import argparse
import itertools
import json
import ssl
import time
import urllib.request
from datetime import datetime

_ids = itertools.count(1)


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def call(server, path, payload=None, method="POST"):
    req = urllib.request.Request(server + path, method=method,
                                 data=json.dumps(payload).encode() if payload else None,
                                 headers={"Content-Type": "application/json"})
    # ponytail: hub uses a self-signed cert (phone camera needs HTTPS); skip
    # verification — private hotspot, demo-only. Same fix as publish_event.py.
    ctx = ssl._create_unverified_context() if server.startswith("https") else None
    urllib.request.urlopen(req, timeout=5, context=ctx)


def sensor_event(score, status, reason):
    return {
        "event_id": f"evt_{next(_ids):04d}", "machine_id": "fan_01", "timestamp": now(),
        "source_device": "uno_q", "device_role": "edge_sensing_node",
        "modality": "vibration", "window_ms": 1000,
        "features": {"rms": round(0.03 + score * 0.5, 3), "peak_to_peak": round(0.1 + score * 2, 2),
                     "dominant_frequency_hz": 30.0 if score < 0.5 else 47.0,
                     "spectral_entropy": round(0.45 + score * 0.3, 2)},
        "baseline_reference": "baseline_fan_01",
        "anomaly_score": score, "status": status, "reason": reason,
    }


def vision_event(event_id, score, label, battery=78):
    return {
        "event_id": event_id, "machine_id": "fan_01", "timestamp": now(),
        "source_device": "snapdragon_phone", "device_role": "visual_confirmation_node",
        "modality": "vision", "placement": "phone", "vision_score": score, "label": label,
        "battery_percent": battery,
        "status": "confirmed" if score >= 0.6 else "not_confirmed",
        "reason": "ROI change detected near rotating assembly" if score >= 0.6
                  else "No visual change vs healthy reference",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://localhost:8000")
    ap.add_argument("--fresh", action="store_true", help="clear the event log first")
    args = ap.parse_args()
    s = args.server

    if args.fresh:
        call(s, "/api/events", method="DELETE")

    print("Scene 1 — healthy baseline")
    for _ in range(4):
        call(s, "/api/events", sensor_event(0.14, "ok", "within healthy baseline"))
        time.sleep(1.0)

    print("Scene 2 — real anomaly, escalates to a confirmed maintenance alert")
    for _ in range(3):
        ev = sensor_event(0.87, "anomaly_suspected", "RMS vibration 3.2x above healthy baseline")
        call(s, "/api/events", ev)
        time.sleep(1.2)
        call(s, "/api/events", vision_event(ev["event_id"], 0.91, "visible_obstruction"))
        time.sleep(0.8)

    print("Scene 3 — bench bump: suppressed (the money shot)")
    for _ in range(2):  # healthy gap resets anomaly persistence
        call(s, "/api/events", sensor_event(0.16, "ok", "within healthy baseline"))
        time.sleep(1.0)
    ev = sensor_event(0.90, "anomaly_suspected", "peak_to_peak 6.1 sigma from healthy baseline")
    call(s, "/api/events", ev)
    time.sleep(1.2)
    call(s, "/api/events", vision_event(ev["event_id"], 0.12, "no_visible_change"))
    time.sleep(1.0)

    print("Scene 4 — phone battery drops to 15%: vision task moves to the AI PC")
    call(s, "/api/heartbeat", {"device": "phone", "battery_percent": 15, "source": "demo_override"})
    time.sleep(1.0)
    for _ in range(3):  # PC now confirms these itself (webcam or labeled simulation)
        call(s, "/api/events",
             sensor_event(0.88, "anomaly_suspected", "RMS vibration 3.4x above healthy baseline"))
        time.sleep(1.2)

    print("Scene 4b — phone recharged: vision task moves back to the phone")
    call(s, "/api/heartbeat", {"device": "phone", "battery_percent": 85, "source": "demo_override"})

    print("Done — check the dashboard timeline. Scene 5 (cloud fleet trend) is the stretch goal.")


if __name__ == "__main__":
    main()
