"""Spike/stall detector for the v2 fleet — targets intermittent_stall.
Signature: 1-3 packet events where >=2 channels are SIMULTANEOUSLY extreme
relative to a short local baseline. No persistence filter (that's what erased
stalls in the main detector). Fan-level: spike event count > healthy max count.
Saves per-fan spike event counts + per-packet spike flags to cache for reuse.
"""
import glob, os, pickle
import numpy as np, pandas as pd

DATA_DIR = "/home/claude/dhwani_fleet_3mo_v2"
CACHE = "/home/claude/spike_cache_v2"
os.makedirs(CACHE, exist_ok=True)
CHANNELS = ["power_w", "accel_rms_g", "temp_c", "sound_dba"]
TRAIN_FRAC = 0.70
Z_SPIKE = 6.0       # per-channel robust z to call a packet extreme
MIN_CH = 2          # channels that must be extreme simultaneously

def spike_flags(df):
    n = len(df); n_train = int(n * TRAIN_FRAC)
    zmat = np.zeros((n, len(CHANNELS)))
    for j, c in enumerate(CHANNELS):
        x = df[c].astype(float)
        resid = (x - x.rolling(12, min_periods=1, center=True).median()).values
        tr = resid[:n_train]
        mad = 1.4826 * np.median(np.abs(tr - np.median(tr))) + 1e-9
        zmat[:, j] = np.abs(resid - np.median(tr)) / mad
    hits = (zmat > Z_SPIKE).sum(axis=1)
    pk = (hits >= MIN_CH).astype(np.int8)
    # count events = groups of consecutive spike packets
    s = pd.Series(pk)
    grp = (s != s.shift()).cumsum()
    events = int(s.groupby(grp).first()[s.groupby(grp).first() == 1].count()) if pk.sum() else 0
    return pk, events

man = pd.read_csv(f"{DATA_DIR}/_manifest.csv")
rows = []
for f in sorted(glob.glob(f"{DATA_DIR}/fan_*.csv")):
    fname = os.path.basename(f)
    out = f"{CACHE}/{fname}.pkl"
    if os.path.exists(out):
        with open(out, "rb") as fh: rec = pickle.load(fh)
    else:
        df = pd.read_csv(f)
        pk, events = spike_flags(df)
        row = man[man.file == fname].iloc[0]
        rec = dict(fname=fname, fan_id=int(row.fan_id), fan_label=row.fan_label,
                   fault_type=row.fault_type, spike_flags=pk, events=events)
        with open(out, "wb") as fh: pickle.dump(rec, fh)
    rows.append({k: rec[k] for k in ["fan_id", "fan_label", "fault_type", "events"]})

sdf = pd.DataFrame(rows)
h = sdf[sdf.fan_label == "healthy"]["events"]
print(f"Healthy spike-event counts: mean={h.mean():.1f} p99={np.percentile(h,99):.0f} max={h.max()}")
print("\nAnomalous fans by fault type — spike event counts:")
print(sdf[sdf.fan_label == "anomalous"].groupby(sdf.fault_type.str.split(" ").str[0])["events"]
      .agg(["count", "mean", "min", "max"]).round(1).to_string())
print("\nintermittent_stall fans specifically:")
print(sdf[sdf.fault_type.str.contains("stall")][["fan_id", "events"]].to_string(index=False))
