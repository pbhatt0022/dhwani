"""Z-score anomaly detection against a stored healthy baseline (plan section 5).
Deliberately not a neural model: robust, explainable, trainable in 30 seconds at the bench."""
import json
import math
from pathlib import Path

KEYS = ("rms", "peak_to_peak", "spectral_entropy")
WEIGHTS = {"rms": 0.45, "peak_to_peak": 0.35, "spectral_entropy": 0.20}
Z_SIGMOID_CENTER = 3.0  # weighted z of 3 sigma maps to score 0.5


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
