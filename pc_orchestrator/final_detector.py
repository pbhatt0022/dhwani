"""Dhwani final detector + predictive-maintenance analyzer.

This is the detector that replaced the original z-score/Isolation-Forest CSV
analysis. It is a direct port of the validated v2 benchmark pipeline
(testing/ has the full methodology and numbers — F1 0.983 in-sample /
0.944 held-out on the 200-fan fleet):

  per CHANNEL (power_w, accel_rms_g, temp_c, sound_dba):
    signal 1  hour-of-week PROFILE deviation   — catches slow drift
    signal 2  per-channel ISOLATION FOREST     — catches abrupt faults
    signal 3  FROZEN-ANCHOR deviation          — catches sustained steps/offsets
    OR the three, then a >=6-packet persistence filter kills blips.

  fan verdict:  ANOMALOUS  <=>  any channel flag-rate > that channel's
                HEALTHY-MAX cutoff (calibrated on the benchmark's 140 healthy
                fans, never on labels)   OR   cross-channel SPIKE events > 1
                (the dedicated stall detector — spikes are 1-3 packet events
                that the persistence filter would otherwise erase).

  prognosis:    per-channel daily health index (frozen-anchor |z|, log1p) vs
                fleet-calibrated alert thresholds; a global LSTM (trained
                fan-split on the benchmark, weights shipped in pm_model/)
                forecasts the 4-channel health 14 days ahead and projects the
                threshold crossing -> days-to-maintenance. Inference runs in
                pure numpy: torch ships no win_arm64 wheels, and a 1-layer
                LSTM forward pass doesn't need it.

Results are cached to pc_orchestrator/fleet_cache/ keyed by CSV mtime, so the
~5 s/fan analysis runs once per data change, not per request. The cache also
keeps per-packet score + per-channel attribution arrays for the floor page's
live streaming view.
"""
import json
import os
import threading
from pathlib import Path

import numpy as np
import pandas as pd

CHANNELS = ["power_w", "accel_rms_g", "temp_c", "sound_dba"]
CHANNEL_LABEL = {"power_w": "power", "accel_rms_g": "vibration",
                 "temp_c": "temperature", "sound_dba": "sound"}
ROWS_PER_DAY = 288
HOURS_PER_WEEK = 168

# identical to the benchmark run that produced the shipped cutoffs
CFG = dict(train_frac=0.70, k=4.0, contamination=0.03, n_estimators=100,
           random_state=42, smooth=6, min_persist=6)

# healthy-MAX cutoffs from the 200-fan v2 benchmark (140 healthy fans),
# full precision from testing/results/final/final_summary.json
CHANNEL_CUTOFFS = {"power_w": 0.012362637362637362,
                   "accel_rms_g": 0.014804639804639804,
                   "temp_c": 0.08356227106227106,
                   "sound_dba": 0.006868131868131868}
SPIKE_CUTOFF = 1          # healthy fans show 0-1 spike events; stall fans 15-24
SPIKE_Z = 6.0             # per-channel robust z to call a packet extreme
SPIKE_MIN_CH = 2          # channels that must be extreme simultaneously

_MODEL_DIR = Path(__file__).resolve().parent / "pm_model"
_CACHE_DIR = Path(__file__).resolve().parent / "fleet_cache"
_cfg = np.load(_MODEL_DIR / "pm_config.npz")
ALERT_THR = _cfg["alert_thr"].astype(np.float32)   # per-channel log1p health
SEQ = int(_cfg["seq"])                             # LSTM lookback (days)
FORECAST_DAYS = 14

_lock = threading.Lock()
_mem_cache = {}  # csv path -> {"mtime": float, "report": dict}


# ---------------------------------------------------------------------------
# LSTM prognoser — numpy inference over the trained torch weights
# ---------------------------------------------------------------------------
_w = np.load(_MODEL_DIR / "pm_prognoser_weights.npz")
_W_IH = _w["lstm__weight_ih_l0"]    # (4H, C)  gate order i, f, g, o
_W_HH = _w["lstm__weight_hh_l0"]    # (4H, H)
_B = _w["lstm__bias_ih_l0"] + _w["lstm__bias_hh_l0"]
_HEAD_W = _w["head__weight"]        # (C, H)
_HEAD_B = _w["head__bias"]
_HID = _W_HH.shape[1]


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


def _lstm_step(x, h, c):
    g = _W_IH @ x + _W_HH @ h + _B
    i, f, gg, o = (g[:_HID], g[_HID:2 * _HID],
                   g[2 * _HID:3 * _HID], g[3 * _HID:])
    c = _sigmoid(f) * c + _sigmoid(i) * np.tanh(gg)
    h = _sigmoid(o) * np.tanh(c)
    return h, c


def lstm_forecast(hist, horizon=FORECAST_DAYS):
    """Recursive multi-day forecast from a (SEQ, 4) log1p-health history.
    Matches torch: run the sequence, predict the next day from the last hidden
    state, append, repeat."""
    seq = list(np.asarray(hist, dtype=np.float32))
    out = []
    for _ in range(horizon):
        h = np.zeros(_HID, np.float32)
        c = np.zeros(_HID, np.float32)
        for x in seq[-SEQ:]:
            h, c = _lstm_step(x, h, c)
        nxt = _HEAD_W @ h + _HEAD_B
        out.append(nxt)
        seq.append(nxt)
    return np.array(out)


# ---------------------------------------------------------------------------
# Detector signals (port of the benchmark's evaluate_3mo_v2.py)
# ---------------------------------------------------------------------------
def hour_of_week(n):
    """Stable 168-cell hour-of-week bucket for each of n 5-min packets."""
    idx = np.arange(n)
    hod = (idx % ROWS_PER_DAY) // 12
    dow = (idx // ROWS_PER_DAY) % 7
    return (dow * 24 + hod).astype(int)


def profile_deviation(x, how, n_train):
    """Hour-of-week profile deviation on the seasonally detrended signal —
    the signal that turns slow drift into 'doesn't match how this fan behaves
    at this hour-of-week'."""
    xv = np.asarray(x, dtype=float)
    n = len(xv)
    idx = np.arange(n)
    day_idx = idx // ROWS_PER_DAY
    n_days = int(day_idx.max()) + 1
    day_med = np.array([np.median(xv[day_idx == d]) for d in range(n_days)])
    day_trend = (pd.Series(day_med).rolling(21, min_periods=7, center=True)
                 .median().bfill().ffill().values)
    trend = np.interp(idx, (np.arange(n_days) + 0.5) * ROWS_PER_DAY, day_trend)
    xd = xv - trend

    cell_mean = np.zeros(HOURS_PER_WEEK)
    cell_std = np.zeros(HOURS_PER_WEEK)
    train_how = how[:n_train]
    for c in range(HOURS_PER_WEEK):
        vals = xd[:n_train][train_how == c]
        if len(vals) >= 3:
            cell_mean[c] = np.median(vals)
            cell_std[c] = 1.4826 * np.median(np.abs(vals - cell_mean[c])) + 1e-6
        else:
            cell_mean[c] = np.median(xd[:n_train])
            cell_std[c] = np.std(xd[:n_train]) + 1e-6
    return (xd - cell_mean[how]) / cell_std[how]


def anchor_deviation(x, how, n_train):
    """Frozen-anchor deviation — baseline and spread frozen from the clean
    training span so a sustained step/offset stays large instead of being
    absorbed as the 'new normal'."""
    xv = np.asarray(x, dtype=float)
    n = len(xv)
    idx = np.arange(n)
    di = idx // ROWS_PER_DAY
    nd = int(di.max()) + 1
    ntr_d = int((n_train / n) * nd)
    dm = np.array([np.median(xv[di == d]) for d in range(nd)])
    A = np.vstack([np.arange(ntr_d), np.ones(ntr_d)]).T
    sl, ic = np.linalg.lstsq(A, dm[:ntr_d], rcond=None)[0]
    season_day = sl * np.arange(nd) + ic
    season_day[ntr_d:] = season_day[ntr_d - 1]      # flat hold over fault period
    season = np.interp(idx, (np.arange(nd) + 0.5) * ROWS_PER_DAY, season_day)
    resid = xv - season
    cm = np.zeros(HOURS_PER_WEEK)
    th = how[:n_train]
    for c in range(HOURS_PER_WEEK):
        v = resid[:n_train][th == c]
        cm[c] = np.median(v) if len(v) >= 3 else np.median(resid[:n_train])
    tr_resid = resid[:n_train] - cm[how[:n_train]]
    spread = 1.4826 * np.median(np.abs(tr_resid - np.median(tr_resid))) + 1e-6
    return (resid - cm[how]) / spread


def channel_signals(x, how, cfg=CFG):
    """Per-channel detection. Returns the persistence-filtered flags plus the
    smoothed robust-z traces of all three signals (kept for attribution)."""
    from sklearn.ensemble import IsolationForest
    from sklearn.preprocessing import StandardScaler

    n = len(x)
    n_train = int(n * cfg["train_frac"])

    dev = profile_deviation(x, how, n_train)
    dev_s = pd.Series(dev).rolling(cfg["smooth"], min_periods=1,
                                   center=True).median().values
    tr = dev_s[:n_train]
    tr_med = np.median(tr)
    tr_mad = 1.4826 * np.median(np.abs(tr - tr_med)) + 1e-6
    prof_z = (dev_s - tr_med) / tr_mad
    prof_flag = (np.abs(prof_z) > cfg["k"]).astype(np.int8)

    feat = np.column_stack([
        dev_s,
        pd.Series(np.asarray(x, dtype=float)).diff().fillna(0).values,
        pd.Series(np.abs(dev_s)).rolling(12, min_periods=1).mean().values,
    ])
    Xs = StandardScaler().fit_transform(feat)
    iso = IsolationForest(n_estimators=cfg["n_estimators"],
                          contamination=cfg["contamination"],
                          random_state=cfg["random_state"],
                          n_jobs=int(os.environ.get("DHWANI_IFOREST_JOBS", "1")))
    iso.fit(Xs[:n_train])
    sc = iso.decision_function(Xs)
    tr_sc = sc[:n_train]
    thr = (np.median(tr_sc) - cfg["k"] *
           (1.4826 * np.median(np.abs(tr_sc - np.median(tr_sc))) + 1e-6))
    if_flag = (sc < thr).astype(np.int8)

    adev = anchor_deviation(x, how, n_train)
    adev_s = pd.Series(adev).rolling(cfg["smooth"], min_periods=1,
                                     center=True).median().values
    a_tr = adev_s[:n_train]
    a_med = np.median(a_tr)
    a_mad = 1.4826 * np.median(np.abs(a_tr - a_med)) + 1e-6
    anchor_z = (adev_s - a_med) / a_mad
    anchor_flag = (np.abs(anchor_z) > cfg["k"]).astype(np.int8)

    raw = (prof_flag | if_flag | anchor_flag).astype(np.int8)
    mp = cfg["min_persist"]
    if mp > 1:
        s = pd.Series(raw)
        runlen = s.groupby((s != s.shift()).cumsum()).transform("size")
        raw = ((raw == 1) & (runlen >= mp)).astype(np.int8).values
    return {"flags": raw, "prof_z": prof_z.astype(np.float32),
            "anchor_z": anchor_z.astype(np.float32), "if_flag": if_flag,
            "anchor_dev": adev.astype(np.float32)}


def spike_signals(df, train_frac=CFG["train_frac"]):
    """Cross-channel spike detector (no persistence — that's the point).
    A packet is a spike when >=2 channels are simultaneously extreme vs a
    1-hour local median. Returns per-packet flags + event count."""
    n = len(df)
    n_train = int(n * train_frac)
    zmat = np.zeros((n, len(CHANNELS)))
    for j, c in enumerate(CHANNELS):
        x = df[c].astype(float)
        resid = (x - x.rolling(12, min_periods=1, center=True).median()).values
        tr = resid[:n_train]
        mad = 1.4826 * np.median(np.abs(tr - np.median(tr))) + 1e-9
        zmat[:, j] = np.abs(resid - np.median(tr)) / mad
    pk = ((zmat > SPIKE_Z).sum(axis=1) >= SPIKE_MIN_CH).astype(np.int8)
    s = pd.Series(pk)
    grp = (s != s.shift()).cumsum()
    firsts = s.groupby(grp).first()
    events = int((firsts == 1).sum()) if pk.sum() else 0
    return pk, events


# ---------------------------------------------------------------------------
# Fault-type inference from detector evidence (channel pattern -> likely cause)
# ---------------------------------------------------------------------------
def infer_fault_type(faulted, spike_events):
    f = set(faulted)
    if spike_events > SPIKE_CUTOFF and len(f) <= 1:
        return ("intermittent_stall",
                "sparse multi-channel dropouts — power dips with vibration/sound "
                "spikes lasting 1-3 packets, the stall signature")
    if not f:
        return ("none", "no channel exceeds its healthy-fleet cutoff")
    if len(f) >= 3:
        return ("bearing_wear / cascading degradation",
                "correlated creep across most channels — the classic gradual "
                "mechanical degradation pattern")
    if f == {"temp_c"}:
        return ("overheat / temp sensor fault",
                "temperature departs from its profile while power stays "
                "coupled to load — cooling failure or a miscalibrating sensor")
    if f == {"power_w"}:
        return ("efficiency loss / electrical fault",
                "power draw creeps or turns erratic for the same load while "
                "mechanical channels stay quiet")
    if "accel_rms_g" in f and "sound_dba" in f:
        return ("rotor imbalance / mechanical wear",
                "vibration and sound rise together — a rotating-assembly "
                "mechanical signature")
    if "power_w" in f and "sound_dba" in f:
        return ("electrical fault",
                "erratic power with an acoustic hum while vibration stays "
                "normal — an electrical signature")
    return ("mechanical degradation",
            "channels " + ", ".join(sorted(CHANNEL_LABEL[c] for c in f)) +
            " exceed their healthy-fleet cutoffs")


# ---------------------------------------------------------------------------
# Full per-fan analysis
# ---------------------------------------------------------------------------
def _analyze_uncached(path: Path) -> dict:
    df = pd.read_csv(path)
    n = len(df)
    how = hour_of_week(n)
    n_train = int(n * CFG["train_frac"])

    sig = {c: channel_signals(df[c], how) for c in CHANNELS}
    rates = {c: float(sig[c]["flags"].mean()) for c in CHANNELS}
    faulted = [c for c in CHANNELS if rates[c] > CHANNEL_CUTOFFS[c]]
    spike_pk, spike_events = spike_signals(df)
    verdict = ("ANOMALOUS" if (faulted or spike_events > SPIKE_CUTOFF)
               else "HEALTHY")

    # daily health index (frozen-anchor |z| daily mean, log1p) + alerts
    di = np.arange(n) // ROWS_PER_DAY
    nd = int(di.max()) + 1
    Hd = np.zeros((nd, len(CHANNELS)), np.float32)
    for j, c in enumerate(CHANNELS):
        z = np.abs(sig[c]["anchor_dev"])
        Hd[:, j] = np.log1p(np.array([z[di == d].mean() for d in range(nd)]))
    daily_alert = (Hd > ALERT_THR).any(axis=1)
    first_alert = int(np.argmax(daily_alert)) if daily_alert.any() else None

    # LSTM prognosis: forecast 14 days, project the threshold crossing
    forecast = lstm_forecast(Hd[-SEQ:], FORECAST_DAYS)
    pc = (forecast > ALERT_THR).any(axis=1)
    if daily_alert[-3:].any():
        days_to, maint = 0, "NOW (currently alerting)"
    elif pc.any():
        days_to = int(np.argmax(pc)) + 1
        maint = f"in ~{days_to} days (forecast crossing)"
    else:
        days_to, maint = None, "not within 14-day horizon"

    fault_code, fault_reason = infer_fault_type(faulted, spike_events)

    # per-packet score + attribution for the live streaming view:
    # channel z = max(|profile z|, |anchor z|); packet score squashes the max
    # channel z so 0.5 sits exactly at the detector's k=4 flag threshold
    zs = np.stack([np.maximum(np.abs(sig[c]["prof_z"]),
                              np.abs(sig[c]["anchor_z"]))
                   for c in CHANNELS], axis=1).astype(np.float32)
    packet_score = (1.0 / (1.0 + np.exp(-(zs.max(axis=1) - CFG["k"])))
                    ).astype(np.float32)
    flags_any = np.zeros(n, np.int8)
    for c in CHANNELS:
        flags_any |= sig[c]["flags"]

    report = {
        "file": path.name,
        "verdict": verdict,
        "faulted_channels": faulted,
        "faulted_channel_labels": [CHANNEL_LABEL[c] for c in faulted],
        "fault_code": fault_code,
        "fault_reason": fault_reason,
        "spike_events": spike_events,
        "spike_cutoff": SPIKE_CUTOFF,
        "channel_flag_rates": {c: round(rates[c], 4) for c in CHANNELS},
        "channel_cutoffs": {c: round(CHANNEL_CUTOFFS[c], 4) for c in CHANNELS},
        "first_alert_day": first_alert,
        "days_of_data": nd,
        "latest_health": {c: round(float(Hd[-1, j]), 3)
                          for j, c in enumerate(CHANNELS)},
        "alert_thresholds": {c: round(float(ALERT_THR[j]), 3)
                             for j, c in enumerate(CHANNELS)},
        "maintenance": maint,
        "days_to_maintenance": days_to,
        "daily_health": np.round(Hd, 3).tolist(),
        "daily_alert": daily_alert.astype(int).tolist(),
        "forecast_health": np.round(forecast, 3).tolist(),
        "detector": "per-channel profile+IF+frozen-anchor (healthy-max cutoffs) + spike",
    }
    arrays = {
        "channel_z": zs,               # (n, 4) per-packet per-channel robust z
        "packet_score": packet_score,  # (n,) 0..1, 0.5 == flag threshold
        "flags_any": flags_any,        # (n,) persistence-filtered channel OR
        "channel_flags": np.stack([sig[c]["flags"] for c in CHANNELS],
                                  axis=1),  # (n, 4) per-channel flags
        "spike": spike_pk,             # (n,) cross-channel spike flags
    }
    return report, arrays


def _cache_paths(path: Path):
    _CACHE_DIR.mkdir(exist_ok=True)
    stem = path.name
    return _CACHE_DIR / f"{stem}.json", _CACHE_DIR / f"{stem}.npz"


def analyze(path) -> dict:
    """Analyze one fan CSV (cached by mtime). Returns the report dict."""
    path = Path(path)
    mtime = path.stat().st_mtime
    with _lock:
        hit = _mem_cache.get(str(path))
        if hit and hit["mtime"] == mtime:
            return hit["report"]
    jpath, npath = _cache_paths(path)
    if jpath.exists():
        try:
            cached = json.loads(jpath.read_text())
            if cached.get("_mtime") == mtime:
                with _lock:
                    _mem_cache[str(path)] = {"mtime": mtime,
                                             "report": cached["report"]}
                return cached["report"]
        except Exception:
            pass
    report, arrays = _analyze_uncached(path)
    jpath.write_text(json.dumps({"_mtime": mtime, "report": report}))
    np.savez_compressed(npath, **arrays)
    with _lock:
        _mem_cache[str(path)] = {"mtime": mtime, "report": report}
    return report


def packet_arrays(path) -> dict:
    """Per-packet arrays for the streaming view (analyze() must have run)."""
    path = Path(path)
    jpath, npath = _cache_paths(path)
    if not npath.exists():
        analyze(path)
    z = np.load(npath)
    return {k: z[k] for k in z.files}


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        r = analyze(p)
        print(f"\n{r['file']}: {r['verdict']}"
              + (f" ({', '.join(r['faulted_channel_labels'])})"
                 if r["faulted_channels"] else "")
              + f" | spikes={r['spike_events']} | {r['maintenance']}"
              + f" | fault: {r['fault_code']}")
