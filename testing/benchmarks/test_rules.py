"""Test fan-level DECISION RULE variants on the cached per-channel flags (v2 fleet).
The per-packet channel flags are fixed (from the profile+IF+anchor detector);
what varies is how per-channel flag rates -> fan verdict. All cutoffs remain
functions of the HEALTHY fans' rates only (no label tuning inside a rule);
comparing rules by test F1 has selection optimism, which we note in reporting.
"""
import glob, pickle
import numpy as np, pandas as pd
from sklearn.metrics import precision_recall_fscore_support

CACHE = "/home/claude/mo3_cache_v2"
CHANNELS = ["power_w", "accel_rms_g", "temp_c", "sound_dba"]

recs = []
for p in sorted(glob.glob(f"{CACHE}/*.pkl")):
    with open(p, "rb") as fh:
        recs.append(pickle.load(fh))

pdf = pd.DataFrame([{**{"fan_id": r["fan_id"], "fan_label": r["fan_label"],
                       "fault_type": r["fault_type"]},
                     **{f"rate_{c}": r["rates"][c] for c in CHANNELS}} for r in recs])
healthy = pdf[pdf.fan_label == "healthy"]

def stats(c):
    hr = healthy[f"rate_{c}"].values
    return hr.mean(), hr.std(), np.percentile(hr, 99), hr.max()

def evaluate(pred_anom, name):
    ft = (pdf.fan_label == "anomalous").astype(int).values
    p, r, f1, _ = precision_recall_fscore_support(ft, pred_anom.astype(int),
                                                  average="binary", zero_division=0, pos_label=1)
    tp = int(((ft == 1) & (pred_anom == 1)).sum()); fp = int(((ft == 0) & (pred_anom == 1)).sum())
    fn = int(((ft == 1) & (pred_anom == 0)).sum())
    return dict(rule=name, precision=round(p, 3), recall=round(r, 3), f1=round(f1, 3),
                tp=tp, fp=fp, fn=fn)

rows = []

# A: current — any channel > mean + 2sd
cut = {c: stats(c)[0] + 2 * stats(c)[1] for c in CHANNELS}
pred = np.zeros(len(pdf), bool)
for c in CHANNELS: pred |= (pdf[f"rate_{c}"] > cut[c]).values
rows.append(evaluate(pred, "A: any ch > mean+2sd (current)"))

# B: temp stricter (mean+3sd), others 2sd — target the temp FPs
cut = {c: stats(c)[0] + (3 if c == "temp_c" else 2) * stats(c)[1] for c in CHANNELS}
pred = np.zeros(len(pdf), bool)
for c in CHANNELS: pred |= (pdf[f"rate_{c}"] > cut[c]).values
rows.append(evaluate(pred, "B: temp 3sd, others 2sd"))

# C: all channels mean+2.5sd
cut = {c: stats(c)[0] + 2.5 * stats(c)[1] for c in CHANNELS}
pred = np.zeros(len(pdf), bool)
for c in CHANNELS: pred |= (pdf[f"rate_{c}"] > cut[c]).values
rows.append(evaluate(pred, "C: any ch > mean+2.5sd"))

# D: cutoff = healthy p99 per channel (rank-based, robust to non-normal rates)
cut = {c: stats(c)[2] for c in CHANNELS}
pred = np.zeros(len(pdf), bool)
for c in CHANNELS: pred |= (pdf[f"rate_{c}"] > cut[c]).values
rows.append(evaluate(pred, "D: any ch > healthy p99"))

# E: cutoff = healthy MAX per channel (strictest data-driven)
cut = {c: stats(c)[3] for c in CHANNELS}
pred = np.zeros(len(pdf), bool)
for c in CHANNELS: pred |= (pdf[f"rate_{c}"] > cut[c]).values
rows.append(evaluate(pred, "E: any ch > healthy max"))

# F: temp needs corroboration — temp alone requires ANOTHER channel elevated at 1sd
cut2 = {c: stats(c)[0] + 2 * stats(c)[1] for c in CHANNELS}
cut1 = {c: stats(c)[0] + 1 * stats(c)[1] for c in CHANNELS}
nontemp = [c for c in CHANNELS if c != "temp_c"]
pred_nt = np.zeros(len(pdf), bool)
for c in nontemp: pred_nt |= (pdf[f"rate_{c}"] > cut2[c]).values
temp_hi = (pdf["rate_temp_c"] > cut2["temp_c"]).values
corrob = np.zeros(len(pdf), bool)
for c in nontemp: corrob |= (pdf[f"rate_{c}"] > cut1[c]).values
# temp counts if strongly elevated OR (elevated + corroborated)
temp_very = (pdf["rate_temp_c"] > stats("temp_c")[0] + 3.5 * stats("temp_c")[1]).values
pred = pred_nt | temp_very | (temp_hi & corrob)
rows.append(evaluate(pred, "F: temp needs corroboration or 3.5sd"))

# G: z-score sum — combine evidence across channels (soft OR)
z = np.zeros(len(pdf))
for c in CHANNELS:
    m, s, _, _ = stats(c)
    z += np.clip((pdf[f"rate_{c}"].values - m) / (s + 1e-9), 0, None)
# cutoff from healthy z distribution
hz = z[(pdf.fan_label == "healthy").values]
pred = z > (hz.mean() + 2 * hz.std())
rows.append(evaluate(pred, "G: summed channel z > healthy mean+2sd"))

out = pd.DataFrame(rows).sort_values("f1", ascending=False)
print(out.to_string(index=False))
