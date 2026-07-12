"""FINAL combined detector on the v2 3-month fleet:
  fan anomalous <=> (any channel rate > healthy MAX for that channel)   [rule E]
                 OR (spike events > healthy max spike events)            [stall detector]
Channel rates come from the profile+IF+anchor per-channel detector (cached).
Spike events from the cross-channel coincidence detector (cached).
Reports in-sample metrics AND 20-split held-out validation.
"""
import glob, pickle, json
import numpy as np, pandas as pd
from sklearn.metrics import precision_recall_fscore_support, confusion_matrix

CH_CACHE = "/home/claude/mo3_cache_v2"
SP_CACHE = "/home/claude/spike_cache_v2"
OUT_DIR = "/home/claude/dhwani_results"
CHANNELS = ["power_w", "accel_rms_g", "temp_c", "sound_dba"]

ch = {r["fan_id"]: r for r in (pickle.load(open(p, "rb")) for p in sorted(glob.glob(f"{CH_CACHE}/*.pkl")))}
sp = {r["fan_id"]: r for r in (pickle.load(open(p, "rb")) for p in sorted(glob.glob(f"{SP_CACHE}/*.pkl")))}

pdf = pd.DataFrame([{**{"fan_id": i, "fan_label": ch[i]["fan_label"], "fault_type": ch[i]["fault_type"],
                       "difficulty": ch[i]["difficulty"], "events": sp[i]["events"]},
                     **{f"rate_{c}": ch[i]["rates"][c] for c in CHANNELS}} for i in sorted(ch)])

h = pdf[pdf.fan_label == "healthy"]
cut = {c: h[f"rate_{c}"].max() for c in CHANNELS}
spike_cut = h["events"].max()          # =1; flag if events > 1

def decide(frame, cuts, scut):
    pred = np.zeros(len(frame), bool)
    for c in CHANNELS: pred |= (frame[f"rate_{c}"] > cuts[c]).values
    pred |= (frame["events"] > scut).values
    return pred

pred = decide(pdf, cut, spike_cut)
pdf["fan_pred_label"] = np.where(pred, "anomalous", "healthy")
ft = (pdf.fan_label == "anomalous").astype(int).values
p, r, f1, _ = precision_recall_fscore_support(ft, pred.astype(int), average="binary", zero_division=0, pos_label=1)
tn, fp, fn, tp = confusion_matrix(ft, pred.astype(int), labels=[0, 1]).ravel()

print("=" * 68)
print("FINAL COMBINED DETECTOR (rule E + spike) — v2 3-month fleet")
print("=" * 68)
print(f"fan-level: precision={p:.3f} recall={r:.3f} F1={f1:.3f}  (TP={tp} FP={fp} FN={fn} TN={tn})")

miss = pdf[(pdf.fan_label == "anomalous") & (~pred)]
print("\nremaining misses:")
print(miss[["fan_id", "fault_type"]].to_string(index=False) if len(miss) else "  none")

def _agg(g):
    return pd.Series({"n": len(g), "detected": int((g.fan_pred_label == "anomalous").sum()),
                      "rate": round((g.fan_pred_label == "anomalous").mean(), 3)})
print("\nby fault type:")
print(pdf[pdf.fan_label == "anomalous"].groupby("fault_type").apply(_agg, include_groups=False)
      .reset_index().sort_values("rate").to_string(index=False))

# held-out split validation (cutoffs from 70 healthy, test on other 70 + all anomalous)
rng = np.random.default_rng(42)
h_idx = pdf[pdf.fan_label == "healthy"].index.values.copy()
a_idx = pdf[pdf.fan_label == "anomalous"].index.values
f1s, ps, rs = [], [], []
for _ in range(20):
    rng.shuffle(h_idx)
    calh = pdf.loc[h_idx[:70]]
    test = pdf.loc[np.concatenate([h_idx[70:], a_idx])]
    cuts = {c: calh[f"rate_{c}"].max() for c in CHANNELS}
    scut = calh["events"].max()
    tpred = decide(test, cuts, scut)
    tft = (test.fan_label == "anomalous").astype(int).values
    pp, rr_, ff, _ = precision_recall_fscore_support(tft, tpred.astype(int), average="binary", zero_division=0, pos_label=1)
    f1s.append(ff); ps.append(pp); rs.append(rr_)
print(f"\nheld-out (20 splits): F1 mean={np.mean(f1s):.3f} min={np.min(f1s):.3f} | "
      f"precision mean={np.mean(ps):.3f} | recall mean={np.mean(rs):.3f}")

pdf.to_csv(f"{OUT_DIR}/final_per_fan.csv", index=False)
json.dump(dict(rule="any channel rate > healthy max OR spike events > healthy max",
               channel_cutoffs={c: float(cut[c]) for c in CHANNELS}, spike_cutoff=int(spike_cut),
               fan_level=dict(precision=round(float(p), 3), recall=round(float(r), 3), f1=round(float(f1), 3),
                              tp=int(tp), fp=int(fp), fn=int(fn), tn=int(tn)),
               held_out=dict(f1_mean=round(float(np.mean(f1s)), 3), f1_min=round(float(np.min(f1s)), 3))),
          open(f"{OUT_DIR}/final_summary.json", "w"), indent=2)
print(f"\nsaved -> {OUT_DIR}/final_per_fan.csv, final_summary.json")
