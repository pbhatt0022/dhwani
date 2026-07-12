"""PM step 2 — LSTM prognosis + full predictive-maintenance evaluation.

System architecture (Dhwani two-model design):
  DETECTION : final combined detector (per-channel profile+IF+anchor, healthy-max
              cutoffs, + spike detector). Already validated: F1 0.94 held-out.
  PROGNOSIS : global LSTM trained on daily health trajectories to forecast each
              fan's 4-channel health index days ahead -> project when it crosses
              the alert threshold -> "maintenance needed in ~X days".

Honest methodology:
  * FAN-SPLIT: LSTM trains on trajectories from TRAIN fans only (70 healthy +
    30 faulty), all evaluation on 100 UNSEEN fans. No fan appears in both.
  * Forecast origin for faulty test fans: day 80 (3 days after fault onset, when
    early degradation is visible but well before the record ends) — the model
    must extrapolate the trajectory it has never seen.
  * Metrics: (a) 7-day-ahead health MAE on unseen fans, vs persistence baseline;
    (b) threshold-crossing day error (predicted vs actual) for ramp-type faults;
    (c) alert lead time from the detection layer.
"""
import numpy as np, pandas as pd, torch, torch.nn as nn, glob, pickle, json, os
torch.manual_seed(42); np.random.seed(42)
torch.set_num_threads(os.cpu_count() or 4)

CHANNELS = ["power_w", "accel_rms_g", "temp_c", "sound_dba"]
OUT_DIR = "/home/claude/dhwani_results"

# ---- load health matrices ----
parts = [np.load(f"/home/claude/pm_health_part_{a}_{b}.npz") for a, b in [(0, 100), (100, 200)]]
health = np.concatenate([p["health"] for p in parts])          # (200, 91, 4)
fan_ids = np.concatenate([p["fan_ids"] for p in parts])
order = np.argsort(fan_ids); health = health[order]; fan_ids = fan_ids[order]
N_FANS, N_DAYS, N_CH = health.shape
FAULT_DAY = 77

man = pd.read_csv("/home/claude/dhwani_fleet_3mo_v2/_manifest.csv").sort_values("fan_id")
labels = man.fan_label.values; faults = man.fault_type.values

# log-compress health (spans ~0.5 to 50+); LSTM behaves better on log scale
H = np.log1p(health)

# ---- alert thresholds per channel: healthy fans' training-period daily max ----
h_train = H[labels == "healthy"][:, :63, :]                    # days 0-63 clean
alert_thr = h_train.reshape(-1, N_CH).max(axis=0)              # per-channel
print("alert thresholds (log1p health):", np.round(alert_thr, 2))

# ---- detection-layer lead time (uses actual health, no LSTM) ----
lead_rows = []
for i in range(N_FANS):
    if labels[i] != "anomalous": continue
    daily_alert = (H[i] > alert_thr).any(axis=1)
    fa = np.argmax(daily_alert) if daily_alert.any() else -1
    lead_rows.append(dict(fan_id=int(fan_ids[i]), fault_type=faults[i],
                          first_alert_day=int(fa) if fa >= 0 else None,
                          detection_delay_days=(int(fa) - FAULT_DAY) if fa >= 0 else None,
                          warning_before_record_end=(N_DAYS - int(fa)) if fa >= 0 else 0))
ldf = pd.DataFrame(lead_rows)
det = ldf[ldf.first_alert_day.notna()]
print(f"\nDETECTION LEAD TIME (fleet): {len(det)}/{len(ldf)} faulty fans alert at day level")
print(f"  median detection delay after fault onset: {det.detection_delay_days.median():.0f} days")
print(f"  median warning before record end        : {det.warning_before_record_end.median():.0f} days")

# ---- fan-split for LSTM ----
rng = np.random.default_rng(42)
h_idx = np.where(labels == "healthy")[0].copy(); a_idx = np.where(labels == "anomalous")[0].copy()
rng.shuffle(h_idx); rng.shuffle(a_idx)
train_fans = np.concatenate([h_idx[:70], a_idx[:30]])
test_fans = np.concatenate([h_idx[70:], a_idx[30:]])

SEQ = 14
def windows(fan_set):
    X, Y = [], []
    for i in fan_set:
        for t in range(SEQ, N_DAYS):
            X.append(H[i, t-SEQ:t]); Y.append(H[i, t])
    return torch.tensor(np.array(X), dtype=torch.float32), torch.tensor(np.array(Y), dtype=torch.float32)

Xtr, Ytr = windows(train_fans)
print(f"\nLSTM training windows: {len(Xtr)} (from {len(train_fans)} train fans; test fans unseen)")

class Prognoser(nn.Module):
    def __init__(self, ch=4, hidden=48):
        super().__init__()
        self.lstm = nn.LSTM(ch, hidden, 1, batch_first=True)
        self.head = nn.Linear(hidden, ch)
    def forward(self, x):
        o, _ = self.lstm(x); return self.head(o[:, -1])

model = Prognoser()
opt = torch.optim.Adam(model.parameters(), lr=3e-3)
lossf = nn.SmoothL1Loss()
n = len(Xtr)
for ep in range(25):
    perm = torch.randperm(n); tot = 0.0
    for i in range(0, n, 512):
        b = perm[i:i+512]; opt.zero_grad()
        l = lossf(model(Xtr[b]), Ytr[b]); l.backward(); opt.step(); tot += l.item()*len(b)
    if ep % 8 == 0: print(f"  epoch {ep}: loss {tot/n:.4f}")
model.eval()

def forecast(hist, horizon):
    """Recursive multi-day forecast from a (SEQ,4) history."""
    seq = torch.tensor(hist[None], dtype=torch.float32)
    out = []
    with torch.no_grad():
        for _ in range(horizon):
            nxt = model(seq)
            out.append(nxt.numpy()[0])
            seq = torch.cat([seq[:, 1:], nxt[None]], dim=1)
    return np.array(out)

# ---- (a) 7-day-ahead MAE on unseen fans vs persistence baseline ----
ORIGIN = 80                                                    # 3 days post-onset
mae_l, mae_p = [], []
for i in test_fans:
    hist = H[i, ORIGIN-SEQ:ORIGIN]
    pred = forecast(hist, 7)
    actual = H[i, ORIGIN:ORIGIN+7]
    mae_l.append(np.abs(pred - actual).mean())
    mae_p.append(np.abs(hist[-1][None] - actual).mean())       # persistence: repeat last day
print(f"\nPROGNOSIS — 7-day-ahead health forecast on {len(test_fans)} UNSEEN fans (origin day {ORIGIN}):")
print(f"  LSTM MAE        : {np.mean(mae_l):.3f} (log1p health units)")
print(f"  persistence MAE : {np.mean(mae_p):.3f}")
print(f"  improvement     : {100*(1-np.mean(mae_l)/np.mean(mae_p)):.0f}%")

# ---- (b) days-to-maintenance: predicted vs actual threshold crossing ----
# for unseen FAULTY fans not yet above threshold at origin: forecast forward,
# find predicted crossing day; compare with actual crossing day.
rows = []
for i in test_fans:
    if labels[i] != "anomalous": continue
    above = (H[i] > alert_thr).any(axis=1)
    if above[:ORIGIN].any():          # already alerting before origin -> maintenance now
        rows.append(dict(fan_id=int(fan_ids[i]), fault_type=faults[i].split(" ")[0],
                         status="already_alerting", pred_days=0, actual_days=0, err=0)); continue
    actual_cross = np.argmax(above[ORIGIN:]) if above[ORIGIN:].any() else None
    pred = forecast(H[i, ORIGIN-SEQ:ORIGIN], N_DAYS-ORIGIN)
    pc = (pred > alert_thr).any(axis=1)
    pred_cross = int(np.argmax(pc)) if pc.any() else None
    if actual_cross is not None:
        rows.append(dict(fan_id=int(fan_ids[i]), fault_type=faults[i].split(" ")[0],
                         status="forecast",
                         pred_days=pred_cross, actual_days=int(actual_cross),
                         err=None if pred_cross is None else pred_cross-int(actual_cross)))
tdf = pd.DataFrame(rows)
print(f"\nDAYS-TO-MAINTENANCE (unseen faulty test fans, origin day {ORIGIN}):")
print(tdf.to_string(index=False))
fc = tdf[(tdf.status == "forecast") & tdf.err.notna()]
if len(fc):
    print(f"  crossing-day error: median |err| = {fc.err.abs().median():.0f} days over {len(fc)} fans")

# save everything the deployable system needs
torch.save(model.state_dict(), "/home/claude/pm_prognoser.pt")
np.savez("/home/claude/pm_config.npz", alert_thr=alert_thr, seq=SEQ)
ldf.to_csv(f"{OUT_DIR}/pm_lead_times.csv", index=False)
tdf.to_csv(f"{OUT_DIR}/pm_days_to_maintenance.csv", index=False)
json.dump(dict(forecast_mae_lstm=round(float(np.mean(mae_l)), 3),
               forecast_mae_persistence=round(float(np.mean(mae_p)), 3),
               median_detection_delay_days=float(det.detection_delay_days.median()),
               n_test_fans=int(len(test_fans))),
          open(f"{OUT_DIR}/pm_summary.json", "w"), indent=2)
print("\nsaved: pm_prognoser.pt, pm_config.npz, pm_lead_times.csv, pm_days_to_maintenance.csv")
