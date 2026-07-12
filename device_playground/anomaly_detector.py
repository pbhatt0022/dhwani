"""Anomaly detection for the heat/sound/power node.

Two detectors, combined — the same philosophy as the AC-fleet predictive-maintenance
system: an unsupervised outlier detector plus a self-referential rolling baseline.

  1. IsolationForest — the primary scorer. UNSUPERVISED: it learns only what healthy
     looks like from the baseline-capture windows and flags anything that sits apart,
     regardless of failure shape. No labels, no synthetic fault class, no assumption
     about HOW the machine will fail — which is the whole point of anomaly detection
     and exactly why the fleet system used Isolation Forest (0.94 F1 across 538 units
     with no failure labels). We convert its raw path-length score into P(anomaly).

  2. Rolling-mean baseline — each channel judged against its OWN recent median and
     IQR over the last ROLLING_WINDOW windows, so the bar is self-set per machine,
     not borrowed. The direct descendant of 'a day only flags if it beats the
     device's own historical median' from the fleet work. It also names WHICH channel
     moved, which the Isolation Forest score alone can't.

Final anomaly_score = max(iso_score, baseline_score): either detector firing raises
suspicion, and the rolling baseline supplies the human-readable reason. Seeded at 42
end to end, like the fleet models.
"""
import json
import math
from collections import deque
from pathlib import Path

import numpy as np

from feature_extractor import FEATURE_ORDER, to_vector, CHANNELS

SEED = 42

# IsolationForest expects a rough fraction of outliers in the FITTING data. Baseline
# capture is genuinely healthy, so this is small — it mainly calibrates the internal
# decision boundary; scoring below is threshold-free (we use the raw score).
CONTAMINATION = 0.02
N_ESTIMATORS = 200
ROLLING_WINDOW = 30          # windows of history for the self-baseline (cf. 30-day)
BASELINE_K = 1.5             # IQR multiplier: how far past the box counts as drift


class RollingBaseline:
    """Per-channel self-referential baseline over the last ROLLING_WINDOW windows.
    Judges each channel's mean against its own median +/- k*IQR — a window only flags
    if it beats the channel's own history, not a global bar."""

    def __init__(self, window=ROLLING_WINDOW, k=BASELINE_K):
        self.k = k
        self.hist = {ch: deque(maxlen=window) for ch in CHANNELS}

    def update_and_score(self, features):
        worst_ch, worst_z = None, 0.0
        for ch in CHANNELS:
            val = features[f"{ch}_mean"]
            h = self.hist[ch]
            if len(h) >= 12:  # need enough history before we trust the box (cuts cold-start FPs)
                arr = np.array(h)
                q1, med, q3 = np.percentile(arr, [25, 50, 75])
                iqr = max(q3 - q1, 1e-6)
                # signed distance past the upper/lower fence, in IQR units
                if val > med:
                    z = (val - (q3 + self.k * iqr)) / iqr
                else:
                    z = ((q1 - self.k * iqr) - val) / iqr
                z = max(0.0, z)
                if z > worst_z:
                    worst_z, worst_ch = z, ch
            h.append(val)
        # squash IQR-distance to 0..1; ~2 IQR past the fence -> ~0.5
        score = 1 / (1 + math.exp(-(worst_z - 2.0))) if worst_ch else 0.0
        reason = (f"{worst_ch} {worst_z:.1f} IQR beyond its own rolling baseline"
                  if worst_ch else "all channels within rolling baseline")
        return round(score, 3), reason, worst_ch


class PlaygroundDetector:
    def __init__(self, iso=None, scaler=None, baseline=None, calib=None):
        self.iso = iso
        self.scaler = scaler
        self.baseline = baseline or RollingBaseline()
        # calibration for turning raw isolation scores into 0..1 (mean/std of
        # healthy scores, learned at fit time)
        self.calib = calib or {"mean": 0.0, "std": 1.0}

    # ---- training -------------------------------------------------------
    @classmethod
    def fit(cls, healthy_windows):
        """healthy_windows: list of feature dicts captured while the machine is OK.
        Unsupervised — we fit Isolation Forest on healthy data only, no fault class."""
        from sklearn.ensemble import IsolationForest
        from sklearn.preprocessing import StandardScaler
        np.random.seed(SEED)

        X = np.array([to_vector(w) for w in healthy_windows], dtype=float)
        scaler = StandardScaler().fit(X)  # channels are on different scales (deg C vs W)
        Xs = scaler.transform(X)

        iso = IsolationForest(n_estimators=N_ESTIMATORS, contamination=CONTAMINATION,
                              random_state=SEED, n_jobs=-1)
        iso.fit(Xs)

        # calibrate: score_samples returns higher = more normal. Record the healthy
        # distribution so we can express new points as "how far below healthy".
        healthy_scores = iso.score_samples(Xs)
        calib = {"mean": float(healthy_scores.mean()),
                 "std": float(healthy_scores.std() + 1e-6)}
        return cls(iso=iso, scaler=scaler, calib=calib)

    # ---- scoring --------------------------------------------------------
    def _iso_anomaly_prob(self, features):
        if self.iso is None:
            return 0.0
        vec = np.array(to_vector(features), dtype=float).reshape(1, -1)
        vec = self.scaler.transform(vec)
        # score_samples: higher = more normal. Standardise against the healthy
        # distribution; a point well BELOW the healthy mean is anomalous.
        raw = float(self.iso.score_samples(vec)[0])
        deviation = (self.calib["mean"] - raw) / self.calib["std"]  # >0 = more anomalous
        # squash to 0..1. Empirically, healthy windows sit near deviation 0 and real
        # faults cluster around 1.5-2; centre the sigmoid at 1.2 with a gain so the
        # two separate cleanly (healthy -> <0.5, sustained fault -> >0.7).
        return 1 / (1 + math.exp(-1.6 * (deviation - 1.2)))

    def score(self, features):
        """Returns (anomaly_score 0..1, reason, detail dict)."""
        base_score, base_reason, worst_ch = self.baseline.update_and_score(features)
        iso_prob = self._iso_anomaly_prob(features)
        score = max(iso_prob, base_score)
        # prefer the baseline's channel-level reason when it fired; else Isolation-only
        if base_score >= 0.5 and worst_ch:
            reason = base_reason
        elif iso_prob >= 0.5:
            reason = f"isolation forest flags outlier profile (score={iso_prob:.2f})"
        else:
            reason = "within healthy profile"
        detail = {"iso_prob": round(iso_prob, 3), "baseline_score": base_score,
                  "channel": worst_ch}
        return round(score, 3), reason, detail

    # ---- persistence ----------------------------------------------------
    def save(self, path):
        """Persist the Isolation Forest + scaler (joblib) alongside a small JSON of
        calibration. The rolling baseline is stateful/online, rebuilt fresh on load."""
        import joblib
        stem = Path(path).with_suffix("")
        joblib.dump({"iso": self.iso, "scaler": self.scaler}, f"{stem}.iso.joblib")
        Path(f"{stem}.json").write_text(json.dumps(
            {"calib": self.calib, "seed": SEED, "contamination": CONTAMINATION}, indent=2))

    @classmethod
    def load(cls, path):
        import joblib
        stem = Path(path).with_suffix("")
        bundle = joblib.load(f"{stem}.iso.joblib")
        meta = json.loads(Path(f"{stem}.json").read_text())
        return cls(iso=bundle["iso"], scaler=bundle["scaler"],
                   calib=meta.get("calib"))
