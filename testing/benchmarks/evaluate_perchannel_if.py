"""
============================================================================
DHWANI — PER-CHANNEL "ANY-FACTOR" ISOLATION FOREST   (same 200-fan dataset)
============================================================================
Change from the joint detector: instead of ONE Isolation Forest over all 4
channels' features (which averages a single bad channel together with 3 healthy
ones and dilutes single-factor faults to invisibility), run an INDEPENDENT
detector per channel and flag a packet if ANY single channel is anomalous.

  packet flagged  <=>  OR over channels { channel c looks anomalous at packet t }

Why this should rescue the 0% faults: sensor_drift_temp (temp-only),
efficiency_loss (power-only), and overheat_cooling (temp-dominant) each move
ONE channel. In the joint model that one channel's signal was averaged with
three quiet channels and washed out. Per-channel, temp is judged against temp's
own history alone, so a temp-only drift has nowhere to hide.

Honest tradeoff being measured: OR-ing 4 detectors also gives 4 independent
chances to false-alarm on a healthy fan, so per-channel flag rates must be kept
tight. Each channel keeps the SAME v3 discipline:
  - baseline-relative features (rolling z, roc, raw) for that channel only
  - IF fit on the early clean reference window only
  - hybrid dynamic (rolling + anchor) threshold on that channel's score
Then a per-channel data-driven cutoff (healthy mean + 2sd of that channel's
flag rate) decides if the CHANNEL is faulted on a fan; the FAN is anomalous if
ANY channel is faulted.

This also gives channel-attributed output — you learn WHICH factor faulted,
which is what a factory-floor dashboard actually wants.
"""
import numpy as np, pandas as pd, glob, os, json, warnings
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import precision_recall_fscore_support, confusion_matrix
warnings.filterwarnings("ignore")

DATA_DIR = "/home/claude/dhwani_fleet"
OUT_DIR  = "/home/claude/dhwani_results"
CHANNELS = ["power_w", "accel_rms_g", "temp_c", "sound_dba"]

CFG = dict(window=200, k=3.0, anchor_frac=0.3, ref_frac=0.35,
           random_state=42, n_estimators=120, max_features=1.0, contamination=0.05)


def channel_features(x, window):
    """Baseline-relative features for a SINGLE channel."""
    mp = max(10, window // 10)
    X = pd.DataFrame(index=x.index)
    rmean = x.rolling(window, min_periods=mp).mean()
    rstd  = x.rolling(window, min_periods=mp).std().replace(0, 1e-6)
    X["z"]   = (x - rmean) / rstd
    X["roc"] = x.diff().fillna(0)
    X["raw"] = x
    # add a couple of shape features so a single channel has enough for IF
    X["roc2"] = X["roc"].diff().fillna(0)
    X["z_absroll"] = X["z"].abs().rolling(mp, min_periods=1).mean()
    return X.bfill().fillna(0)


def dynamic_flags(scores, window, k, anchor_frac):
    s = pd.Series(scores); mp = max(10, window // 10)
    rm = s.rolling(window, min_periods=mp).mean()
    rs = s.rolling(window, min_periods=mp).std().replace(0, 1e-6)
    roll_thr = rm - k * rs
    na = max(mp, int(len(s) * anchor_frac))
    am, asd = s.iloc[:na].mean(), s.iloc[:na].std() + 1e-6
    return ((s < roll_thr) | (s < am - k * asd)).astype(int).values


def score_channel(x, cfg):
    """Return per-packet flags for one channel using v3 discipline."""
    X = channel_features(x.astype(float), cfg["window"])
    Xs = StandardScaler().fit_transform(X.values)
    n_ref = max(cfg["window"], int(len(X) * cfg["ref_frac"]))
    iso = IsolationForest(n_estimators=cfg["n_estimators"], max_features=cfg["max_features"],
                          contamination=cfg["contamination"], random_state=cfg["random_state"], n_jobs=-1)
    iso.fit(Xs[:n_ref])
    scores = iso.decision_function(Xs)
    return dynamic_flags(scores, cfg["window"], cfg["k"], cfg["anchor_frac"])


def run(cfg=CFG):
    man = pd.read_csv(f"{DATA_DIR}/_manifest.csv")
    files = sorted(glob.glob(f"{DATA_DIR}/fan_*.csv"))

    # First pass: per-fan, per-channel flag rates + per-channel flag vectors
    per = []   # dict per fan with channel flag vectors and rates
    for f in files:
        df = pd.read_csv(f); fname = os.path.basename(f)
        row = man[man.file == fname].iloc[0]
        ch_flags = {c: score_channel(df[c], cfg) for c in CHANNELS}
        rates = {c: float(ch_flags[c].mean()) for c in CHANNELS}
        per.append(dict(fname=fname, fan_id=int(row.fan_id), region=row.region,
                        fan_label=row.fan_label, fault_type=row.fault_type,
                        difficulty=row.difficulty,
                        y_true=df["is_anomaly"].values.astype(int),
                        ch_flags=ch_flags, rates=rates))

    pdf = pd.DataFrame([{**{"fname": p["fname"], "fan_id": p["fan_id"], "region": p["region"],
                           "fan_label": p["fan_label"], "fault_type": p["fault_type"],
                           "difficulty": p["difficulty"]},
                         **{f"rate_{c}": p["rates"][c] for c in CHANNELS}} for p in per])

    # per-CHANNEL data-driven cutoff from healthy fans (each channel independent)
    cutoffs = {}
    for c in CHANNELS:
        hr = pdf.loc[pdf.fan_label == "healthy", f"rate_{c}"].values
        cutoffs[c] = float(hr.mean() + 2 * (hr.std() + 1e-9))

    # a CHANNEL is faulted on a fan if its rate exceeds that channel's cutoff;
    # FAN is anomalous if ANY channel is faulted (OR).
    for c in CHANNELS:
        pdf[f"fault_{c}"] = (pdf[f"rate_{c}"] > cutoffs[c]).astype(int)
    pdf["fan_pred_label"] = np.where(pdf[[f"fault_{c}" for c in CHANNELS]].sum(axis=1) > 0,
                                     "anomalous", "healthy")
    pdf["faulted_channels"] = pdf.apply(
        lambda r: ",".join([c for c in CHANNELS if r[f"fault_{c}"] == 1]) or "-", axis=1)

    # ROW-LEVEL: a packet is predicted anomalous if ANY channel flags it
    all_true, all_or = [], []
    for p in per:
        or_flags = np.zeros(len(p["y_true"]), int)
        for c in CHANNELS:
            or_flags |= p["ch_flags"][c]
        all_true.append(p["y_true"]); all_or.append(or_flags)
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

    pdf_out = pdf[["fan_id", "fname", "region", "fan_label", "fault_type", "difficulty",
                   "fan_pred_label", "faulted_channels"] +
                  [f"rate_{c}" for c in CHANNELS]].copy()
    pdf_out.to_csv(f"{OUT_DIR}/perchannel_if_per_fan.csv", index=False)
    by_diff.to_csv(f"{OUT_DIR}/perchannel_if_by_difficulty.csv", index=False)
    by_fault.to_csv(f"{OUT_DIR}/perchannel_if_by_fault.csv", index=False)

    summary = dict(method="per-channel Isolation Forest, fan flagged if ANY channel anomalous (OR); per-channel data-driven cutoffs",
                   config=cfg, channel_cutoffs={c: round(cutoffs[c], 4) for c in CHANNELS},
                   fleet=dict(n_fans=len(pdf), healthy=int((pdf.fan_label == "healthy").sum()),
                              anomalous=int((pdf.fan_label == "anomalous").sum())),
                   row_level=dict(precision=round(rp, 3), recall=round(rr, 3), f1=round(rf1, 3),
                                  tp=int(r_tp), fp=int(r_fp), fn=int(r_fn), tn=int(r_tn), total_packets=int(len(yt))),
                   fan_level=dict(precision=round(fpp, 3), recall=round(frr, 3), f1=round(ff1, 3),
                                  tp=int(f_tp), fp=int(f_fp), fn=int(f_fn), tn=int(f_tn)))
    with open(f"{OUT_DIR}/perchannel_if_summary.json", "w") as fh:
        json.dump(summary, fh, indent=2)

    print("=" * 70)
    print("PER-CHANNEL 'ANY-FACTOR' ISOLATION FOREST  (OR across channels)")
    print("=" * 70)
    print("Per-channel healthy cutoffs (flag-rate):",
          {c: f"{cutoffs[c]*100:.2f}%" for c in CHANNELS})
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
    return summary


if __name__ == "__main__":
    run()
