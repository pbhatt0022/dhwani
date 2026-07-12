"""Vibration anomaly detection for the accelerometer node.

Two detectors, combined — the same philosophy as the heat/sound/power node in
device_playground:

  1. IsolationForest (IsoDetector) — unsupervised primary scorer. Fits on healthy
     feature windows only and flags anything that sits apart, regardless of failure
     shape. Needs scikit-learn; when it isn't installed the node degrades to the
     z-score baseline alone, so the pipeline never breaks on a bare install.
  2. Z-score Baseline — per-feature z against the stored healthy stats. Robust,
     explainable, trainable in 30 seconds at the bench, and it names WHICH feature
     moved, which the forest score alone can't.

Final anomaly_score = max(iso, z-score): either detector firing raises suspicion,
and the z-score supplies the human-readable reason. Seeded at 42 like the fleet models."""
import json
import math
from pathlib import Path

KEYS = ("rms", "peak_to_peak", "spectral_entropy")
WEIGHTS = {"rms": 0.45, "peak_to_peak": 0.35, "spectral_entropy": 0.20}
Z_SIGMOID_CENTER = 3.0  # weighted z of 3 sigma maps to score 0.5

# feature vector for the Isolation Forest — richer than KEYS so the forest can
# catch shapes the weighted z-score wasn't tuned for (e.g. crest-factor spikes)
VECTOR_KEYS = ("rms", "peak_to_peak", "std", "crest_factor",
               "dominant_frequency_hz", "spectral_entropy")
SEED = 42
CONTAMINATION = 0.02
N_ESTIMATORS = 200


class Baseline:
    def __init__(self, stats):
        self.stats = stats

    @classmethod
    def fit(cls, feature_windows):
        stats = {}
        for k in KEYS:
            vals = [w[k] for w in feature_windows]
            mean = sum(vals) / len(vals)
            var = sum((v - mean) ** 2 for v in vals) / len(vals)
            stats[k] = {"mean": mean, "std": max(math.sqrt(var), 1e-6)}
        return cls(stats)

    def save(self, path):
        Path(path).write_text(json.dumps(self.stats, indent=2))

    @classmethod
    def load(cls, path):
        return cls(json.loads(Path(path).read_text()))

    def score(self, features):
        """Returns (anomaly_score 0..1, human-readable reason, per-feature z-scores)."""
        z = {k: abs(features[k] - s["mean"]) / s["std"] for k, s in self.stats.items()}
        weighted = sum(WEIGHTS[k] * z[k] for k in KEYS)
        score = 1 / (1 + math.exp(-min(50.0, weighted - Z_SIGMOID_CENTER)))
        worst = max(z, key=z.get)
        reason = f"{worst} {z[worst]:.1f} sigma from healthy baseline"
        return round(score, 3), reason, {k: round(v, 2) for k, v in z.items()}


class IsoDetector:
    """Isolation Forest over vibration feature windows, fused with the z-score
    Baseline: score = max(iso_prob, z_score). Same calibration approach as the
    heat/sound/power node — healthy score_samples distribution recorded at fit
    time, new points expressed as 'how far below healthy'."""

    def __init__(self, iso=None, scaler=None, baseline=None, calib=None):
        self.iso = iso
        self.scaler = scaler
        self.baseline = baseline
        self.calib = calib or {"mean": 0.0, "std": 1.0}

    @staticmethod
    def _vector(features):
        return [float(features[k]) for k in VECTOR_KEYS]

    @classmethod
    def fit(cls, feature_windows):
        """Unsupervised: healthy windows only, no fault class, no labels."""
        import numpy as np
        from sklearn.ensemble import IsolationForest
        from sklearn.preprocessing import StandardScaler
        np.random.seed(SEED)
        X = np.array([cls._vector(w) for w in feature_windows], dtype=float)
        scaler = StandardScaler().fit(X)
        iso = IsolationForest(n_estimators=N_ESTIMATORS, contamination=CONTAMINATION,
                              random_state=SEED, n_jobs=-1).fit(scaler.transform(X))
        healthy = iso.score_samples(scaler.transform(X))
        calib = {"mean": float(healthy.mean()), "std": float(healthy.std() + 1e-6)}
        return cls(iso=iso, scaler=scaler, baseline=Baseline.fit(feature_windows),
                   calib=calib)

    def _iso_anomaly_prob(self, features):
        import numpy as np
        vec = np.array(self._vector(features), dtype=float).reshape(1, -1)
        raw = float(self.iso.score_samples(self.scaler.transform(vec))[0])
        deviation = (self.calib["mean"] - raw) / self.calib["std"]  # >0 = anomalous
        # centre 2.5 (vs the playground's 1.2): vibration windows are noisier per
        # window, and real faults sit at deviation >4, so this kills single-window
        # false positives without touching sensitivity to sustained faults
        return 1 / (1 + math.exp(-1.6 * (deviation - 2.5)))

    def score(self, features):
        """Returns (anomaly_score 0..1, reason, detail dict) — same contract as
        Baseline.score so publish_event can use either interchangeably."""
        z_score, z_reason, z_detail = self.baseline.score(features)
        iso_prob = self._iso_anomaly_prob(features)
        score = max(iso_prob, z_score)
        if z_score >= 0.5:
            reason = z_reason  # the baseline names the feature that moved
        elif iso_prob >= 0.5:
            reason = f"isolation forest flags outlier vibration profile (score={iso_prob:.2f})"
        else:
            reason = "within healthy baseline"
        detail = {"iso_prob": round(iso_prob, 3), "zscore": z_score, "z": z_detail}
        return round(score, 3), reason, detail

    def save(self, path):
        import joblib
        stem = Path(path).with_suffix("")
        joblib.dump({"iso": self.iso, "scaler": self.scaler}, f"{stem}.iso.joblib")
        Path(f"{stem}.json").write_text(json.dumps(
            {"calib": self.calib, "baseline": self.baseline.stats,
             "seed": SEED, "contamination": CONTAMINATION}, indent=2))

    @classmethod
    def load(cls, path):
        import joblib
        stem = Path(path).with_suffix("")
        bundle = joblib.load(f"{stem}.iso.joblib")
        meta = json.loads(Path(f"{stem}.json").read_text())
        return cls(iso=bundle["iso"], scaler=bundle["scaler"],
                   baseline=Baseline(meta["baseline"]), calib=meta.get("calib"))
