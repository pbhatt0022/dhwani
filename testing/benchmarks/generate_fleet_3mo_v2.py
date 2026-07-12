"""
Dhwani — 3-MONTH Synthetic Fan Fleet Generator
================================================
Same fleet, same 4 channels, same fault taxonomy as the 1-week version — but now
each fan runs for ~13 weeks (91 days) of 5-minute packets, and for anomalous fans
the fault is confined to the FINAL ~2 weeks. The first ~11 weeks are clean.

Why: on 1 week of data, slow single-channel drifts (sensor_drift, efficiency_loss,
overheat) are indistinguishable from benign week-to-week weather/weekend variation
— every detector scored ~0% on them. With ~11 clean weeks the model learns the
fan's TRUE normal weekly rhythm (including seasonal drift and many weekends), so a
drift in the final weeks is a real, measurable departure from "normal for this
hour-of-week," not just ordinary variation. This is also what real predictive
maintenance actually has: months of baseline, not days.

Design:
  N_ROWS   = 12*24*91 = 26,208 packets/fan
  fault    = present only in the last FAULT_WEEKS (~2 weeks) for anomalous fans
  seasonal = a slow multi-week temperature/load trend layered on the daily cycle,
             so "normal" legitimately changes across the 13 weeks
  70/30 healthy/anomalous split, same regions/climates, seed 42.

Faults are the SAME injectors as before, but their windows are expressed relative
to the fault period (last 2 weeks) rather than the whole stream — so the healthy
majority of the record is genuinely clean and the fault is a late-onset event.
"""
import numpy as np
import pandas as pd
import os, json

RNG_GLOBAL_SEED = 42
PACKET_MIN = 5
DAYS = 91                         # ~13 weeks
FAULT_DAYS = 14                   # fault confined to final 2 weeks (anomalous fans)
N_ROWS = (60 // PACKET_MIN) * 24 * DAYS      # 26,208
ROWS_PER_DAY = (60 // PACKET_MIN) * 24        # 288
FAULT_START = N_ROWS - FAULT_DAYS * ROWS_PER_DAY  # index where fault period begins
N_FANS = 200
N_HEALTHY = 140
N_ANOM = 60

OUT_DIR = "/home/claude/dhwani_fleet_3mo_v2"
os.makedirs(OUT_DIR, exist_ok=True)

REGIONS = {
    "chennai_coastal":   dict(amb=31, amb_swing=4,  humidity=0.85, volt_noise=0.9, dust=0.6, duty="commercial", season=+3.0),
    "delhi_continental": dict(amb=28, amb_swing=11, humidity=0.45, volt_noise=1.4, dust=0.9, duty="commercial", season=+6.0),
    "bengaluru_plateau": dict(amb=24, amb_swing=7,  humidity=0.55, volt_noise=0.7, dust=0.4, duty="industrial", season=+2.0),
    "mumbai_humid":      dict(amb=30, amb_swing=3,  humidity=0.90, volt_noise=1.0, dust=0.5, duty="commercial", season=+2.5),
    "reykjavik_cold":    dict(amb=8,  amb_swing=5,  humidity=0.70, volt_noise=0.5, dust=0.2, duty="industrial", season=+4.0),
    "phoenix_arid":      dict(amb=34, amb_swing=13, humidity=0.20, volt_noise=0.8, dust=1.0, duty="industrial", season=+5.0),
    "singapore_tropical":dict(amb=29, amb_swing=2,  humidity=0.88, volt_noise=0.6, dust=0.3, duty="industrial", season=+1.0),
    "moscow_winter":     dict(amb=2,  amb_swing=6,  humidity=0.60, volt_noise=1.1, dust=0.5, duty="commercial", season=+7.0),
}
REGION_KEYS = list(REGIONS.keys())
NOMINAL = dict(power=180.0, accel=0.35, temp_rise=22.0, sound=62.0)


def _time_index():
    minutes = np.arange(N_ROWS) * PACKET_MIN
    hod = (minutes / 60.0) % 24.0
    day = (minutes // (60 * 24)).astype(int)
    return hod, day


def _duty_curve(hod, day, duty):
    if duty == "industrial":
        base = 0.9 + 0.05 * np.sin(2 * np.pi * hod / 24.0)
        weekend = np.where(day % 7 >= 5, 0.95, 1.0)
        return base * weekend
    if duty == "commercial":
        day_shape = 0.35 + 0.6 * np.clip(np.sin(np.pi * (hod - 6) / 13.0), 0, 1)
        weekend = np.where(day % 7 >= 5, 0.55, 1.0)
        return day_shape * weekend
    evening = 0.3 + 0.65 * np.exp(-((hod - 20) ** 2) / (2 * 3.0 ** 2))
    morning = 0.25 * np.exp(-((hod - 7) ** 2) / (2 * 1.5 ** 2))
    return np.clip(evening + morning, 0.2, 1.0)


def _ambient(hod, day, prof, rng):
    """Daily sinusoid + SEASONAL multi-week trend + weather fronts + noise.
    The seasonal term is the crucial addition: over 13 weeks the ambient (and
    thus temp/power baseline) legitimately trends, so the model must learn that
    slow benign change is normal — which is exactly what lets it distinguish a
    FAULT drift from a seasonal drift."""
    daily = prof["amb"] + prof["amb_swing"] * np.sin(2 * np.pi * (hod - 15) / 24.0)
    # seasonal warm-up across the record (0 -> season deg over 13 weeks), gentle curve
    frac = day / max(1, DAYS)
    seasonal = prof["season"] * np.sin(np.pi * frac * 0.9)     # rises then eases
    # multi-day weather fronts (a few-day period)
    fronts = 1.6 * np.sin(2 * np.pi * day / 8.0 + rng.uniform(0, 6.28)) \
             + 1.1 * np.sin(2 * np.pi * day / 19.0 + rng.uniform(0, 6.28))
    weather = rng.normal(0, 0.6, N_ROWS)
    return daily + seasonal + fronts + weather


def _ema(x, alpha):
    out = np.empty_like(x)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = alpha * x[i] + (1 - alpha) * out[i - 1]
    return out


def _healthy_stream(prof, rng, unit_scale):
    hod, day = _time_index()
    load = _duty_curve(hod, day, prof["duty"])
    amb = _ambient(hod, day, prof, rng)

    base_power = NOMINAL["power"] * unit_scale
    power = base_power * (0.55 + 0.5 * load)
    power *= (1 + 0.04 * prof["humidity"])
    power += rng.normal(0, 1.8 * prof["volt_noise"], N_ROWS)
    spikes = rng.random(N_ROWS) < 0.004
    power += spikes * rng.uniform(6, 14, N_ROWS)

    raw_rise = NOMINAL["temp_rise"] * (0.5 + 0.6 * load) * (0.9 + 0.15 * prof["humidity"])
    temp = amb + raw_rise
    temp = _ema(temp, alpha=0.15)
    temp += rng.normal(0, 0.4, N_ROWS)

    # dust creep now spans 13 weeks but is bounded (benign long-run bearing grime),
    # and importantly it's SEASONAL-slow so it reads as normal aging, not fault.
    dust_creep = prof["dust"] * 0.02 * np.linspace(0, 1, N_ROWS)
    accel = NOMINAL["accel"] * unit_scale ** 0.5 * (0.8 + 0.3 * load)
    accel = accel + dust_creep
    accel += np.abs(rng.normal(0, 0.012, N_ROWS))
    accel = np.clip(accel, 0.02, None)

    sound = NOMINAL["sound"] + 10 * np.log10(np.clip(load, 0.2, 1.2)) \
            + 22 * (accel - NOMINAL["accel"]) + rng.normal(0, 0.5, N_ROWS)
    sound = np.clip(sound, 30, 110)

    ctx = dict(hod=hod, day=day, load=load, amb=amb)
    return power, accel, temp, sound, ctx


# ============================================================================
# ANOMALY LIBRARY — faults confined to the FAULT PERIOD (last 2 weeks).
# Windows are chosen WITHIN [FAULT_START, N_ROWS). Everything before is clean.
# ============================================================================
def _fault_window(rng, min_frac=0.3, max_frac=1.0):
    """Window inside the fault period only."""
    period = N_ROWS - FAULT_START
    frac = rng.uniform(min_frac, max_frac)
    length = int(period * frac)
    start = FAULT_START + rng.integers(0, max(1, period - length))
    return start, start + length


def anom_bearing_wear(p, a, t, s, ctx, rng):
    st, en = _fault_window(rng, 0.6, 1.0); n = en - st
    ramp = np.linspace(0, 1, n)
    a[st:en] += ramp * rng.uniform(0.06, 0.12)
    s[st:en] += ramp * rng.uniform(3, 6)
    t[st:en] += ramp * rng.uniform(2, 4)
    p[st:en] += ramp * rng.uniform(4, 9)
    m = np.zeros(N_ROWS, bool); m[st:en] = True
    return p, a, t, s, m, "bearing_wear (gradual, correlated 4-factor creep)"


def anom_rotor_imbalance(p, a, t, s, ctx, rng):
    st, en = _fault_window(rng, 0.3, 0.7)
    a[st:en] += rng.uniform(0.12, 0.22)
    s[st:en] += rng.uniform(5, 9)
    p[st:en] += rng.uniform(3, 7)
    m = np.zeros(N_ROWS, bool); m[st:en] = True
    return p, a, t, s, m, "rotor_imbalance (step change, vib+sound dominant)"


def anom_overheat_cooling(p, a, t, s, ctx, rng):
    # REALISTIC cooling failure: a blocked/failed cooling path runs the motor HOT
    # — a real overheat clears the ambient seasonal band, not a gentle few degrees.
    # Temp climbs 15-25C above where load justifies while power stays ~flat (the
    # decoupling signature). Steeper onset than before.
    st, en = _fault_window(rng, 0.4, 0.9); n = en - st
    ramp = np.clip(np.linspace(-0.2, 1, n), 0, 1)
    t[st:en] += ramp * rng.uniform(15, 25)
    p[st:en] += ramp * rng.uniform(1, 3)
    m = np.zeros(N_ROWS, bool); m[st:en] = True
    return p, a, t, s, m, "overheat_cooling_fault (temp decouples from load)"


def anom_elec_fault_power(p, a, t, s, ctx, rng):
    st, en = _fault_window(rng, 0.3, 0.7); n = en - st
    p[st:en] += rng.normal(0, rng.uniform(12, 22), n)
    p[st:en] += np.linspace(0, rng.uniform(8, 18), n)
    s[st:en] += rng.uniform(2, 4)
    m = np.zeros(N_ROWS, bool); m[st:en] = True
    return p, a, t, s, m, "electrical_fault (erratic power variance + drift)"


def anom_intermittent_stall(p, a, t, s, ctx, rng):
    m = np.zeros(N_ROWS, bool)
    n_events = rng.integers(12, 26)
    for _ in range(n_events):
        idx = FAULT_START + rng.integers(0, (N_ROWS - FAULT_START) - 4)
        L = rng.integers(1, 4)
        p[idx:idx+L] -= rng.uniform(20, 45)
        a[idx:idx+L] += rng.uniform(0.1, 0.25)
        s[idx:idx+L] += rng.uniform(4, 8)
        m[idx:idx+L] = True
    p[:] = np.clip(p, 5, None)
    return p, a, t, s, m, "intermittent_stall (sparse short multi-factor dropouts)"


def anom_sensor_drift(p, a, t, s, ctx, rng):
    # REALISTIC single-sensor fault: a failing thermistor doesn't gently drift a
    # few degrees under seasonal swings — it MISCALIBRATES with a sudden offset
    # STEP (bad ADC reference / cracked sensor) plus a residual ramp as it
    # degrades further. The step is instantaneous and large (8-15C), well above
    # the ~13C seasonal swing, so it's a clear single-channel event. Still
    # temp-ONLY (the fan is physically fine; only the sensor lies).
    st = FAULT_START + rng.integers(0, (N_ROWS - FAULT_START) // 3)
    n = N_ROWS - st
    step = rng.uniform(8, 15) * rng.choice([1, -1])   # sudden offset, either sign
    ramp = np.linspace(0, rng.uniform(3, 6), n) * np.sign(step)  # continues degrading
    t[st:] += step + ramp
    m = np.zeros(N_ROWS, bool); m[st:] = True
    return p, a, t, s, m, "sensor_drift_temp (sudden calibration step + ramp)"


def anom_belt_slip_cyclic(p, a, t, s, ctx, rng):
    load = ctx["load"]
    hi = load > np.percentile(load, 70)
    st, en = _fault_window(rng, 0.5, 1.0)
    win = np.zeros(N_ROWS, bool); win[st:en] = True
    m = hi & win
    a[m] += rng.uniform(0.08, 0.16)
    s[m] += rng.uniform(3, 6)
    p[m] -= rng.uniform(6, 12)
    return p, a, t, s, m, "belt_slip_load_dependent (only under high duty)"


def anom_cascading(p, a, t, s, ctx, rng):
    st, en = _fault_window(rng, 0.6, 1.0); n = en - st
    stage = np.linspace(0, 1, n)
    a[st:en] += stage * rng.uniform(0.05, 0.1) + (stage > 0.5) * rng.uniform(0.04, 0.08)
    s[st:en] += stage * rng.uniform(2, 4) + (stage > 0.5) * rng.uniform(2, 4)
    t[st:en] += (stage > 0.4) * stage * rng.uniform(4, 8)
    p[st:en] += (stage > 0.6) * stage * rng.uniform(5, 10)
    m = np.zeros(N_ROWS, bool); m[st:en] = True
    return p, a, t, s, m, "cascading_fault (imbalance -> bearing -> thermal)"


def anom_subtle_efficiency(p, a, t, s, ctx, rng):
    # power creeps up over the fault period only (single-factor, slow)
    st = FAULT_START
    n = N_ROWS - st
    creep = np.linspace(0, rng.uniform(0.05, 0.09), n)
    p[st:] *= (1 + creep)
    m = np.zeros(N_ROWS, bool); m[st:] = True
    return p, a, t, s, m, "efficiency_loss (whole-week slow power creep, single-factor)"


ANOMALIES = [
    anom_bearing_wear, anom_rotor_imbalance, anom_overheat_cooling,
    anom_elec_fault_power, anom_intermittent_stall, anom_sensor_drift,
    anom_belt_slip_cyclic, anom_cascading, anom_subtle_efficiency,
]

DIFFICULTY = {
    "bearing_wear (gradual, correlated 4-factor creep)": "HARD",
    "rotor_imbalance (step change, vib+sound dominant)": "MEDIUM",
    "overheat_cooling_fault (temp decouples from load)": "MEDIUM",
    "electrical_fault (erratic power variance + drift)": "EASY-MEDIUM",
    "intermittent_stall (sparse short multi-factor dropouts)": "HARD",
    "sensor_drift_temp (single-channel slow miscalibration)": "VERY HARD",
    "belt_slip_load_dependent (only under high duty)": "HARD",
    "cascading_fault (imbalance -> bearing -> thermal)": "MEDIUM-HARD",
    "efficiency_loss (whole-week slow power creep, single-factor)": "VERY HARD",
}


def build_fleet():
    master_rng = np.random.default_rng(RNG_GLOBAL_SEED)
    ids = np.arange(N_FANS)
    anom_ids = set(master_rng.choice(ids, size=N_ANOM, replace=False).tolist())

    manifest = []
    ts = pd.date_range("2025-03-01", periods=N_ROWS, freq=f"{PACKET_MIN}min")

    for fid in range(N_FANS):
        rng = np.random.default_rng(RNG_GLOBAL_SEED + 1 + fid)
        region = REGION_KEYS[fid % len(REGION_KEYS)]
        prof = REGIONS[region]
        unit_scale = rng.uniform(0.75, 1.25)

        p, a, t, s, ctx = _healthy_stream(prof, rng, unit_scale)

        if fid in anom_ids:
            injector = ANOMALIES[rng.integers(0, len(ANOMALIES))]
            p, a, t, s, mask, desc = injector(p, a, t, s, ctx, rng)
            fan_label = "anomalous"
        else:
            mask = np.zeros(N_ROWS, bool); desc = "none"; fan_label = "healthy"

        p = np.clip(p, 5, None); a = np.clip(a, 0.02, None); s = np.clip(s, 30, 115)

        df = pd.DataFrame({
            "timestamp": ts,
            "power_w": np.round(p, 2),
            "accel_rms_g": np.round(a, 4),
            "temp_c": np.round(t, 2),
            "sound_dba": np.round(s, 2),
            "is_anomaly": mask.astype(int),
        })
        fname = f"fan_{fid:03d}_{region}.csv"
        df.to_csv(os.path.join(OUT_DIR, fname), index=False)

        manifest.append(dict(
            fan_id=fid, file=fname, region=region, duty=prof["duty"],
            unit_scale=round(unit_scale, 3), fan_label=fan_label,
            fault_type=desc, difficulty=DIFFICULTY.get(desc, "-"),
            anomalous_rows=int(mask.sum()), total_rows=N_ROWS,
            fault_start_idx=int(FAULT_START) if fan_label == "anomalous" else -1,
        ))

    mdf = pd.DataFrame(manifest)
    mdf.to_csv(os.path.join(OUT_DIR, "_manifest.csv"), index=False)
    return mdf


if __name__ == "__main__":
    mdf = build_fleet()
    print("3-MONTH fleet generated:", len(mdf), "fans")
    print(f"Rows/fan: {N_ROWS:,}  (~{DAYS} days = ~13 weeks)")
    print(f"Fault period: final {FAULT_DAYS} days (starts at packet {FAULT_START:,})")
    print("Healthy:", (mdf.fan_label == "healthy").sum(),
          "| Anomalous:", (mdf.fan_label == "anomalous").sum())
    print("\nAnomaly type distribution:")
    print(mdf[mdf.fan_label == "anomalous"]["fault_type"].value_counts().to_string())
