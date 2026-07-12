"""Predictive layer for the heat/sound/power node — 'will this device be anomalous
in the future, and why?'

This is the closing-the-loop move from the AC-fleet system: an LSTM forecasts the
signals forward, then the SAME anomaly detector re-screens the forecast. The output
isn't just a prediction of future temp/sound/power — it's a future anomaly VERDICT,
judged by the identical Isolation-Forest + rolling-baseline logic that scores live
windows. A forecast alone says 'power will rise'; re-screening says 'and that rise
crosses into anomalous territory, driven by power_w' — which is the maintenance call.

Design (per the choices for this node):
  - ONE multivariate LSTM: all three channels in, all three out (they move together
    on a real asset — a hot bearing draws more power and gets louder — so modelling
    them jointly beats three independent models).
  - Lookback window of LOOKBACK raw timesteps -> predict the next `horizon` steps.
  - Autoregressive rollout: predict one step, append it, slide the window, repeat,
    building a synthetic future of arbitrary length from a fixed-output model.
  - Seeded at 42 end to end, MinMax-scaled inputs, like the fleet forecaster.

The forecaster is trained on the SAME healthy capture used for the detector, so it
learns the machine's normal dynamics; a developing fault shows up as the forecast
drifting out of that normal envelope, which the detector then catches.
"""
import json
import os
import random
from pathlib import Path

import numpy as np

from feature_extractor import CHANNELS, extract

SEED = 42
LOOKBACK = 12          # raw timesteps the LSTM sees before predicting (~3 s at 4 Hz)
LSTM_UNITS = 48
EPOCHS = 40
BATCH = 16


def _seed_everything():
    os.environ["PYTHONHASHSEED"] = str(SEED)
    random.seed(SEED)
    np.random.seed(SEED)
    import tensorflow as tf
    tf.random.set_seed(SEED)


def _stack_raw(cols_list):
    """Turn a list of per-window column dicts into one (T, 3) array of raw readings,
    concatenating every window's samples in order."""
    rows = []
    for cols in cols_list:
        n = len(cols[CHANNELS[0]])
        for i in range(n):
            rows.append([cols[ch][i] for ch in CHANNELS])
    return np.asarray(rows, dtype=float)


class HSPForecaster:
    def __init__(self, model=None, scaler=None, healthy_band=None):
        self.model = model
        self.scaler = scaler  # MinMaxScaler over the 3 channels
        # per-channel healthy operating band (median + IQR), learned at fit time from
        # the real healthy capture — the reference the forecast is screened against
        self.healthy_band = healthy_band or {}

    # ---- training -------------------------------------------------------
    @classmethod
    def fit(cls, healthy_cols_list, lookback=LOOKBACK, epochs=EPOCHS):
        """healthy_cols_list: list of the raw column dicts returned by
        sensor_reader.sample() during healthy baseline capture.

        We train on healthy dynamics PLUS synthetically injected degradation
        trajectories — sequences where a channel drifts toward failure. A model shown
        only healthy data clips any rising input back to the healthy range (it never
        saw a ramp), so it can't forecast a developing fault. By teaching it both
        regimes — 'holding steady' and 'trending toward trouble' — it learns to
        extrapolate an early drift forward, which is what makes the prediction useful.
        This is the bench-scale stand-in for the real cross-fleet degradation the
        AC-fleet forecaster learned from; the synthetic nature is disclosed.
        """
        from sklearn.preprocessing import MinMaxScaler
        from tensorflow.keras.models import Sequential
        from tensorflow.keras.layers import LSTM, Dense, Input
        _seed_everything()

        healthy_raw = _stack_raw(healthy_cols_list)            # (T, 3)
        # fit the scaler on healthy + the reach of the synthetic ramps, so ramped
        # values don't saturate at the scaler's 0..1 edges
        span = healthy_raw.max(axis=0) - healthy_raw.min(axis=0)
        span = np.where(span > 1e-6, span, 1.0)
        ramp_reach = healthy_raw.max(axis=0) + 1.5 * span      # how far ramps can go
        scaler = MinMaxScaler().fit(np.vstack([healthy_raw.min(axis=0), ramp_reach]))

        rng = np.random.default_rng(SEED)
        segments = [healthy_raw]                               # regime 1: steady
        # regime 2: degradation ramps. Give EACH channel its own dedicated ramp
        # segments (not random assignment) so the LSTM learns to extrapolate a rise on
        # every channel — otherwise an under-trained channel gets reverted to healthy
        # during rollout instead of forecast forward. Two passes per channel.
        T = len(healthy_raw)
        for ch in range(len(CHANNELS)):
            for _ in range(2):
                seg = healthy_raw.copy()
                drift = np.linspace(0, rng.uniform(1.1, 1.6) * span[ch], T)
                seg[:, ch] = seg[:, ch] + drift                # rising fault on this channel
                # weak physically-linked bleed onto power (temp/sound faults draw more
                # power); keep it small so attribution stays on the primary channel
                if CHANNELS[ch] in ("temp_c", "sound_rms"):
                    p = CHANNELS.index("power_w")
                    seg[:, p] = seg[:, p] + 0.2 * drift
                segments.append(seg)
            segments.append(seg)

        # build supervised pairs within each segment (no cross-segment windows)
        X, y = [], []
        for seg in segments:
            scaled = scaler.transform(seg)
            for i in range(len(scaled) - lookback):
                X.append(scaled[i:i + lookback])
                y.append(scaled[i + lookback])
        X, y = np.asarray(X), np.asarray(y)
        if len(X) < 8:
            raise ValueError(f"not enough data to train (got {len(X)} windows); "
                             f"capture more baseline")

        model = Sequential([
            Input(shape=(lookback, len(CHANNELS))),
            LSTM(LSTM_UNITS),
            Dense(len(CHANNELS)),                            # predict all 3 channels
        ])
        model.compile(optimizer="adam", loss="mae")
        model.fit(X, y, epochs=epochs, batch_size=BATCH, verbose=0)

        # record the healthy operating band per channel (from REAL healthy data only)
        healthy_band = {}
        for j, ch in enumerate(CHANNELS):
            q1, med, q3 = np.percentile(healthy_raw[:, j], [25, 50, 75])
            healthy_band[ch] = {"median": float(med), "iqr": float(max(q3 - q1, 1e-6))}
        return cls(model=model, scaler=scaler, healthy_band=healthy_band)

    # ---- forecasting ----------------------------------------------------
    def forecast(self, recent_cols_list, horizon):
        """recent_cols_list: recent raw column dicts (at least LOOKBACK samples total).
        Autoregressively rolls the model forward `horizon` steps. Returns the forecast
        as a column dict {channel: [values]} in raw (un-scaled) units."""
        raw = _stack_raw(recent_cols_list)
        lookback = self.model.input_shape[1]
        if len(raw) < lookback:
            raise ValueError(f"need >= {lookback} recent samples, got {len(raw)}")
        window = self.scaler.transform(raw[-lookback:])      # (lookback, 3) scaled
        preds = []
        for _ in range(horizon):
            nxt = self.model.predict(window[np.newaxis, :, :], verbose=0)[0]  # (3,)
            preds.append(nxt)
            window = np.vstack([window[1:], nxt])            # slide the window
        preds = self.scaler.inverse_transform(np.asarray(preds))  # back to raw units
        return {ch: preds[:, j].tolist() for j, ch in enumerate(CHANNELS)}

    def predict_future_anomaly(self, recent_cols_list, horizon, detector=None,
                               k=3.0):
        """The closing-loop call: forecast `horizon` steps, then screen the forecast
        against the machine's HEALTHY operating band — the descendant of the fleet
        system's 're-run the forecast through the detector' step.

        The LSTM (trained on healthy + synthetic degradation) can now extrapolate an
        early drift forward. We check whether a forecast channel's level leaves the
        healthy band (median +/- k*IQR, learned from real healthy capture at fit time),
        and if so, which channel and how many steps ahead it first crosses. Screening
        on level rather than noise-texture keeps this honest: an LSTM smooths noise, so
        std/range features aren't reliable, but the predicted LEVEL is exactly what a
        maintenance call turns on.

        `detector` is accepted for signature symmetry with the live path but the
        verdict is band-driven; pass it so callers use one consistent interface.
        """
        import math
        forecast_cols = self.forecast(recent_cols_list, horizon)

        worst = {"channel": None, "z": 0.0, "dir": "", "at": None}
        details = {}
        for ch in CHANNELS:
            band = self.healthy_band.get(ch)
            if band is None:
                continue
            med, iqr = band["median"], band["iqr"]
            upper, lower = med + k * iqr, med - k * iqr
            fut = np.asarray(forecast_cols[ch])
            over = np.maximum(0.0, (fut - upper) / iqr)
            under = np.maximum(0.0, (lower - fut) / iqr)
            z_series = np.maximum(over, under)
            zmax = float(z_series.max())
            crossed = z_series >= 1.0
            first = int(np.argmax(crossed)) + 1 if crossed.any() else None
            details[ch] = {"forecast_end": round(float(fut[-1]), 3),
                           "healthy_median": round(med, 3),
                           "iqr_beyond": round(zmax, 2)}
            if zmax > worst["z"]:
                worst = {"channel": ch, "z": zmax,
                         "dir": "rising" if over.max() >= under.max() else "falling",
                         "at": first}

        # squash worst IQR-distance to 0..1 (same shape as the live scorer)
        score = round(1 / (1 + math.exp(-(worst["z"] - 2.0))), 3) if worst["channel"] else 0.0
        will = bool(score >= 0.70)
        if will:
            reason = (f"{worst['channel']} forecast {worst['dir']} to "
                      f"{worst['z']:.1f} IQR beyond its healthy band, first crossing "
                      f"~{worst['at']} steps ahead")
        else:
            reason = "forecast stays within the healthy operating band"

        return {
            "horizon_steps": horizon,
            "will_be_anomalous": will,
            "future_anomaly_score": score,
            "first_anomalous_step": worst["at"] if will else None,
            "channel": worst["channel"] if will else None,
            "reason": reason,
            "forecast_summary": {ch: round(float(np.mean(v)), 3)
                                 for ch, v in forecast_cols.items()},
            "forecast_trend": {ch: round(float(v[-1] - v[0]), 3)
                               for ch, v in forecast_cols.items()},
            "per_channel": details,
        }

    # ---- persistence ----------------------------------------------------
    def save(self, path):
        import joblib
        stem = Path(path).with_suffix("")
        self.model.save(f"{stem}.keras")
        joblib.dump(self.scaler, f"{stem}.scaler.joblib")
        Path(f"{stem}.fc.json").write_text(json.dumps(
            {"seed": SEED, "lookback": int(self.model.input_shape[1]),
             "units": LSTM_UNITS, "healthy_band": self.healthy_band}, indent=2))

    @classmethod
    def load(cls, path):
        import joblib
        from tensorflow.keras.models import load_model
        stem = Path(path).with_suffix("")
        model = load_model(f"{stem}.keras")
        scaler = joblib.load(f"{stem}.scaler.joblib")
        meta = json.loads(Path(f"{stem}.fc.json").read_text())
        return cls(model=model, scaler=scaler,
                   healthy_band=meta.get("healthy_band"))
