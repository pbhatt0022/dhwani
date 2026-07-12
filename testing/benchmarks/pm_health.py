"""PM step 1: daily health matrix for every fan.
health[fan, day, channel] = daily mean of |anchor-deviation z| (the frozen-anchor
signal from the final detector — the one that resists absorption). This is the
health signal the LSTM will learn to forecast. Cached to npz.
"""
import glob, os, sys
import numpy as np, pandas as pd
sys.path.insert(0, "/home/claude")
from evaluate_3mo_v2 import anchor_deviation, hour_of_week, CFG

DATA_DIR = "/home/claude/dhwani_fleet_3mo_v2"
OUT = "/home/claude/pm_health.npz"
CHANNELS = ["power_w", "accel_rms_g", "temp_c", "sound_dba"]
ROWS_PER_DAY = 288

start = int(sys.argv[1]); end = int(sys.argv[2])
part = f"/home/claude/pm_health_part_{start}_{end}.npz"
if os.path.exists(part):
    print("part exists, skipping"); sys.exit()

files = sorted(glob.glob(f"{DATA_DIR}/fan_*.csv"))[start:end]
mats, ids = [], []
for f in files:
    df = pd.read_csv(f)
    how = hour_of_week(len(df))
    n_train = int(len(df) * CFG["train_frac"])
    di = np.arange(len(df)) // ROWS_PER_DAY
    nd = int(di.max()) + 1
    m = np.zeros((nd, len(CHANNELS)), np.float32)
    for j, c in enumerate(CHANNELS):
        z = np.abs(anchor_deviation(df[c], how, n_train))
        m[:, j] = np.array([z[di == d].mean() for d in range(nd)])
    mats.append(m)
    ids.append(int(os.path.basename(f).split("_")[1]))
np.savez_compressed(part, health=np.stack(mats), fan_ids=np.array(ids))
print(f"part {start}:{end} done ({len(ids)} fans)")
