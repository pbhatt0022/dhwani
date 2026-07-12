"""Per-channel windowed features for the heat/sound/power node.

The vibration node does spectral features (FFT, entropy) because vibration is a
fast waveform. Heat/sound/power are slow scalar streams, so the right features
are the ones the AC-fleet forecaster leaned on: rolling mean and rolling std per
channel, plus slope (is it trending up within the window?) and range. These are
exactly what a Random Forest can separate 'healthy' from 'drifting' on, and they
stay human-readable so the fusion explanation can name the offending channel.
"""
import numpy as np

CHANNELS = ("temp_c", "sound_rms", "power_w")


def _channel_features(x):
    x = np.asarray(x, dtype=float)
    n = len(x)
    mean = float(x.mean())
    std = float(x.std())
    # slope over the window (per-sample), via least-squares on an index axis —
    # a positive slope on temp/power is the early-warning signal for degradation
    if n > 1:
        idx = np.arange(n)
        slope = float(np.polyfit(idx, x, 1)[0])
    else:
        slope = 0.0
    return {
        "mean": round(mean, 4),
        "std": round(std, 4),
        "slope": round(slope, 5),
        "range": round(float(np.ptp(x)), 4),
    }


def extract(cols, rate_hz=None):
    """cols: dict channel -> list of readings (from sensor_reader.sample()).
    Returns a flat feature dict, e.g. {'temp_c_mean':.., 'temp_c_std':.., ...}."""
    feats = {}
    for ch in CHANNELS:
        for k, v in _channel_features(cols[ch]).items():
            feats[f"{ch}_{k}"] = v
    return feats


FEATURE_ORDER = [f"{ch}_{k}" for ch in CHANNELS
                 for k in ("mean", "std", "slope", "range")]


def to_vector(features):
    """Flatten a feature dict into the fixed-order numeric vector the RF expects."""
    return [features[k] for k in FEATURE_ORDER]
