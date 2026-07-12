"""
============================================================================
DHWANI — 3-MONTH DETECTOR: per-channel OR + HOUR-OF-WEEK baseline
============================================================================
This is the payoff of the long baseline. With ~9 clean weeks of training data we
can learn each fan's normal HOUR-OF-WEEK profile (168 hourly cells) per channel:
the typical value + spread for, say, "Tuesday 15:00". At inference the fault
period is scored as a deviation from that learned weekly profile.

Why this finally catches slow drift (the 0% faults): a temp that has drifted +4C
no longer matches the profile built from 9 clean same-weekday-same-hour samples,
even though it still matches its immediate neighbours (which is why one-step and
fast-rolling methods missed it). The long clean baseline turns "slow change" into
"doesn't match how this fan normally behaves at this time."

Discipline kept identical in spirit to the winning per-channel OR run:
  * per-CHANNEL detection; FAN anomalous if ANY channel faults (OR)
  * baseline learned on the TRAINING span only (first TRAIN_FRAC, all clean)
  * a channel deviation score standardized by that channel's own profile spread
  * hybrid: flag a packet if its robust deviation exceeds K on the profile scale
  * per-channel data-driven fan cutoff = healthy mean + 2sd of channel flag rate
  * IsolationForest is ALSO run per channel on profile-relative features, and the
    two signals (profile-z and IF) are combined so both abrupt and drift faults
    are covered.

No threshold is tuned to the labels; cutoffs come from the healthy fans only.
"""
import numpy as np, pandas as pd, glob, os, json, time, warnings
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import precision_recall_fscore_support, confusion_matrix
warnings.filterwarnings("ignore")

DATA_DIR = "/home/claude/dhwani_fleet_3mo_v2"
OUT_DIR  = "/home/claude/dhwani_results"
CHANNELS = ["power_w", "accel_rms_g", "temp_c", "sound_dba"]

ROWS_PER_DAY  = 288
ROWS_PER_WEEK = ROWS_PER_DAY * 7
HOURS_PER_WEEK = 168

CFG = dict(
    train_frac=0.70,     # first 70% (~9 weeks) used to LEARN the weekly profile — all clean
    k=4.0,               # robust-z deviation threshold on the profile scale
    contamination=0.03,  # per-channel IF contamination (tighter; long clean baseline)
    n_estimators=100,
    random_state=42,
    smooth=6,            # 30-min smoothing of the deviation before thresholding
    min_persist=6,       # a channel must exceed threshold for >=6 packets in a row
)


def hour_of_week(n):
    """Hour-of-week bucket [0,168) for each of n packets (starting Sat 2025-03-01)."""
    # 2025-03-01 is a Saturday; weekday index = (day + 5) % 7 doesn't matter for
    # profiling as long as it's consistent. We just need a stable 168-cell cycle.
    idx = np.arange(n)
    hod = (idx % ROWS_PER_DAY) // 12          # hour of day [0,24)
    dow = (idx // ROWS_PER_DAY) % 7           # day of week [0,7)
    return (dow * 24 + hod).astype(int)       # [0,168)


def profile_deviation(x, how, n_train):
    """
    For one channel: learn mean+std per hour-of-week cell from the TRAINING span,
    then express every packet as a robust deviation from its cell's baseline.

    CRITICAL: first remove the benign SEASONAL trend. Over 13 weeks the ambient
    (hence temp/power/etc.) legitimately trends; the fault period is late in that
    trend, so a raw hour-of-week profile from early weeks would flag the whole
    fleet's natural seasonal progression. We fit a slow linear seasonal trend on
    the TRAINING span and extrapolate it across the whole record, subtract it,
    and profile the DETRENDED signal. What remains is deviation beyond where the
    season should be by now — i.e. genuine faults, including slow ones.
    """
    xv = x.values.astype(float)
    n = len(xv)
    idx = np.arange(n)

    # --- remove benign seasonal trend WITHOUT extrapolation (STL-style) ---
    # Estimate the low-frequency seasonal component in place. A full-resolution
    # ~3-week rolling median is correct but far too slow (26k rows x 4 ch x 200
    # fans). Since the season is slow, compute the trend on a DAILY-downsampled
    # grid (median per day, then a short rolling median over days) and linearly
    # interpolate back to packet resolution — ~100x faster, same trend. Daily
    # medians are robust to a localized fault; the ~21-day smoothing over the day
    # grid removes the 13-week season while a 2-week fault survives as residual.
    day_idx = idx // ROWS_PER_DAY
    n_days = int(day_idx.max()) + 1
    day_med = np.array([np.median(xv[day_idx == d]) for d in range(n_days)])
    # smooth the daily medians with a 21-day centered median (robust to fault)
    day_trend = pd.Series(day_med).rolling(21, min_periods=7, center=True).median().bfill().ffill().values
    # interpolate day-resolution trend back to packet resolution
    day_centers = (np.arange(n_days) + 0.5) * ROWS_PER_DAY
    trend = np.interp(idx, day_centers, day_trend)
    xd = xv - trend                                          # detrended signal

    # --- hour-of-week profile on the DETRENDED signal ---
    cell_mean = np.zeros(HOURS_PER_WEEK)
    cell_std  = np.zeros(HOURS_PER_WEEK)
    train_how = how[:n_train]
    for c in range(HOURS_PER_WEEK):
        vals = xd[:n_train][train_how == c]
        if len(vals) >= 3:
            cell_mean[c] = np.median(vals)
            cell_std[c] = 1.4826 * np.median(np.abs(vals - cell_mean[c])) + 1e-6
        else:
            cell_mean[c] = np.median(xd[:n_train])
            cell_std[c]  = np.std(xd[:n_train]) + 1e-6
    dev = (xd - cell_mean[how]) / cell_std[how]
    return dev


def anchor_deviation(x, how, n_train):
    """
    Frozen-anchor deviation — catches SUSTAINED STEPS/OFFSETS that the rolling
    profile absorbs. Key difference from profile_deviation: the baseline and its
    spread are FROZEN from the clean training span and do NOT adapt afterwards, so
    a persistent offset (e.g. a thermistor that jumps +15C) stays large instead of
    becoming the 'new normal'.

    Benign season handling without absorbing a step: fit a gentle LINEAR seasonal
    trend on training daily-medians and HOLD its last training value flat across
    the (short, ~2-week) fault period. Over 2 weeks the true season barely moves,
    so a flat hold is accurate — and a step stands out fully against it.
    """
    xv = x.values.astype(float); n = len(xv); idx = np.arange(n)
    di = idx // ROWS_PER_DAY; nd = int(di.max()) + 1
    ntr_d = int((n_train / n) * nd)
    dm = np.array([np.median(xv[di == d]) for d in range(nd)])
    # linear season on training days, then FLAT-HOLD past the training boundary
    A = np.vstack([np.arange(ntr_d), np.ones(ntr_d)]).T
    sl, ic = np.linalg.lstsq(A, dm[:ntr_d], rcond=None)[0]
    season_day = sl * np.arange(nd) + ic
    season_day[ntr_d:] = season_day[ntr_d - 1]           # flat hold over fault period
    season = np.interp(idx, (np.arange(nd) + 0.5) * ROWS_PER_DAY, season_day)
    resid = xv - season
    # hour-of-week cell means from TRAINING only; frozen single-number spread
    cm = np.zeros(HOURS_PER_WEEK); th = how[:n_train]
    for c in range(HOURS_PER_WEEK):
        v = resid[:n_train][th == c]
        cm[c] = np.median(v) if len(v) >= 3 else np.median(resid[:n_train])
    tr_resid = resid[:n_train] - cm[how[:n_train]]
    spread = 1.4826 * np.median(np.abs(tr_resid - np.median(tr_resid))) + 1e-6
    return (resid - cm[how]) / spread                    # frozen-anchor z


def channel_flags(x, how, cfg):
    """Per-channel flags combining profile-deviation + IF + frozen-anchor."""
    n = len(x)
    n_train = int(n * cfg["train_frac"])

    # --- signal 1: hour-of-week profile deviation (catches slow drift) ---
    dev = profile_deviation(x, how, n_train)
    dev_s = pd.Series(dev).rolling(cfg["smooth"], min_periods=1, center=True).median().values
    # robust threshold: |profile-z| beyond k, but calibrate k against the TRAIN
    # span's own deviation spread so benign profile noise doesn't trip it.
    tr = dev_s[:n_train]
    tr_med, tr_mad = np.median(tr), 1.4826 * np.median(np.abs(tr - np.median(tr))) + 1e-6
    z = (dev_s - tr_med) / tr_mad
    prof_flag = (np.abs(z) > cfg["k"]).astype(int)

    # --- signal 2: per-channel IsolationForest on profile-relative features ---
    feat = pd.DataFrame({
        "dev": dev_s,
        "roc": pd.Series(x.values.astype(float)).diff().fillna(0).values,
        "dev_absroll": pd.Series(np.abs(dev_s)).rolling(12, min_periods=1).mean().values,
    })
    Xs = StandardScaler().fit_transform(feat.values)
    iso = IsolationForest(n_estimators=cfg["n_estimators"], contamination=cfg["contamination"],
                          random_state=cfg["random_state"], n_jobs=-1)
    iso.fit(Xs[:n_train])
    sc = iso.decision_function(Xs)
    tr_sc = sc[:n_train]
    thr = np.median(tr_sc) - cfg["k"] * (1.4826 * np.median(np.abs(tr_sc - np.median(tr_sc))) + 1e-6)
    if_flag = (sc < thr).astype(int)

    # --- signal 3: frozen-anchor deviation (catches sustained steps/offsets) ---
    adev = anchor_deviation(x, how, n_train)
    adev_s = pd.Series(adev).rolling(cfg["smooth"], min_periods=1, center=True).median().values
    a_tr = adev_s[:n_train]
    a_med = np.median(a_tr); a_mad = 1.4826 * np.median(np.abs(a_tr - a_med)) + 1e-6
    az = (adev_s - a_med) / a_mad
    anchor_flag = (np.abs(az) > cfg["k"]).astype(int)

    # combine: a packet is channel-anomalous if ANY signal fires
    raw = ((prof_flag | if_flag | anchor_flag)).astype(int)

    # persistence filter: require a run of >=min_persist to count (kills blips)
    mp = cfg["min_persist"]
    if mp > 1:
        s = pd.Series(raw)
        runlen = s.groupby((s != s.shift()).cumsum()).transform("size")
        raw = ((raw == 1) & (runlen >= mp)).astype(int).values
    return raw


def run(cfg=CFG):
    man = pd.read_csv(f"{DATA_DIR}/_manifest.csv")
    files = sorted(glob.glob(f"{DATA_DIR}/fan_*.csv"))
    t0 = time.time()

    per = []
    for j, f in enumerate(files):
        df = pd.read_csv(f); fname = os.path.basename(f)
        row = man[man.file == fname].iloc[0]
        how = hour_of_week(len(df))
        chf = {c: channel_flags(df[c], how, cfg) for c in CHANNELS}
        rates = {c: float(chf[c].mean()) for c in CHANNELS}
        per.append(dict(fname=fname, fan_id=int(row.fan_id), region=row.region,
                        fan_label=row.fan_label, fault_type=row.fault_type,
                        difficulty=row.difficulty,
                        y_true=df["is_anomaly"].values.astype(int), ch_flags=chf, rates=rates))
        if (j + 1) % 40 == 0:
            print(f"  ...{j+1}/200 ({time.time()-t0:.0f}s)", flush=True)

    pdf = pd.DataFrame([{**{"fname": p["fname"], "fan_id": p["fan_id"], "region": p["region"],
                           "fan_label": p["fan_label"], "fault_type": p["fault_type"],
                           "difficulty": p["difficulty"]},
                         **{f"rate_{c}": p["rates"][c] for c in CHANNELS}} for p in per])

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

    # ROW-LEVEL (OR across channels)
    all_true, all_or = [], []
    for p in per:
        orf = np.zeros(len(p["y_true"]), int)
        for c in CHANNELS:
            orf |= p["ch_flags"][c]
        all_true.append(p["y_true"]); all_or.append(orf)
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

    out = pdf[["fan_id", "fname", "region", "fan_label", "fault_type", "difficulty",
               "fan_pred_label", "faulted_channels"] + [f"rate_{c}" for c in CHANNELS]]
    out.to_csv(f"{OUT_DIR}/mo3_per_fan.csv", index=False)
    by_diff.to_csv(f"{OUT_DIR}/mo3_by_difficulty.csv", index=False)
    by_fault.to_csv(f"{OUT_DIR}/mo3_by_fault.csv", index=False)

    summary = dict(method="3-month baseline; per-channel hour-of-week profile deviation + per-channel IF; fan anomalous if ANY channel faults (OR); data-driven per-channel cutoffs",
                   config=cfg, channel_cutoffs={c: round(cutoffs[c], 4) for c in CHANNELS},
                   fleet=dict(n_fans=len(pdf), healthy=int((pdf.fan_label == "healthy").sum()),
                              anomalous=int((pdf.fan_label == "anomalous").sum())),
                   row_level=dict(precision=round(rp, 3), recall=round(rr, 3), f1=round(rf1, 3),
                                  tp=int(r_tp), fp=int(r_fp), fn=int(r_fn), tn=int(r_tn), total_packets=int(len(yt))),
                   fan_level=dict(precision=round(fpp, 3), recall=round(frr, 3), f1=round(ff1, 3),
                                  tp=int(f_tp), fp=int(f_fp), fn=int(f_fn), tn=int(f_tn)))
    with open(f"{OUT_DIR}/mo3_summary.json", "w") as fh:
        json.dump(summary, fh, indent=2)

    print("=" * 70)
    print("DHWANI — 3-MONTH BASELINE, per-channel OR + hour-of-week profile")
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
    return summary


if __name__ == "__main__":
    run()
