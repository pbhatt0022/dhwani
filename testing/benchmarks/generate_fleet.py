"""
Dhwani — Synthetic Fan Fleet Generator
======================================
Generates 200 CSV files, each a 1-week stream of 5-minute packets across 4 sensor channels:
    power_w        — power consumed (Watts)
    accel_rms_g    — vibration, RMS acceleration (g)
    temp_c         — motor/housing temperature (deg C)
    sound_dba      — acoustic level (dB-A)

Sampling: 5-min packets over 7 days => 12 * 24 * 7 = 2016 rows per fan.

70/30 healthy/anomalous split across the 200 fans (140 healthy, 60 anomalous).

Each fan is placed in a REGION/CLIMATE that shifts its healthy baselines and daily/
seasonal cycles, so "normal" is context-dependent (a Chennai fan runs hotter and
harder than a Reykjavik fan). The Isolation Forest is trained per-fan, so it must
learn each fan's own normal — the point is to see whether that holds up against
subtle, physically-plausible faults.

Ground truth is emitted at ROW level (is_anomaly per packet) and FAN level
(fan_label = healthy/anomalous). Anomalous fans contain a labelled fault that
occupies a contiguous or intermittent window — the rest of their week is normal,
which is what makes detection realistic (you're finding a fault inside a mostly-
healthy stream, not classifying two obviously different populations).
"""

import numpy as np
import pandas as pd
import os, json

RNG_GLOBAL_SEED = 42          # matches your AC-fleet convention
PACKET_MIN = 5
DAYS = 7
N_ROWS = (60 // PACKET_MIN) * 24 * DAYS      # 2016
N_FANS = 200
N_HEALTHY = 140
N_ANOM = 60

OUT_DIR = "/home/claude/dhwani_fleet"
os.makedirs(OUT_DIR, exist_ok=True)

# ----------------------------------------------------------------------------
# Region / climate profiles.
# Each profile sets: ambient temp mean + daily swing, humidity load (affects motor
# temp + power slightly), grid voltage stability (affects power noise), dust load
# (affects long-run vibration drift baseline), and a duty-cycle pattern
# (industrial = flat 24/7, commercial = day-heavy, residential = evening-heavy).
# ----------------------------------------------------------------------------
REGIONS = {
    "chennai_coastal":   dict(amb=31, amb_swing=4,  humidity=0.85, volt_noise=0.9, dust=0.6, duty="commercial"),
    "delhi_continental": dict(amb=28, amb_swing=11, humidity=0.45, volt_noise=1.4, dust=0.9, duty="commercial"),
    "bengaluru_plateau": dict(amb=24, amb_swing=7,  humidity=0.55, volt_noise=0.7, dust=0.4, duty="industrial"),
    "mumbai_humid":      dict(amb=30, amb_swing=3,  humidity=0.90, volt_noise=1.0, dust=0.5, duty="commercial"),
    "reykjavik_cold":    dict(amb=8,  amb_swing=5,  humidity=0.70, volt_noise=0.5, dust=0.2, duty="industrial"),
    "phoenix_arid":      dict(amb=34, amb_swing=13, humidity=0.20, volt_noise=0.8, dust=1.0, duty="industrial"),
    "singapore_tropical":dict(amb=29, amb_swing=2,  humidity=0.88, volt_noise=0.6, dust=0.3, duty="industrial"),
    "moscow_winter":     dict(amb=2,  amb_swing=6,  humidity=0.60, volt_noise=1.1, dust=0.5, duty="commercial"),
}
REGION_KEYS = list(REGIONS.keys())

# Nominal healthy operating point (before region shifts) for a mid-size industrial fan
NOMINAL = dict(power=180.0, accel=0.35, temp_rise=22.0, sound=62.0)


def _time_index():
    """Hours-of-day (float) and day index for each of the N_ROWS packets."""
    minutes = np.arange(N_ROWS) * PACKET_MIN
    hod = (minutes / 60.0) % 24.0
    day = (minutes // (60 * 24)).astype(int)
    return hod, day


def _duty_curve(hod, day, duty):
    """Load multiplier in [~0.2, ~1.0] describing how hard the fan is driven."""
    if duty == "industrial":
        base = 0.9 + 0.05 * np.sin(2 * np.pi * hod / 24.0)   # near-flat 24/7
        weekend = np.where(day % 7 >= 5, 0.95, 1.0)          # slight weekend easing
        return base * weekend
    if duty == "commercial":
        # ramp up ~7am, down ~7pm, low overnight
        day_shape = 0.35 + 0.6 * np.clip(np.sin(np.pi * (hod - 6) / 13.0), 0, 1)
        weekend = np.where(day % 7 >= 5, 0.55, 1.0)          # much lighter weekends
        return day_shape * weekend
    # residential
    evening = 0.3 + 0.65 * np.exp(-((hod - 20) ** 2) / (2 * 3.0 ** 2))
    morning = 0.25 * np.exp(-((hod - 7) ** 2) / (2 * 1.5 ** 2))
    return np.clip(evening + morning, 0.2, 1.0)


def _ambient(hod, day, prof, rng):
    """Ambient temperature trace with daily sinusoid + slow multi-day drift + weather noise."""
    daily = prof["amb"] + prof["amb_swing"] * np.sin(2 * np.pi * (hod - 15) / 24.0)  # peak mid-afternoon
    drift = 1.5 * np.sin(2 * np.pi * day / 9.0 + rng.uniform(0, 6.28))               # slow weather front
    weather = rng.normal(0, 0.6, N_ROWS)
    return daily + drift + weather


def _healthy_stream(prof, rng, unit_scale):
    """
    Produce the 4 healthy channels for one fan given its region profile.
    unit_scale lets fans differ in size (a 0.8x fan draws less power, runs quieter).
    Channels are physically coupled: load drives power, power drives temp rise,
    imbalance/bearing state drives vibration, vibration+load drive sound.
    """
    hod, day = _time_index()
    load = _duty_curve(hod, day, prof["duty"])
    amb = _ambient(hod, day, prof, rng)

    # --- POWER ---
    # scales with load; humidity adds a small resistive/condensation penalty;
    # grid voltage noise adds region-dependent jitter.
    base_power = NOMINAL["power"] * unit_scale
    power = base_power * (0.55 + 0.5 * load)
    power *= (1 + 0.04 * prof["humidity"])
    power += rng.normal(0, 1.8 * prof["volt_noise"], N_ROWS)
    # occasional benign micro-spike from grid switching (still "healthy")
    spikes = rng.random(N_ROWS) < 0.004
    power += spikes * rng.uniform(6, 14, N_ROWS)

    # --- TEMPERATURE ---
    # ambient + load-driven rise + thermal inertia (smoothed) + small humidity term.
    raw_rise = NOMINAL["temp_rise"] * (0.5 + 0.6 * load) * (0.9 + 0.15 * prof["humidity"])
    temp = amb + raw_rise
    temp = _ema(temp, alpha=0.15)                 # thermal mass smooths fast changes
    temp += rng.normal(0, 0.4, N_ROWS)

    # --- VIBRATION (accel RMS) ---
    # baseline imbalance + tiny dust-driven upward creep over the week + load coupling.
    dust_creep = prof["dust"] * 0.02 * np.linspace(0, 1, N_ROWS)   # bearings collect grime
    accel = NOMINAL["accel"] * unit_scale ** 0.5 * (0.8 + 0.3 * load)
    accel = accel + dust_creep
    accel += np.abs(rng.normal(0, 0.012, N_ROWS))
    accel = np.clip(accel, 0.02, None)

    # --- SOUND ---
    # broadband floor tied to load + vibration; region-agnostic mic self-noise.
    sound = NOMINAL["sound"] + 10 * np.log10(np.clip(load, 0.2, 1.2)) \
            + 22 * (accel - NOMINAL["accel"]) + rng.normal(0, 0.5, N_ROWS)
    sound = np.clip(sound, 30, 110)

    ctx = dict(hod=hod, day=day, load=load, amb=amb)
    return power, accel, temp, sound, ctx


def _ema(x, alpha):
    out = np.empty_like(x)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = alpha * x[i] + (1 - alpha) * out[i - 1]
    return out


# ============================================================================
# ANOMALY LIBRARY
# Each injector takes the healthy channels + context and returns modified channels
# plus a boolean row-mask marking which packets are actually anomalous.
# Designed to span EASY -> VERY HARD detectability.
# ============================================================================

def _window(rng, min_frac=0.08, max_frac=0.5):
    """Pick a contiguous window [start, end) covering a fraction of the week."""
    frac = rng.uniform(min_frac, max_frac)
    length = int(N_ROWS * frac)
    start = rng.integers(0, N_ROWS - length)
    return start, start + length


def anom_bearing_wear(p, a, t, s, ctx, rng):
    """HARD-ish. Gradual bearing degradation: vibration + sound + temp creep upward
    together over a long window, each individually small. Correlated multi-factor."""
    st, en = _window(rng, 0.35, 0.6)
    n = en - st
    ramp = np.linspace(0, 1, n)
    a[st:en] += ramp * rng.uniform(0.06, 0.12)          # subtle vib rise
    s[st:en] += ramp * rng.uniform(3, 6)                # subtle sound rise
    t[st:en] += ramp * rng.uniform(2, 4)                # friction heat
    p[st:en] += ramp * rng.uniform(4, 9)                # extra drag => power
    m = np.zeros(N_ROWS, bool); m[st:en] = True
    return p, a, t, s, m, "bearing_wear (gradual, correlated 4-factor creep)"


def anom_rotor_imbalance(p, a, t, s, ctx, rng):
    """MEDIUM. Sudden imbalance (e.g. blade fouling/ice): vibration + sound step up,
    power up slightly, temp barely moves. Multi-factor but vibration-dominant."""
    st, en = _window(rng, 0.15, 0.4)
    a[st:en] += rng.uniform(0.12, 0.22)
    s[st:en] += rng.uniform(5, 9)
    p[st:en] += rng.uniform(3, 7)
    m = np.zeros(N_ROWS, bool); m[st:en] = True
    return p, a, t, s, m, "rotor_imbalance (step change, vib+sound dominant)"


def anom_overheat_cooling(p, a, t, s, ctx, rng):
    """MEDIUM. Cooling/airflow blockage: temperature climbs well above what the
    load justifies, while power stays flat-ish. Single-factor thermal, but the
    tell is temp DECOUPLING from load, not an absolute threshold."""
    st, en = _window(rng, 0.2, 0.45)
    n = en - st
    ramp = np.clip(np.linspace(-0.3, 1, n), 0, 1)
    t[st:en] += ramp * rng.uniform(8, 15)
    p[st:en] += ramp * rng.uniform(1, 3)                # fan works marginally harder
    m = np.zeros(N_ROWS, bool); m[st:en] = True
    return p, a, t, s, m, "overheat_cooling_fault (temp decouples from load)"


def anom_elec_fault_power(p, a, t, s, ctx, rng):
    """EASY-MEDIUM. Electrical fault / failing capacitor: power draw becomes erratic
    with high variance + drift; sound picks up a hum. Vibration/temp mostly normal."""
    st, en = _window(rng, 0.15, 0.4)
    n = en - st
    p[st:en] += rng.normal(0, rng.uniform(12, 22), n)   # heavy power variance
    p[st:en] += np.linspace(0, rng.uniform(8, 18), n)   # + slow drift
    s[st:en] += rng.uniform(2, 4)                       # electrical hum
    m = np.zeros(N_ROWS, bool); m[st:en] = True
    return p, a, t, s, m, "electrical_fault (erratic power variance + drift)"


def anom_intermittent_stall(p, a, t, s, ctx, rng):
    """HARD. Intermittent partial stalls: short scattered dropouts where power dips,
    vibration spikes briefly, sound stutters. Sparse + short => easy to miss."""
    m = np.zeros(N_ROWS, bool)
    n_events = rng.integers(8, 18)
    for _ in range(n_events):
        idx = rng.integers(0, N_ROWS - 4)
        L = rng.integers(1, 4)
        p[idx:idx+L] -= rng.uniform(20, 45)
        a[idx:idx+L] += rng.uniform(0.1, 0.25)
        s[idx:idx+L] += rng.uniform(4, 8)
        m[idx:idx+L] = True
    p[:] = np.clip(p, 5, None)
    return p, a, t, s, m, "intermittent_stall (sparse short multi-factor dropouts)"


def anom_sensor_drift(p, a, t, s, ctx, rng):
    """VERY HARD. A single sensor (temp) slowly miscalibrates upward — physically the
    fan is FINE, but the reported temp drifts. Tests whether the detector chases a
    lone slow single-channel drift. Only temp is affected, very gradually."""
    st = rng.integers(0, N_ROWS // 3)
    n = N_ROWS - st
    t[st:] += np.linspace(0, rng.uniform(4, 7), n)      # slow, small, single-channel
    m = np.zeros(N_ROWS, bool); m[st:] = True
    return p, a, t, s, m, "sensor_drift_temp (single-channel slow miscalibration)"


def anom_belt_slip_cyclic(p, a, t, s, ctx, rng):
    """HARD. Belt slip that appears only under HIGH load (couples to duty cycle):
    during peak-load packets, vibration + sound rise and power dips slightly; during
    low load it's invisible. Conditional/context-dependent fault."""
    load = ctx["load"]
    hi = load > np.percentile(load, 70)
    st, en = _window(rng, 0.3, 0.6)
    win = np.zeros(N_ROWS, bool); win[st:en] = True
    m = hi & win
    a[m] += rng.uniform(0.08, 0.16)
    s[m] += rng.uniform(3, 6)
    p[m] -= rng.uniform(6, 12)
    return p, a, t, s, m, "belt_slip_load_dependent (only under high duty)"


def anom_cascading(p, a, t, s, ctx, rng):
    """MEDIUM-HARD. Realistic cascade: starts as mild imbalance, worsens into
    bearing heat + power drag over time (fault evolves). Multi-stage, multi-factor."""
    st, en = _window(rng, 0.4, 0.65)
    n = en - st
    stage = np.linspace(0, 1, n)
    a[st:en] += stage * rng.uniform(0.05, 0.1) + (stage > 0.5) * rng.uniform(0.04, 0.08)
    s[st:en] += stage * rng.uniform(2, 4) + (stage > 0.5) * rng.uniform(2, 4)
    t[st:en] += (stage > 0.4) * stage * rng.uniform(4, 8)
    p[st:en] += (stage > 0.6) * stage * rng.uniform(5, 10)
    m = np.zeros(N_ROWS, bool); m[st:en] = True
    return p, a, t, s, m, "cascading_fault (imbalance -> bearing -> thermal)"


def anom_subtle_efficiency(p, a, t, s, ctx, rng):
    """VERY HARD. Slow efficiency loss: power creeps up ~5-8% over the whole week
    for the same load, everything else nominal. No window — it's the entire tail.
    The archetypal 'barely detectable' fault."""
    creep = np.linspace(0, rng.uniform(0.05, 0.09), N_ROWS)
    p *= (1 + creep)
    st = N_ROWS // 3
    m = np.zeros(N_ROWS, bool); m[st:] = True           # label the clearly-drifted portion
    return p, a, t, s, m, "efficiency_loss (whole-week slow power creep, single-factor)"


ANOMALIES = [
    anom_bearing_wear,
    anom_rotor_imbalance,
    anom_overheat_cooling,
    anom_elec_fault_power,
    anom_intermittent_stall,
    anom_sensor_drift,
    anom_belt_slip_cyclic,
    anom_cascading,
    anom_subtle_efficiency,
]

# Difficulty tags for reporting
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
    # decide which fans are anomalous
    ids = np.arange(N_FANS)
    anom_ids = set(master_rng.choice(ids, size=N_ANOM, replace=False).tolist())

    manifest = []
    ts = pd.date_range("2025-06-01", periods=N_ROWS, freq=f"{PACKET_MIN}min")

    for fid in range(N_FANS):
        rng = np.random.default_rng(RNG_GLOBAL_SEED + 1 + fid)   # per-fan reproducible
        region = REGION_KEYS[fid % len(REGION_KEYS)]
        prof = REGIONS[region]
        unit_scale = rng.uniform(0.75, 1.25)

        p, a, t, s, ctx = _healthy_stream(prof, rng, unit_scale)

        if fid in anom_ids:
            injector = ANOMALIES[rng.integers(0, len(ANOMALIES))]
            p, a, t, s, mask, desc = injector(p, a, t, s, ctx, rng)
            fan_label = "anomalous"
        else:
            mask = np.zeros(N_ROWS, bool)
            desc = "none"
            fan_label = "healthy"

        # final physical clamps
        p = np.clip(p, 5, None)
        a = np.clip(a, 0.02, None)
        s = np.clip(s, 30, 115)

        df = pd.DataFrame({
            "timestamp": ts,
            "power_w": np.round(p, 2),
            "accel_rms_g": np.round(a, 4),
            "temp_c": np.round(t, 2),
            "sound_dba": np.round(s, 2),
            "is_anomaly": mask.astype(int),      # ROW-level ground truth
        })
        fname = f"fan_{fid:03d}_{region}.csv"
        df.to_csv(os.path.join(OUT_DIR, fname), index=False)

        manifest.append(dict(
            fan_id=fid, file=fname, region=region, duty=prof["duty"],
            unit_scale=round(unit_scale, 3), fan_label=fan_label,
            fault_type=desc, difficulty=DIFFICULTY.get(desc, "-"),
            anomalous_rows=int(mask.sum()), total_rows=N_ROWS,
        ))

    mdf = pd.DataFrame(manifest)
    mdf.to_csv(os.path.join(OUT_DIR, "_manifest.csv"), index=False)
    return mdf


if __name__ == "__main__":
    mdf = build_fleet()
    print("Fleet generated:", len(mdf), "fans")
    print("Healthy:", (mdf.fan_label == "healthy").sum(),
          "| Anomalous:", (mdf.fan_label == "anomalous").sum())
    print("\nRows per fan:", N_ROWS, "(5-min packets over 7 days)")
    print("\nAnomaly type distribution:")
    print(mdf[mdf.fan_label == "anomalous"]["fault_type"].value_counts().to_string())
