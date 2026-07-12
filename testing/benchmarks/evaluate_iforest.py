"""
============================================================================
DHWANI — ISOLATION FOREST EVALUATION over the 200-fan fleet
Ported faithfully from ac_isolation_forest_v3.py (uploaded reference method).
============================================================================
Mirrors the uploaded v3 detector's architecture exactly, adapted from the
MPU6050 6-DoF schema to this fleet's 4-channel schema
(power_w, accel_rms_g, temp_c, sound_dba):

  Per-fan pipeline (identical strategy to v3):
    1. BASELINE-RELATIVE features per channel:
         <ch>_z   = (x - rolling_mean) / rolling_std   (deviation from own recent normal)
         <ch>_roc = x.diff()                           (rate of change)
         <ch>_raw = x                                  (absolute level for context)
       + two physics-aware cross-channel features, also z-scored:
         mech_energy   vibro-acoustic energy (vibration couples into sound)
         temp_decouple temp minus its power-implied linear expectation
    2. Fit IsolationForest on an EARLY REFERENCE WINDOW only (first ref_frac of
       the stream, assumed clean), then score the WHOLE stream. Key trick:
       whole-stream fitting lets a sustained fault masquerade as 'normal'.
    3. HYBRID DYNAMIC THRESHOLD on the score — flag a row if score dips
       > k*sigma below EITHER the rolling score baseline (drift immunity) OR an
       early anchor baseline (sustained-fault catch).
    4. DATA-DRIVEN device cutoff: fan is anomalous if flag-rate exceeds
       healthy_mean + 2*healthy_std, learned from healthy fans in this run.

Config locked to uploaded best_config.json:
    window=200, k=3.0, anchor_frac=0.3, ref_frac=0.35,
    random_state=42, n_estimators=120, max_features=1.0, contamination=0.05
"""

import numpy as np
import pandas as pd
import glob, os, json, warnings
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import precision_recall_fscore_support, confusion_matrix
warnings.filterwarnings("ignore")

DATA_DIR = "/home/claude/dhwani_fleet"
OUT_DIR  = "/home/claude/dhwani_results"
os.makedirs(OUT_DIR, exist_ok=True)

CHANNELS = ["power_w", "accel_rms_g", "temp_c", "sound_dba"]

BEST_CONFIG = dict(
    window=200, k=3.0, anchor_frac=0.3, ref_frac=0.35,
    random_state=42, n_estimators=120, max_features=1.0, contamination=0.05,
)


def _roll_feats(X, x, name, window, mp, *, raw=True):
    rmean = x.rolling(window, min_periods=mp).mean()
    rstd  = x.rolling(window, min_periods=mp).std().replace(0, 1e-6)
    X[f"{name}_z"]   = (x - rmean) / rstd
    X[f"{name}_roc"] = x.diff().fillna(0)
    if raw:
        X[f"{name}_raw"] = x


def engineer(df, window):
    X = pd.DataFrame(index=df.index)
    mp = max(10, window // 10)

    for c in CHANNELS:
        _roll_feats(X, df[c].astype(float), c, window, mp, raw=True)

    # physics-aware #1: vibro-acoustic energy, z-scored (drift-immune)
    acc = df["accel_rms_g"].astype(float)
    snd = df["sound_dba"].astype(float)
    snd_dev = snd - snd.rolling(window, min_periods=mp).mean()
    mech = np.sqrt((acc / (acc.rolling(window, min_periods=mp).mean() + 1e-6))**2
                   + (snd_dev / (snd.rolling(window, min_periods=mp).std().replace(0, 1e-6)))**2)
    _roll_feats(X, mech, "mech_energy", window, mp, raw=True)

    # physics-aware #2: temp decoupled from power (fit on clean early portion)
    p = df["power_w"].astype(float).values
    tmp = df["temp_c"].astype(float).values
    n_ref = max(window, int(len(df) * 0.35))
    A_ref = np.vstack([p[:n_ref], np.ones(n_ref)]).T
    coef, *_ = np.linalg.lstsq(A_ref, tmp[:n_ref], rcond=None)
    A_all = np.vstack([p, np.ones_like(p)]).T
    decouple = pd.Series(tmp - (A_all @ coef), index=df.index)
    _roll_feats(X, decouple, "temp_decouple", window, mp, raw=True)

    return X.bfill().fillna(0)


def dynamic_flags(scores, window, k, anchor_frac=0.3):
    s = pd.Series(scores)
    mp = max(10, window // 10)
    roll_mean = s.rolling(window, min_periods=mp).mean()
    roll_std  = s.rolling(window, min_periods=mp).std().replace(0, 1e-6)
    roll_thr  = roll_mean - k * roll_std
    n_anchor = max(mp, int(len(s) * anchor_frac))
    a_mean, a_std = s.iloc[:n_anchor].mean(), s.iloc[:n_anchor].std() + 1e-6
    anchor_thr = a_mean - k * a_std
    return ((s < roll_thr) | (s < anchor_thr)).astype(int).values


def score_fan(df, *, window, k, random_state, n_estimators,
              max_features, contamination, anchor_frac=0.3, ref_frac=0.35):
    X = engineer(df, window)
    Xs = StandardScaler().fit_transform(X.values)
    n_ref = max(window, int(len(X) * ref_frac))
    iso = IsolationForest(
        n_estimators=n_estimators, max_features=max_features,
        contamination=contamination, random_state=random_state, n_jobs=-1)
    iso.fit(Xs[:n_ref])
    scores = iso.decision_function(Xs)
    flags = dynamic_flags(scores, window, k, anchor_frac)
    return flags, scores, flags.mean()


def run(cfg=BEST_CONFIG):
    manifest = pd.read_csv(os.path.join(DATA_DIR, "_manifest.csv"))
    files = sorted(glob.glob(os.path.join(DATA_DIR, "fan_*.csv")))

    all_true, all_flags, rows = [], [], []
    for f in files:
        df = pd.read_csv(f)
        fname = os.path.basename(f)
        flags, scores, rate = score_fan(df, **cfg)
        y_true = df["is_anomaly"].values.astype(int)
        all_true.append(y_true); all_flags.append(flags)
        p, r, f1, _ = precision_recall_fscore_support(
            y_true, flags, average="binary", zero_division=0, pos_label=1)
        row = manifest[manifest.file == fname].iloc[0]
        rows.append(dict(
            fan_id=int(row.fan_id), file=fname, region=row.region,
            fan_label=row.fan_label, fault_type=row.fault_type, difficulty=row.difficulty,
            true_anom_rows=int(y_true.sum()), pred_anom_rows=int(flags.sum()),
            flag_rate=round(float(rate), 4),
            row_precision=round(p, 3), row_recall=round(r, 3), row_f1=round(f1, 3)))

    fdf = pd.DataFrame(rows)

    healthy_rates = fdf.loc[fdf.fan_label == "healthy", "flag_rate"].values
    hr_mean, hr_std = float(np.mean(healthy_rates)), float(np.std(healthy_rates) + 1e-6)
    dev_cutoff = hr_mean + 2.0 * hr_std
    fdf["fan_pred_label"] = np.where(fdf.flag_rate > dev_cutoff, "anomalous", "healthy")

    yt = np.concatenate(all_true); yp = np.concatenate(all_flags)
    rp, rr, rf1, _ = precision_recall_fscore_support(yt, yp, average="binary", zero_division=0, pos_label=1)
    r_tn, r_fp, r_fn, r_tp = confusion_matrix(yt, yp, labels=[0, 1]).ravel()

    fan_true = (fdf.fan_label == "anomalous").astype(int).values
    fan_pred = (fdf.fan_pred_label == "anomalous").astype(int).values
    fp_, fr_, ff1_, _ = precision_recall_fscore_support(fan_true, fan_pred, average="binary", zero_division=0, pos_label=1)
    f_tn, f_fp, f_fn, f_tp = confusion_matrix(fan_true, fan_pred, labels=[0, 1]).ravel()

    def _agg(g):
        return pd.Series({
            "n_fans": len(g), "detected": int((g.fan_pred_label == "anomalous").sum()),
            "detection_rate": round((g.fan_pred_label == "anomalous").mean(), 3),
            "mean_row_recall": round(g.row_recall.mean(), 3),
            "mean_row_precision": round(g.row_precision.mean(), 3)})
    by_diff = (fdf[fdf.fan_label == "anomalous"].groupby("difficulty")
               .apply(_agg, include_groups=False).reset_index().sort_values("detection_rate"))
    by_fault = (fdf[fdf.fan_label == "anomalous"].groupby("fault_type")
                .apply(_agg, include_groups=False).reset_index().sort_values("detection_rate"))

    fdf.to_csv(os.path.join(OUT_DIR, "per_fan_metrics.csv"), index=False)
    by_diff.to_csv(os.path.join(OUT_DIR, "by_difficulty.csv"), index=False)
    by_fault.to_csv(os.path.join(OUT_DIR, "by_fault_type.csv"), index=False)

    summary = dict(
        method="ported from ac_isolation_forest_v3.py (reference-window fit + hybrid dynamic/anchor threshold + data-driven device cutoff)",
        config=cfg,
        fleet=dict(n_fans=len(fdf), healthy=int((fdf.fan_label == "healthy").sum()),
                   anomalous=int((fdf.fan_label == "anomalous").sum())),
        device_cutoff=dict(healthy_flag_rate_mean=round(hr_mean, 4),
                           healthy_flag_rate_std=round(hr_std, 4), cutoff=round(dev_cutoff, 4)),
        row_level=dict(precision=round(rp, 3), recall=round(rr, 3), f1=round(rf1, 3),
                       tp=int(r_tp), fp=int(r_fp), fn=int(r_fn), tn=int(r_tn), total_packets=int(len(yt))),
        fan_level=dict(precision=round(fp_, 3), recall=round(fr_, 3), f1=round(ff1_, 3),
                       tp=int(f_tp), fp=int(f_fp), fn=int(f_fn), tn=int(f_tn)))
    with open(os.path.join(OUT_DIR, "summary.json"), "w") as fh:
        json.dump(summary, fh, indent=2)

    print("=" * 72)
    print("DHWANI — ISOLATION FOREST EVALUATION  (200 fans)")
    print("method: reference-window fit + hybrid dynamic/anchor threshold (v3 port)")
    print("=" * 72)
    print("Config:", cfg)
    print(f"Fleet : {len(fdf)} fans | {summary['fleet']['healthy']} healthy  {summary['fleet']['anomalous']} anomalous")
    print(f"Device cutoff (data-driven): healthy flag-rate mean={hr_mean*100:.2f}% std={hr_std*100:.2f}% -> cutoff={dev_cutoff*100:.2f}%")
    print()
    print("── ROW-LEVEL (per 5-min packet, pooled) " + "─" * 27)
    print(f"   packets   : {len(yt):,}")
    print(f"   precision : {rp:.3f}")
    print(f"   recall    : {rr:.3f}")
    print(f"   f1        : {rf1:.3f}")
    print(f"   confusion : TP={r_tp}  FP={r_fp}  FN={r_fn}  TN={r_tn}")
    print()
    print("── FAN-LEVEL (data-driven cutoff) " + "─" * 33)
    print(f"   precision : {fp_:.3f}")
    print(f"   recall    : {fr_:.3f}")
    print(f"   f1        : {ff1_:.3f}")
    print(f"   confusion : TP={f_tp}  FP={f_fp}  FN={f_fn}  TN={f_tn}")
    print()
    print("── DETECTION RATE BY DIFFICULTY (fan-level) " + "─" * 23)
    print(by_diff.to_string(index=False))
    print()
    print("── DETECTION RATE BY FAULT TYPE (fan-level) " + "─" * 23)
    print(by_fault.to_string(index=False))
    print()
    print("Artifacts ->", OUT_DIR)
    return summary


if __name__ == "__main__":
    run()
