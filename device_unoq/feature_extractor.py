"""Windowed vibration features (plan section 5.2)."""
import numpy as np


def extract(signal, rate_hz):
    x = np.asarray(signal, dtype=float)
    x = x - x.mean()  # remove gravity/DC offset
    rms = float(np.sqrt((x ** 2).mean()))
    spectrum = np.abs(np.fft.rfft(x)) ** 2
    freqs = np.fft.rfftfreq(len(x), 1.0 / rate_hz)
    spectrum[0] = 0.0
    total = spectrum.sum()
    if total > 1e-12:
        p = spectrum / total
        nz = p[p > 0]
        entropy = float(-(nz * np.log2(nz)).sum() / np.log2(len(p)))
        dominant = float(freqs[int(spectrum.argmax())])
    else:
        entropy = dominant = 0.0
    return {
        "rms": round(rms, 5),
        "peak_to_peak": round(float(np.ptp(x)), 5),
        "std": round(float(x.std()), 5),
        "crest_factor": round(float(np.abs(x).max() / rms), 3) if rms > 1e-9 else 0.0,
        "dominant_frequency_hz": round(dominant, 1),
        "spectral_entropy": round(entropy, 4),
    }
