# Product

## Register

product

## Users

Hackathon judges and fellow participants watching a live 3–4 minute demo from a few
meters away, on a washed-out venue projector; the team member operating the demo under
time pressure; and (aspirationally) an MSME factory supervisor in an Indian workshop
checking machine health at a glance. None of them will read fine print — the story must
be legible at distance, cold, in under 30 seconds.

## Product Purpose

Dhwani is multi-modal edge predictive maintenance: vibration sensing on an Arduino
UNO Q, visual confirmation on a Snapdragon phone, explainable fusion on a Snapdragon
AI PC. The dashboard's job is to make the evidence chain visible: anomaly → cue →
confirmation → decision, and above all the false-alarm suppression moment. Success =
a judge can narrate the demo back without help.

## Brand Personality

Sober, evidentiary, industrial. "Flight recorder meets modern SCADA annunciator panel."
Calm confidence — the system explains itself in plain sentences and never decorates.

## Anti-references

Crypto-trading dashboards (neon glow, constant animation), SaaS analytics templates
(hero-metric KPI cards, gradients, glassmorphism), rainbow Streamlit hackathon
dashboards. Nothing should move unless the system state changed.

## Design Principles

1. **The timeline is the hero** — the event log is the product; everything else corroborates it.
2. **One word from three meters** — machine state readable across a demo room.
3. **Motion means state change** — a single pulse at decision moments, silence otherwise.
4. **The explanation sentence outranks the numbers** — plain-language reasoning gets the largest type.
5. **Color is meaning only** — green/amber/red/blue status semantics, never decoration.

## Design System Notes

**Annunciator captions**: every tile carries a small tracked-uppercase label (the
`.cap` class) — a deliberate two-tier system, not a repeated eyebrow reflex. Instrument
tiles (machine state, device fabric, signals, decision, timeline) keep the full tracked
mono treatment, consistent with panel-label conventions on real HMI/SCADA hardware.
Utility tiles (placement policy, ticket, demo controls, connect — the `#aside` column)
use a quieter untracked variant to visually separate "instrument readout" from
"settings panel." If this distinction erodes over time, that's the signal to revisit it.

## Accessibility & Inclusion

Projector-safe: high contrast (≥4.5:1 body text), base font ≥15px, timeline ≥13px.
Color never the sole signal (state words accompany every color). Reduced-motion
alternative for all pulses. Works in Chrome/Edge on Windows ARM64 and Android.
