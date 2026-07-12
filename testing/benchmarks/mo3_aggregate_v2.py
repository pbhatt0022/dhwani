"""Aggregate cached per-fan flags -> final 3-month metrics."""
import os, glob, pickle, json
import numpy as np, pandas as pd
from sklearn.metrics import precision_recall_fscore_support, confusion_matrix

CACHE = "/home/claude/mo3_cache_v2"
OUT_DIR = "/home/claude/dhwani_results"
CHANNELS = ["power_w", "accel_rms_g", "temp_c", "sound_dba"]

recs = []
for p in sorted(glob.glob(f"{CACHE}/*.pkl")):
    with open(p, "rb") as fh:
        recs.append(pickle.load(fh))

pdf = pd.DataFrame([{**{"fname": r["fname"], "fan_id": r["fan_id"], "region": r["region"],
                       "fan_label": r["fan_label"], "fault_type": r["fault_type"],
                       "difficulty": r["difficulty"]},
                     **{f"rate_{c}": r["rates"][c] for c in CHANNELS}} for r in recs])

# per-channel data-driven cutoff from healthy fans
cutoffs = {}
for c in CHANNELS:
    hr = pdf.loc[pdf.fan_label == "healthy", f"rate_{c}"].values
    cutoffs[c] = float(hr.mean() + 2 * (hr.std() + 1e-9))
for c in CHANNELS:
    pdf[f"fault_{c}"] = (pdf[f"rate_{c}"] > cutoffs[c]).astype(int)
pdf["fan_pred_label"] = np.where(pdf[[f"fault_{c}" for c in CHANNELS]].sum(axis=1) > 0,
                                 "anomalous", "healthy")
pdf["faulted_channels"] = pdf.apply(
    lambda r: ",".join([c for c in CHANNELS if r[f"fault_{c}"] == 1]) or "-", axis=1)

# ROW-LEVEL (OR)
all_true, all_or = [], []
for r in recs:
    orf = np.zeros(len(r["y_true"]), int)
    for c in CHANNELS:
        orf |= r["ch_flags"][c].astype(int)
    all_true.append(r["y_true"].astype(int)); all_or.append(orf)
yt = np.concatenate(all_true); yp = np.concatenate(all_or)
rp, rr, rf1, _ = precision_recall_fscore_support(yt, yp, average="binary", zero_division=0, pos_label=1)
r_tn, r_fp, r_fn, r_tp = confusion_matrix(yt, yp, labels=[0, 1]).ravel()

# FAN-LEVEL
ft = (pdf.fan_label == "anomalous").astype(int).values
fpred = (pdf.fan_pred_label == "anomalous").astype(int).values
fpp, frr, ff1, _ = precision_recall_fscore_support(ft, fpred, average="binary", zero_division=0, pos_label=1)
f_tn, f_fp, f_fn, f_tp = confusion_matrix(ft, fpred, labels=[0, 1]).ravel()

def _agg(g):
    return pd.Series({"n_fans": len(g), "detected": int((g.fan_pred_label == "anomalous").sum()),
                      "detection_rate": round((g.fan_pred_label == "anomalous").mean(), 3)})
by_diff = (pdf[pdf.fan_label == "anomalous"].groupby("difficulty")
           .apply(_agg, include_groups=False).reset_index().sort_values("detection_rate"))
by_fault = (pdf[pdf.fan_label == "anomalous"].groupby("fault_type")
            .apply(_agg, include_groups=False).reset_index().sort_values("detection_rate"))

pdf[["fan_id", "fname", "region", "fan_label", "fault_type", "difficulty",
     "fan_pred_label", "faulted_channels"] + [f"rate_{c}" for c in CHANNELS]].to_csv(
    f"{OUT_DIR}/mo3_v2_per_fan.csv", index=False)
by_diff.to_csv(f"{OUT_DIR}/mo3_v2_by_difficulty.csv", index=False)
by_fault.to_csv(f"{OUT_DIR}/mo3_v2_by_fault.csv", index=False)

summary = dict(method="3-month baseline; per-channel hour-of-week profile (seasonally detrended) + per-channel IF; fan anomalous if ANY channel faults (OR); data-driven per-channel cutoffs",
               channel_cutoffs={c: round(cutoffs[c], 4) for c in CHANNELS},
               fleet=dict(n_fans=len(pdf), healthy=int((pdf.fan_label == "healthy").sum()),
                          anomalous=int((pdf.fan_label == "anomalous").sum())),
               row_level=dict(precision=round(rp, 3), recall=round(rr, 3), f1=round(rf1, 3),
                              tp=int(r_tp), fp=int(r_fp), fn=int(r_fn), tn=int(r_tn), total_packets=int(len(yt))),
               fan_level=dict(precision=round(fpp, 3), recall=round(frr, 3), f1=round(ff1, 3),
                              tp=int(f_tp), fp=int(f_fp), fn=int(f_fn), tn=int(f_tn)))
with open(f"{OUT_DIR}/mo3_v2_summary.json", "w") as fh:
    json.dump(summary, fh, indent=2)

print("=" * 70)
print("DHWANI — 3-MONTH BASELINE RESULTS (per-channel OR + seasonal hour-of-week profile)")
print("=" * 70)
print("Per-channel healthy cutoffs:", {c: f"{cutoffs[c]*100:.2f}%" for c in CHANNELS})
print()
print("── ROW-LEVEL (any channel flags the packet) ──")
print(f"   precision : {rp:.3f}")
print(f"   recall    : {rr:.3f}")
print(f"   f1        : {rf1:.3f}")
print(f"   confusion : TP={r_tp} FP={r_fp} FN={r_fn} TN={r_tn}")
print()
print("── FAN-LEVEL (fan anomalous if ANY channel faulted) ──")
print(f"   precision : {fpp:.3f}")
print(f"   recall    : {frr:.3f}")
print(f"   f1        : {ff1:.3f}")
print(f"   confusion : TP={f_tp} FP={f_fp} FN={f_fn} TN={f_tn}")
print()
print("── detection rate by difficulty ──")
print(by_diff.to_string(index=False))
print()
print("── detection rate by fault type ──")
print(by_fault.to_string(index=False))
