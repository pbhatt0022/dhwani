"""
============================================================================
DHWANI PREDICTIVE MAINTENANCE SYSTEM  —  deployable per-fan analyzer
============================================================================
Usage:  python dhwani_pm.py <fan_csv> [<fan_csv> ...]

Pipeline per fan (validated on the 200-fan v2 benchmark):
  1. DETECTION (fan verdict)  — per-channel profile+IF+anchor flags with
     healthy-max cutoffs, OR cross-channel spike events > 1.
     Benchmark: F1 0.983 in-sample / 0.944 held-out.
  2. DAILY ALERTS (early warning) — per-channel daily health index (frozen-
     anchor z, log-compressed) vs fleet-calibrated thresholds.
     Benchmark: median 2 days detection delay, ~6% daily false-alarm rate.
  3. PROGNOSIS (LSTM) — global LSTM (trained fan-split on fleet trajectories)
     recursively forecasts the 4-channel daily health 14 days ahead and
     projects the alert-threshold crossing -> estimated days-to-maintenance.

Outputs a human-readable report + JSON per fan.
"""
import sys, os, json
import numpy as np, pandas as pd
import torch, torch.nn as nn

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from evaluate_3mo_v2 import (channel_flags, anchor_deviation, hour_of_week, CFG)

CHANNELS = ["power_w", "accel_rms_g", "temp_c", "sound_dba"]
ROWS_PER_DAY = 288
HERE = os.path.dirname(os.path.abspath(__file__))

# fleet-calibrated parameters (from the 200-fan benchmark, healthy fans only)
CHANNEL_CUTOFFS = {"power_w": 0.0124, "accel_rms_g": 0.0148,
                   "temp_c": 0.0836, "sound_dba": 0.0069}
SPIKE_CUTOFF = 1
_cfgz = np.load(os.path.join(HERE, "pm_config.npz"))
ALERT_THR = _cfgz["alert_thr"]; SEQ = int(_cfgz["seq"])

class Prognoser(nn.Module):
    def __init__(self, ch=4, hidden=48):
        super().__init__()
        self.lstm = nn.LSTM(ch, hidden, 1, batch_first=True)
        self.head = nn.Linear(hidden, ch)
    def forward(self, x):
        o, _ = self.lstm(x); return self.head(o[:, -1])

_model = Prognoser()
_model.load_state_dict(torch.load(os.path.join(HERE, "pm_prognoser.pt"), weights_only=True))
_model.eval()

def spike_events(df, train_frac=0.70, z_spike=6.0, min_ch=2):
    n = len(df); n_train = int(n * train_frac)
    zmat = np.zeros((n, len(CHANNELS)))
    for j, c in enumerate(CHANNELS):
        x = df[c].astype(float)
        resid = (x - x.rolling(12, min_periods=1, center=True).median()).values
        tr = resid[:n_train]
        mad = 1.4826 * np.median(np.abs(tr - np.median(tr))) + 1e-9
        zmat[:, j] = np.abs(resid - np.median(tr)) / mad
    pk = ((zmat > z_spike).sum(axis=1) >= min_ch).astype(int)
    s = pd.Series(pk); grp = (s != s.shift()).cumsum()
    firsts = s.groupby(grp).first()
    return int((firsts == 1).sum()) if pk.sum() else 0

def analyze(path):
    df = pd.read_csv(path)
    fan = os.path.basename(path)
    how = hour_of_week(len(df))
    n_train = int(len(df) * CFG["train_frac"])

    # 1) detection: per-channel flag rates vs healthy-max cutoffs
    rates, faulted = {}, []
    for c in CHANNELS:
        fl = channel_flags(df[c], how, CFG)
        rates[c] = float(fl.mean())
        if rates[c] > CHANNEL_CUTOFFS[c]:
            faulted.append(c)
    ev = spike_events(df)
    verdict = "ANOMALOUS" if (faulted or ev > SPIKE_CUTOFF) else "HEALTHY"

    # 2) daily health + alerts
    di = np.arange(len(df)) // ROWS_PER_DAY
    nd = int(di.max()) + 1
    Hd = np.zeros((nd, len(CHANNELS)), np.float32)
    for j, c in enumerate(CHANNELS):
        z = np.abs(anchor_deviation(df[c], how, n_train))
        Hd[:, j] = np.log1p([z[di == d].mean() for d in range(nd)])
    daily_alert = (Hd > ALERT_THR).any(axis=1)
    first_alert = int(np.argmax(daily_alert)) if daily_alert.any() else None

    # 3) prognosis: 14-day recursive forecast + threshold crossing
    seq = torch.tensor(Hd[-SEQ:][None], dtype=torch.float32)
    preds = []
    with torch.no_grad():
        for _ in range(14):
            nxt = _model(seq); preds.append(nxt.numpy()[0])
            seq = torch.cat([seq[:, 1:], nxt[None]], dim=1)
    preds = np.array(preds)
    pc = (preds > ALERT_THR).any(axis=1)
    if daily_alert[-3:].any():
        maint = "NOW (currently alerting)"
        days_to = 0
    elif pc.any():
        days_to = int(np.argmax(pc)) + 1
        maint = f"in ~{days_to} days (forecast crossing)"
    else:
        days_to = None
        maint = "not within 14-day horizon"

    report = dict(fan=fan, verdict=verdict, faulted_channels=faulted,
                  spike_events=ev, channel_flag_rates={c: round(rates[c], 4) for c in CHANNELS},
                  first_alert_day=first_alert, days_of_data=nd,
                  latest_health={c: round(float(Hd[-1, j]), 2) for j, c in enumerate(CHANNELS)},
                  alert_thresholds={c: round(float(ALERT_THR[j]), 2) for j, c in enumerate(CHANNELS)},
                  maintenance=maint, days_to_maintenance=days_to)

    print(f"\n{'='*64}\nFAN: {fan}")
    print(f"  VERDICT              : {verdict}" + (f"  (channels: {', '.join(faulted)})" if faulted else ""))
    print(f"  spike events         : {ev} (stall alarm if > {SPIKE_CUTOFF})")
    print(f"  first daily alert    : " + (f"day {first_alert}/{nd}" if first_alert is not None else "none"))
    print(f"  latest health (log z): " + "  ".join(f"{c.split('_')[0]}={report['latest_health'][c]}" for c in CHANNELS))
    print(f"  MAINTENANCE          : {maint}")
    return report

if __name__ == "__main__":
    out = [analyze(p) for p in sys.argv[1:]]
    with open("pm_reports.json", "w") as fh:
        json.dump(out, fh, indent=2)
    print(f"\nreports saved -> pm_reports.json")
