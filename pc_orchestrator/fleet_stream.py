"""Live simulated CSV streaming for the factory-floor view.

Replays the workflow fleet (dashboard/fleet_data/) packet-by-packet as if the
fans were reporting live. Every tick carries, per machine:

  * the raw 4-channel reading (power_w, accel_rms_g, temp_c, sound_dba)
  * the per-packet anomaly score (0..1; 0.5 sits exactly at the detector's
    k=4 robust-z flag threshold)
  * per-factor attribution — each channel's share of the packet's total
    robust deviation, so the UI can say WHICH factor is driving the score
  * the detector's persistence-filtered flag + cross-channel spike flag
  * a rolling machine status (ok/watch/alert) derived the same way the fan
    verdict is: trailing 2-day per-channel flag rates vs the healthy-max
    cutoffs, OR >1 spike event in the trailing window.

Everything is precomputed from the final_detector cache at load time, so the
stream loop itself is trivial. The replay starts a few days before fault
onset so viewers watch healthy fans stay quiet while the faulty ones develop.
"""
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from . import csv_analysis, final_detector

CHANNELS = final_detector.CHANNELS
FAULT_START_IDX = 22176            # benchmark fault onset (last 14 of 91 days)
LEAD_DAYS = 4                      # start streaming this many days earlier
ROWS_PER_DAY = final_detector.ROWS_PER_DAY
TRAIL = 2 * ROWS_PER_DAY           # rolling status window (2 days)
T0 = datetime(2025, 3, 1)          # fleet epoch (5-min packets)


def _cumulative_rate(flags):
    """Flag rate over everything seen so far — the causal version of the fan
    rule's full-record rate, so the live status converges to the verdict."""
    cs = np.cumsum(flags, dtype=np.float64)
    return cs / np.arange(1, len(flags) + 1)


def _spike_events_cumulative(spike):
    """Count of spike EVENTS (runs of consecutive spike packets) so far."""
    starts = ((spike == 1) &
              (np.concatenate([[0], spike[:-1]]) == 0)).astype(np.int32)
    return np.cumsum(starts)


class FleetStream:
    def __init__(self):
        self.fans = []        # per machine dict of precomputed arrays
        self.n = 0
        self.start = 0
        self.i = 0
        self.loaded = False

    def load(self):
        """Precompute the whole stream (call off the event loop)."""
        fans = []
        for mid in csv_analysis.machine_ids():
            path = csv_analysis.csv_path(mid)
            if path is None:
                continue
            report = csv_analysis.analyze(mid)
            arr = final_detector.packet_arrays(path)
            df = pd.read_csv(path, usecols=CHANNELS)
            values = df[CHANNELS].to_numpy(dtype=np.float32)
            n = len(values)

            ch_flags = arr["channel_flags"]
            rates = np.stack([_cumulative_rate(ch_flags[:, j])
                              for j in range(len(CHANNELS))], axis=1)
            cutoffs = np.array([final_detector.CHANNEL_CUTOFFS[c]
                                for c in CHANNELS])
            spike_ev = _spike_events_cumulative(arr["spike"])
            alert = (rates > cutoffs).any(axis=1) | (spike_ev > 1)
            watch = (arr["flags_any"] == 1) | (arr["packet_score"] >= 0.5) \
                    | (arr["spike"] == 1)
            status = np.where(alert, 2, np.where(watch, 1, 0)).astype(np.int8)

            z = arr["channel_z"]
            share = z / np.maximum(z.sum(axis=1, keepdims=True), 1e-9)
            fans.append(dict(
                machine_id=mid, n=n, values=values,
                score=arr["packet_score"], share=share.astype(np.float32),
                z=z, flags=arr["flags_any"], spike=arr["spike"],
                status=status, verdict=report["verdict"],
                fault_code=report["fault_code"]))
        self.fans = fans
        self.n = min(f["n"] for f in fans) if fans else 0
        self.start = max(0, FAULT_START_IDX - LEAD_DAYS * ROWS_PER_DAY)
        self.i = self.start
        self.loaded = True

    def tick(self):
        """One packet per machine; wraps back to the lead-in when the record
        ends. Returns the broadcast message."""
        i = self.i
        ts = (T0 + timedelta(minutes=5 * i)).isoformat(timespec="minutes")
        status_word = {0: "ok", 1: "watch", 2: "alert"}
        packets = []
        for f in self.fans:
            packets.append({
                "machine_id": f["machine_id"],
                "values": {c: round(float(f["values"][i, j]), 2)
                           for j, c in enumerate(CHANNELS)},
                "score": round(float(f["score"][i]), 3),
                "attribution": {c: round(float(f["share"][i, j]), 3)
                                for j, c in enumerate(CHANNELS)},
                "channel_z": {c: round(float(f["z"][i, j]), 1)
                              for j, c in enumerate(CHANNELS)},
                "flagged": int(f["flags"][i]),
                "spike": int(f["spike"][i]),
                "status": status_word[int(f["status"][i])],
            })
        self.i += 1
        if self.i >= self.n:
            self.i = self.start
        return {"type": "fleet", "index": i, "timestamp": ts,
                "day": i // ROWS_PER_DAY, "packets": packets}


stream = FleetStream()
