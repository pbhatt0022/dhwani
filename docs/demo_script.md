# Demo script — Dhwani (5 scenes, ~3.5 minutes)

## Preflight (do all of this BEFORE judges arrive)

- [ ] AI PC hotspot on — **Band 2.4 GHz, Power saving OFF** (see
      [known_issues.md](known_issues.md) #4); note IP (usually `192.168.137.1`)
- [ ] Firewall port open (`netsh` one-liner in hardware_setup.md)
- [ ] Server running: `uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000` (add `--ssl-keyfile key.pem --ssl-certfile cert.pem` for the phone camera)
- [ ] Dashboard open full-screen on the AI PC, browser zoom set so the state word is readable from the back of the room
- [ ] UNO Q on hotspot (`nmcli d wifi connect ...`), App Lab app (imported zip,
      [event_day_bringup.md](event_day_bringup.md) §4) running — **every** start
      auto-learns the baseline, so let the fan run healthy for ~25 s;
      laptop fallback: `publish_event.py --learn-baseline 20` then plain `publish_event.py`
      (add `--server https://<hub-ip>:8000` whenever the hub runs HTTPS — the default is
      `http://localhost:8000` and events silently drop otherwise)
- [ ] Phone **charged (>50%) or on a power bank** — below ~25% the placement policy
      moves vision to the PC and the phone stops getting cues (this hijacked a rehearsal)
- [ ] Phone on hotspot, on tripod, camera started, **healthy reference saved AFTER
      mounting** — a hand-held reference makes every cue a false confirmation
      (rehearsal-proven: hand-held ROI diff = 1.00 → false ALERT)
- [ ] Fan running, coin + blu-tack within reach — fault goes on the **blade tip**
      (mid-blade decays; [known_issues.md](known_issues.md) #3), battery slider within reach
- [ ] Replay terminal pre-typed as fallback: `python demo/replay_demo.py --fresh`

## Opening (20 s)

> "India's small manufacturers can't afford SCADA-grade condition monitoring, and
> single-sensor predictive maintenance drowns them in false alarms. Dhwani requires
> evidence across senses: vibration from an edge node, visual confirmation from a
> phone, explainable fusion on the Snapdragon AI PC — all local, on this PC's own
> hotspot, no internet."

## Scene 1 — Healthy baseline (30 s)

Fan runs normally. Point at: HEALTHY state word, vibration score ~0.1–0.2 on the
signal wave, no vision requested. Say: "The phone does nothing until the vibration
node asks for it."

## Scene 2 — Real anomaly (60 s)

Introduce the obstruction/imbalance. Narrate the timeline as it happens:
anomaly detected → INVESTIGATING → phone confirms → ALERT + ticket.
Say: "Watch the escalation — one window is a watch, persistence plus visual
confirmation is an alert. The system explains itself in a sentence, not a probability."

## Scene 3 — False-alarm suppression (45 s — THE MONEY SHOT)

Remove obstruction, let it settle to HEALTHY. **Bump the bench, not the fan.**
Vibration spikes → phone checks → no visible change → **SUPPRESSED**.
Read the explanation sentence out loud, verbatim. This is the product.

## Scene 4 — Adaptive placement (45 s)

Drag the battery slider to 15% (disclose: "real Battery Status API readings flow in
from the phone; this override exists so you don't have to wait for a battery to die").
Policy event fires → vision task moves to the AI PC → repeat a small anomaly → PC
webcam confirms. Slide back to 85% → placement returns to phone.

## Scene 5 — Fleet trend (15 s, ONLY if the Cloud 100 stretch landed)

Show the cloud panel. Say: "Aggregates only, batched, never in the decision loop.
Raw data never left this room."

## Close (20 s)

> "Low-cost edge sensing, phone-based corroboration, explainable decisions, no cloud
> dependency. A single sensor creates alarms. **Dhwani creates evidence.**"

## Fallback ladder (plan §19 — decide BEFORE panicking)

| Level | Trigger | Action + what you say |
| --- | --- | --- |
| 2 | Phone dies | Keep live sensor; "phone endpoint simulated for reliability; schema identical" |
| 3 | Sensor dies | `publish_event.py --simulate fault`; "replaying captured vibration from this exact setup" |
| 4 | Both die | `python demo/replay_demo.py --fresh`; "replay demonstrates the full edge workflow" |
| 5 | Everything dies | Backup video (recorded July 10) |

## Popularization Award move (after judged demo)

Open floor: hand fellow hackers the obstruction object, let them bump the bench
themselves and watch suppression fire. Keep the repo QR visible on the dashboard.
