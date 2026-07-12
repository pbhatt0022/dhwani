"""Process a batch of fans and save their per-channel flag vectors + rates to disk.
Lets the full 200-fan run be split across several foreground calls (background
execution keeps getting killed in this env)."""
import sys, os, glob, pickle
import numpy as np, pandas as pd
from evaluate_3mo_v2 import channel_flags, hour_of_week, CFG, CHANNELS, DATA_DIR

CACHE = "/home/claude/mo3_cache_v2"
os.makedirs(CACHE, exist_ok=True)

start = int(sys.argv[1]); end = int(sys.argv[2])
man = pd.read_csv(f"{DATA_DIR}/_manifest.csv")
files = sorted(glob.glob(f"{DATA_DIR}/fan_*.csv"))[start:end]

for f in files:
    fname = os.path.basename(f)
    out = f"{CACHE}/{fname}.pkl"
    if os.path.exists(out):
        continue
    df = pd.read_csv(f)
    how = hour_of_week(len(df))
    chf = {c: channel_flags(df[c], how, CFG).astype(np.int8) for c in CHANNELS}
    row = man[man.file == fname].iloc[0]
    rec = dict(fname=fname, fan_id=int(row.fan_id), region=row.region,
               fan_label=row.fan_label, fault_type=row.fault_type, difficulty=row.difficulty,
               y_true=df["is_anomaly"].values.astype(np.int8), ch_flags=chf,
               rates={c: float(chf[c].mean()) for c in CHANNELS})
    with open(out, "wb") as fh:
        pickle.dump(rec, fh)
    print(f"  done {fname}", flush=True)

print(f"batch {start}:{end} complete ({len(files)} fans)", flush=True)
