"""Dhwani environment node reader — Circuit Playground Classic over serial.

Reads ENV,<temp_c>,<sound_rms>,<sound_p2p> lines from the board (USB serial),
learns an ambient baseline, and either just displays them (--watch) or POSTs
acoustic/thermal events to the hub in the standard Dhwani event schema.

Test (board on USB, nothing else needed):
    python device_playground/stream_events.py --watch

Stream to the hub (baseline learned from the first 20 windows — keep it quiet
and at ambient temperature for those ~10 s):
    python device_playground/stream_events.py --server https://192.168.137.1:8000

Needs pyserial:  pip install pyserial
"""
import argparse
import json
import ssl
import statistics
import sys
import time
import urllib.request
from datetime import datetime

BAUD = 115200
BASELINE_WINDOWS = 20
SOUND_SIGMA = 4.0        # sound_rms this many sigma above ambient -> acoustic anomaly
TEMP_DELTA_C = 5.0       # temperature this far above ambient mean -> thermal anomaly


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def post(server, payload):
    req = urllib.request.Request(server + "/api/events", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    # Same self-signed-TLS decision as every other device poster (known_issues.md #6).
    ctx = ssl._create_unverified_context() if server.startswith("https") else None
    urllib.request.urlopen(req, timeout=5, context=ctx)


def find_port(explicit):
    if explicit:
        return explicit
    from serial.tools import list_ports
    for p in list_ports.comports():
        blob = f"{p.description} {p.manufacturer or ''}".lower()
        if "circuit playground" in blob or "adafruit" in blob or "32u4" in blob:
            return p.device
    ports = [p.device for p in list_ports.comports()]
    sys.exit(f"Circuit Playground not found. Ports seen: {ports or 'none'} "
             f"(pass --port COMx explicitly)")


def event(machine, kind, features, status, reason):
    return {
        "event_id": f"evt_env_{int(time.time() * 1000)}",
        "machine_id": machine,
        "timestamp": now_iso(),
        "source_device": "circuit_playground",
        "device_role": "environment_sensing_node",
        "modality": kind,                      # "acoustic" | "thermal"
        "window_ms": 500,
        "features": features,
        "baseline_reference": "ambient_learned_at_start",
        "status": status,
        "reason": reason,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", help="serial port (auto-detects the Playground if omitted)")
    ap.add_argument("--server", default=None, help="hub URL; omit for local display only")
    ap.add_argument("--machine", default="fan_01")
    ap.add_argument("--watch", action="store_true", help="print lines, never POST")
    args = ap.parse_args()

    try:
        import serial
    except ImportError:
        sys.exit("pyserial missing: pip install pyserial")

    port = find_port(args.port)
    ser = serial.Serial(port, BAUD, timeout=3)
    print(f"reading {port} @ {BAUD} — Ctrl+C to stop")

    sounds, temps = [], []
    n = 0
    while True:
        line = ser.readline().decode(errors="ignore").strip()
        if not line.startswith("ENV,"):
            continue
        try:
            _, t_c, s_rms, s_p2p = line.split(",")
            t_c, s_rms, s_p2p = float(t_c), float(s_rms), int(s_p2p)
        except ValueError:
            continue
        n += 1

        if len(sounds) < BASELINE_WINDOWS:
            sounds.append(s_rms)
            temps.append(t_c)
            print(f"[{n:04d}] baseline {len(sounds)}/{BASELINE_WINDOWS}  "
                  f"temp={t_c:.2f}C sound_rms={s_rms:.1f}")
            if len(sounds) == BASELINE_WINDOWS:
                print(f"ambient learned: sound_rms {statistics.mean(sounds):.1f}"
                      f"±{statistics.pstdev(sounds):.1f}, temp {statistics.mean(temps):.2f}C")
            continue

        s_mean, s_std = statistics.mean(sounds), max(statistics.pstdev(sounds), 0.5)
        t_mean = statistics.mean(temps)
        s_sigma = (s_rms - s_mean) / s_std
        t_delta = t_c - t_mean

        loud = s_sigma >= SOUND_SIGMA
        hot = t_delta >= TEMP_DELTA_C
        print(f"[{n:04d}] temp={t_c:.2f}C (Δ{t_delta:+.2f})  sound_rms={s_rms:.1f} "
              f"({s_sigma:+.1f}σ)  p2p={s_p2p}"
              + ("  << LOUD" if loud else "") + ("  << HOT" if hot else ""))

        if args.watch or not args.server:
            continue
        try:
            post(args.server, event(
                args.machine, "acoustic",
                {"sound_rms": s_rms, "sound_peak_to_peak": s_p2p,
                 "ambient_rms": round(s_mean, 1)},
                "anomaly_suspected" if loud else "ok",
                f"sound_rms {s_sigma:.1f} sigma above ambient" if loud
                else "within ambient sound baseline"))
            post(args.server, event(
                args.machine, "thermal",
                {"temperature_c": t_c, "ambient_c": round(t_mean, 2),
                 "delta_c": round(t_delta, 2)},
                "anomaly_suspected" if hot else "ok",
                f"temperature {t_delta:.1f} C above ambient" if hot
                else "within ambient temperature baseline"))
        except Exception as exc:
            print(f"       POST failed: {exc} — events dropped, continuing")


if __name__ == "__main__":
    main()
