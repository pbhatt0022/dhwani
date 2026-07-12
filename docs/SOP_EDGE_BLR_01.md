# STANDARD OPERATING PROCEDURE
# Condition-Based Maintenance — Cooling Fabric
# Site EDGE-BLR-01 · Edge Data Centre, Bengaluru

| | |
| --- | --- |
| **Document ID** | DHW-SOP-EDGE-BLR-01 |
| **Revision** | 2.0 |
| **Effective date** | 2026-07-01 |
| **Review cycle** | Quarterly, or after any `critical` event RCA |
| **Site** | EDGE-BLR-01 — Tier-II edge data centre, Whitefield ORR, Bengaluru |
| **Workload classification** | DPDP-regulated (BFSI + government tenants) |
| **Covered assets** | 8 CRAC blower units: `FAN-01` … `FAN-08` |
| **Monitoring system** | Dhwani multi-modal edge condition-monitoring fabric v1.x |
| **Owner** | Site Reliability Engineering, EDGE-BLR-01 |
| **Approved by** | Site Operations Head · Regional Reliability Lead · Compliance Officer (DPDP/RBI-DLR) |

---

## PART I — GOVERNANCE

### 1. Purpose

This SOP defines the complete response procedure for condition-monitoring events raised on the cooling fabric of EDGE-BLR-01. It covers:

1. The physical asset registry — all 8 CRAC blower units, their zones, and their criticality tiers
2. The monitoring architecture — what senses, what confirms, what decides, and where each function physically runs
3. The fault taxonomy — every fault code the system can raise, its symptoms, and its severity-graded response
4. The per-asset registry — unit-specific procedures, parts, and escalation paths
5. The machine-readable action table (Appendix A) — the canonical source consumed by the monitoring system's grounding layer

**Design principle of this document:** every operator-facing sentence issued by the automated system is drawn from this SOP. The system may rephrase for clarity, but it may never invent a maintenance action, change a response time, or alter an escalation path that is not written here. If it is not in this document, the system cannot recommend it.

### 2. Scope

**In scope:** Vibration, visual, and thermal condition-monitoring events on `FAN-01` through `FAN-08`; the ticket lifecycle from detection to verified closure; data-handling requirements for all monitoring telemetry.

**Out of scope:** UPS battery health (SOP PWR-002), PDU load management (SOP PWR-004), IT equipment health (tenant responsibility), chilled-water plant beyond the CRAC boundary (SOP MECH-007), fire detection and suppression (SOP EHS-001).

### 3. Definitions

| Term | Definition |
| --- | --- |
| CRAC | Computer Room Air Conditioner — the blower units this SOP covers |
| T1-Critical | Asset with no redundancy; its failure directly impacts served load |
| T2-Redundant | Asset in an N+1 pair; one unit may be lost without customer impact |
| Zone | The physical rack-row area served by a specific CRAC unit |
| ASHRAE envelope | Recommended inlet air range for IT equipment: 18–27 °C |
| Anomaly score | Dhwani's 0–1 probability that a vibration window deviates from healthy baseline |
| Corroboration | A second, independent modality (vision/thermal) confirming a vibration anomaly |
| Suppression | Dhwani's rejection of a vibration spike that no other modality confirms |
| LOTO | Lockout-Tagout energy isolation procedure (SOP EHS-004) |
| RCA | Root Cause Analysis |

---

## PART II — SITE AND SYSTEM ARCHITECTURE

### 4. Physical topology

EDGE-BLR-01 is a single-hall edge facility. Eight CRAC blower units are arranged in two aisles of four:

```
                     HALL PLAN — view from ceiling
        ┌───────────────────────────────────────────────────────┐
        │                                                       │
AISLE A │  ┌────────┐  ┌────────┐  ┌────────┐  ┌────────┐      │
T1      │  │ FAN-01 │  │ FAN-02 │  │ FAN-03 │  │ FAN-04 │      │  ← east door
CRITICAL│  │ Zone A1│  │ Zone A2│  │ Zone A3│  │ Zone A4│      │    (trolley
        │  └────────┘  └────────┘  └────────┘  └────────┘      │     traffic)
        │                                                       │
        │  ══════ hot-aisle containment · racks R01–R16 ══════  │
        │         (BFSI: A1–A2 · Government: A3–A4)             │
        │                                                       │
AISLE B │  ┌────────┐  ┌────────┐  ┌────────┐  ┌────────┐      │
T2      │  │ FAN-05 │  │ FAN-06 │  │ FAN-07 │  │ FAN-08 │      │
N+1     │  │ B-West │  │ B-West │  │ B-East │  │ B-East │      │
        │  └───pair────────┘      └───pair────────┘            │
        │                                                       │
        └───────────────────────────────────────────────────────┘
           main door                                staging S1
```

**Aisle A (`FAN-01`–`FAN-04`) — T1-Critical.** Each unit is sole cooling for its zone. Loss of any unit breaches the ASHRAE envelope in the affected zone within **5–8 minutes**. Zones A1–A2 host BFSI tenant compute; A3–A4 host government tenant compute. Both tenant classes carry DPDP data-localization obligations (Section 16).

**Aisle B (`FAN-05`–`FAN-08`) — T2-Redundant.** Two N+1 pairs: `{FAN-05, FAN-06}` serves zone B-West, `{FAN-07, FAN-08}` serves zone B-East. Any single unit per pair may be lost; the sister carries full zone load at design conditions up to 32 °C outdoor dry-bulb. Sustained solo operation increases the sister's bearing loading by approximately 40% and is time-limited per Section 10.

### 5. Monitoring architecture (Dhwani fabric)

The monitoring fabric is a four-layer, edge-resident system. **No raw telemetry leaves the site** (Section 16).

```
 8× CRAC blower units
      │ vibration (continuous)
      ▼
 8× edge sensing nodes ─ Arduino UNO Q + accelerometer, rigidly mounted
      │ per-unit MCU samples at 250 Hz; on-node scoring vs. per-unit
      │ healthy baseline; events only (no raw waveforms) over site LAN
      ▼
 Site hub ─ Snapdragon AI PC, on-premise
      │ • fusion engine: alert / suppress / watch decisions
      │ • cue dispatch: requests visual confirmation only when needed
      │ • placement policy: assigns the vision task to the best device
      │ • floor dashboard (this SOP's §6 states) + append-only event log
      ▼
 Visual confirmation layer (on cue only)
      • roving technician phone — browser app, camera ROI diff vs.
        saved healthy reference for the cued unit
      • fixed hall webcams on the site hub — automatic fallback when
        the phone is unavailable or battery-constrained
      ▼
 Regional operations (outbound, batched, aggregates only)
      • hourly event counts per unit class — no timestamps below hour
        granularity, no raw signals, no images (Section 16)
```

**Why the split matters operationally:**

- **Sensing is always-on and per-unit.** Each fan has its own rigidly mounted node with its own learned baseline. Baselines are unit-specific and mounting-specific; they are re-learned after any physical intervention (Section 12).
- **Vision is on-demand, not continuous.** A camera looks at a unit only when the vibration layer raises suspicion. This preserves technician phone battery, avoids continuous video retention (a DPDP consideration), and keeps the confirmation genuinely independent of the sensing channel.
- **Decisions are made on-site.** The fusion engine runs on the site hub. A network outage to regional operations has zero effect on detection, confirmation, suppression, or ticketing.
- **The placement policy is transparent.** When the technician phone battery falls below threshold, the vision task automatically moves to the fixed hall webcams. Every placement change is logged as a policy event with its reason.

### 6. Dashboard states

The floor dashboard renders each unit as a tile carrying one of five states. Color is never the sole indicator; the state word always accompanies it.

| State | Tile colour | Meaning |
| --- | --- | --- |
| `HEALTHY` | neutral/sage | Within baseline. No action. |
| `WATCH` | amber | Deviation detected, not yet corroborated or not yet persistent |
| `INVESTIGATING` | blue | Visual confirmation cue dispatched; awaiting result |
| `ALERT` | red | Corroborated anomaly; ticket open per Section 9 |
| `SUPPRESSED` | amber (pulse, then clears) | Vibration spike rejected — no corroboration (Section 8.8) |

---

## PART III — SEVERITY AND FAULT TAXONOMY

### 7. Severity classification

Severity is assigned by the fusion engine from anomaly score, persistence across windows, and corroboration. Severity determines *what* must be done; criticality tier (Section 4) determines *how fast* and *who is told*.

| Severity | Trigger condition | Base response |
| --- | --- | --- |
| `watch` | Single-window or non-persistent deviation, uncorroborated | Log; review at shift handover |
| `medium` | Persistent deviation, single modality | Inspect within response window (Section 10) |
| `high` | Persistent deviation, corroborated by second modality | Intervene within response window; supervisor owns ticket |
| `critical` | Severe corroborated deviation, or safety-relevant fault signature | Stop unit; isolate; escalate per Section 10 |

### 8. Fault taxonomy

Every fault code below carries the same fields: **symptom** (what the sensors show), **likely cause**, **recommended action** per severity, **parts/tools**, **safety note**, and **thermal impact** (what happens to served load if the fault progresses to failure). The grounding layer selects one action by `(fault_code, severity)` from Appendix A, which mirrors this section exactly.

#### 8.1 `bearing_wear`

**Symptom:** Elevated RMS and peak-to-peak vibration; rising crest factor; frequency content shifting toward bearing defect frequencies; audible high-frequency whine in later stages.
**Likely cause:** Rolling-element wear, lubrication loss, contamination ingress from return air, belt-tension-induced side loading.
**Thermal impact:** Progressive. Blower efficiency degrades before outright failure; on T1 units, supply-air temperature drift precedes seizure by days to weeks. Outright seizure on a T1 unit breaches the zone's ASHRAE envelope in 5–8 minutes.

**Recommended action:**
- `watch`: Log drift against the unit's commissioning signature. Cross-check BMS supply-air trend for the served zone. No physical intervention.
- `medium`: Inspect drive-end bearing and belt tension within the response window. Check filter differential pressure (fouling mimics bearing load). Record findings on the ticket.
- `high`: Schedule bearing replacement within the response window. Order the bearing from stores immediately. For T1 units, do not wait for a shift boundary. Confirm spare shaft-fit before removal.
- `critical`: Stop the unit per LOTO. For T1 units, deploy portable spot cooling to the served zone within 15 minutes and confirm NOC has issued tenant notification per SLA. Do not restart until the bearing is replaced and shaft runout verified below 0.05 mm TIR.

**Parts/tools:** Drive-end bearing SKF 6208-2RS1 (stores bin M-04), belt DC-BELT-A, bearing puller, induction heater, dial indicator, torque wrench.
**Safety note:** LOTO per SOP EHS-004. Blower coast-down exceeds 90 s — verify full stop before panel removal. Bearings retain heat; do not handle bare-handed within 30 minutes of shutdown.

#### 8.2 `imbalance`

**Symptom:** Elevated vibration at 1× rotational frequency; low crest factor; visible wobble at the drive end under camera ROI comparison.
**Likely cause:** Dust/lint accumulation on blades (filter bypass), blade damage, lost balance weight.
**Thermal impact:** Minor until advanced; primary risk is consequential bearing damage from sustained imbalance loading.

**Recommended action:**
- `watch`: Note in shift log. No action.
- `medium`: Visually inspect blades at next planned stop; clean if fouled. Check filter integrity upstream.
- `high`: Stop unit at earliest safe opportunity within the response window; clean or balance the rotor; verify no consequential bearing damage before return to service.
- `critical`: Stop immediately. Do not restart until the rotor is inspected, corrected, and the unit re-baselined.

**Parts/tools:** Cleaning kit, balancing weights, replacement filter set.
**Safety note:** Do not approach a unit exhibiting critical imbalance while energized.

#### 8.3 `belt_slip_or_wear`

**Symptom:** Vibration modulation at belt-pass frequency; audible chirp on start; visible belt flutter on camera; supply-air volume drop at constant motor speed.
**Likely cause:** Tension loss, glazing, sheave wear, elastomer aging.
**Thermal impact:** Gradual airflow loss; zone temperature drifts upward slowly rather than step-changing.

**Recommended action:**
- `watch`: Log. Check tension at next handover.
- `medium`: Tension-check against reference; inspect for cracking or glazing; re-tension or replace as indicated.
- `high`: Replace belt within the response window; verify sheave alignment and wear at the same visit.
- `critical`: Stop unit; belt failure imminent; replace before restart. Reinstall guard before re-energizing.

**Parts/tools:** Belt DC-BELT-A, tension gauge, sheave gauge.
**Safety note:** Under-tensioned belts can whip on failure. Guard reinstallation is mandatory before restart.

#### 8.4 `electrical_fault`

**Symptom:** Vibration at 2× line frequency (100 Hz) and harmonics; casing temperature rise; possible phase-current imbalance.
**Likely cause:** Stator winding degradation, rotor bar damage, phase imbalance, supply-voltage deviation.
**Thermal impact:** Motor failure is typically sudden once winding insulation breaks down. Treat persistent electrical signatures with elevated urgency on T1 units.

**Recommended action:**
- `watch`: Log. Verify supply voltage and current balance at next opportunity.
- `medium`: Measure phase-current balance and insulation resistance; compare against commissioning values; record on ticket.
- `high`: Stop unit within the response window; perform full electrical test (IR, PI); consult motor OEM before return to service.
- `critical`: Stop and isolate. Certified electrician only. Fault may progress to winding failure or ground fault.

**Parts/tools:** Insulation tester, clamp meter, phase-sequence tester.
**Safety note:** All electrical intervention per SOP EHS-004 by certified personnel only.

#### 8.5 `airflow_obstruction`

**Symptom:** Vibration signature change combined with visible obstruction on camera (dislodged filter, foreign object at intake, collapsed flexible duct); supply-air temperature drift.
**Likely cause:** Filter collapse, packaging debris after rack installation work, duct damage.
**Thermal impact:** Immediate partial loss of cooling to the served zone; magnitude depends on obstruction severity.

**Recommended action:**
- `watch`: Visual check at next walk-through.
- `medium`: Clear obstruction within the response window; inspect filter mounting; verify airflow restored via supply-air temperature recovery.
- `high`: Clear immediately; verify no debris ingested into the blower; inspect blades before releasing the ticket.
- `critical`: Stop unit if debris has entered the blower housing; inspect and clear per LOTO before restart.

**Parts/tools:** Replacement filter set, intake screen.
**Safety note:** Do not reach into an intake while the blower is energized under any circumstances.

#### 8.6 `mounting_looseness`

**Symptom:** Harmonics at multiple integer multiples of running speed; elevated peak-to-peak with unstable phase; occasionally audible rattle.
**Likely cause:** Loose foundation bolts, degraded anti-vibration mounts, cracked bracket.
**Thermal impact:** None direct; risk is accelerated wear of the unit itself and degraded sensing accuracy (a loose unit also degrades its own monitoring baseline).

**Recommended action:**
- `watch`: Log; torque-check at next handover.
- `medium`: Torque all mounting fasteners to specification; inspect anti-vibration mounts for compression set.
- `high`: Full mounting audit within the response window; replace failed mounts; re-torque per torque map; **re-learn the unit's vibration baseline after intervention** (Section 12).
- `critical`: Stop unit; do not restart until the mounting is corrected and consequential damage ruled out.

**Parts/tools:** Torque wrench, AV mounts per BOM, torque map (site binder, staging S1).
**Safety note:** Loose components can become projectiles at speed.

#### 8.7 `sensor_or_node_fault`

**Symptom:** Sensing node offline, implausible readings (flatline, saturation), or baseline drift inconsistent with all other modalities and the BMS.
**Likely cause:** Node power loss, accelerometer failure, mounting adhesive failure, network drop.
**Thermal impact:** None — but the affected unit is **unmonitored** while the node is down, which is itself an operational risk on T1 units.

**Recommended action:**
- `watch`: Confirm node heartbeat on the hub; power-cycle the node remotely if supported.
- `medium`: Physically inspect the node and its mounting within the response window; reseat power and network; verify readings return to plausible range.
- `high` (T1 units only — a dead node on a T1 unit auto-escalates): Replace the node from spares within the response window; re-learn baseline; until restored, add the unit to the manual walk-through checklist each hour.
- `critical`: Not applicable — sensor faults cap at `high`.

**Parts/tools:** Spare sensing node (staging S1, two units stocked), mounting kit.
**Safety note:** Node replacement does not require unit shutdown; keep clear of rotating intake.

#### 8.8 `suppressed_transient` — metadata class, no ticket

**Symptom:** Short-duration vibration spike, below persistence threshold, with **no** corroboration from vision or thermal channels.
**Likely causes at this site:** Rack installation/removal transmitted through raised-floor pedestals; trolley traffic through the east door (affects `FAN-03`/`FAN-04` most); cabinet door closures; UPS test cycles; adjacent-unit compressor starts.
**Thermal impact:** None. This is the class of event that, in a single-sensor threshold system, would generate the false alarms that cause alarm fatigue. Dhwani's suppression of this class — with a logged, plain-language reason for every suppression — is the mechanism that keeps genuine alerts credible.

**Recommended action:** None. Logged for audit only.
**Escalation trigger:** Sustained suppression rate above **30 events/hour on any single unit** escalates to reliability engineering as a sensor-mounting review — a high suppression rate is not an alarm, but it indicates the node may be picking up excessive structure-borne noise.
**Site note:** `FAN-03`'s expected baseline suppression rate is the highest on site (~8 events/hour) due to east-door proximity. Judge escalation against that baseline, not zero.

---

## PART IV — ASSET REGISTRY

### 9. Per-unit registry

Each unit's entry defines its zone, tier, tenants served, known site-specific behaviors, and any current standing notes. Fault response follows Section 8 with the tier-based response times of Section 10.

| Unit | Aisle · Zone | Tier | Serves | Commissioned | Site-specific notes |
| --- | --- | --- | --- | --- | --- |
| `FAN-01` | A · A1 | T1-Critical | Racks R01–R04, BFSI | 2025-11-22 | Oldest unit on site; bearing-wear watch expected earliest here |
| `FAN-02` | A · A2 | T1-Critical | Racks R05–R08, BFSI | 2026-02-14 | Baseline trends lag FAN-01 by ~3 months |
| `FAN-03` | A · A3 | T1-Critical | Racks R09–R12, Government | 2025-12-10 | Adjacent to east door; highest suppression baseline on site (§8.8) |
| `FAN-04` | A · A4 | T1-Critical | Racks R13–R16, Government | 2026-04-08 | Newest unit; baseline still stabilizing (first 90 days) |
| `FAN-05` | B · B-West | T2-Redundant | Zone B-West (pair w/ FAN-06) | 2025-11-22 | — |
| `FAN-06` | B · B-West | T2-Redundant | Zone B-West (pair w/ FAN-05) | 2025-11-22 | — |
| `FAN-07` | B · B-East | T2-Redundant | Zone B-East (pair w/ FAN-08) | 2025-12-10 | — |
| `FAN-08` | B · B-East | T2-Redundant | Zone B-East (pair w/ FAN-07) | 2025-12-10 | If sister is in `alert`+, escalate this unit's events one severity tier (§10.3) |

### 10. Response matrix and pairing rules

#### 10.1 Response time by tier × severity

| Severity ↓ / Tier → | T1-Critical (FAN-01…04) | T2-Redundant (FAN-05…08) |
| --- | --- | --- |
| `watch` | Log + shift-handover review | Log only |
| `medium` | Inspect within current shift (≤ 8 h) | Inspect within 24 h |
| `high` | **Dispatch immediately; NOC informed** | Load-shift to sister; intervene within 24 h |
| `critical` | Stop unit; spot cooling ≤ 15 min; tenant notification per SLA; emergency change ticket | Isolate; confirm sister holds zone setpoint before intervention |

#### 10.2 T1 loss-of-cooling protocol (Aisle A)

On any `critical` event on `FAN-01`–`FAN-04`:
1. Stop and isolate the unit per LOTO.
2. Deploy portable spot cooling (staging S1) to the served zone within 15 minutes.
3. NOC issues tenant notification per the affected tenant's SLA (BFSI: 15-minute notice clause; Government: 30-minute).
4. Open an emergency change ticket; verbal ECAB approval permitted, written follow-up within 4 hours.
5. Site Operations Head owns the event to verified closure; RCA within 5 working days.

#### 10.3 N+1 pairing rules (Aisle B)

1. When one unit of a pair is under `high` or `critical`, its sister carries full zone load. Verify the sister's own vibration signature is baseline-healthy **before** starting intervention on the affected unit.
2. Solo operation is limited to **72 h** before the offline unit must be restored or a portable unit staged — solo bearing loading is ~40% elevated.
3. While a pair is stressed (one unit offline or in `alert`+), the sister's events escalate **one severity tier above** their computed value. A `watch` on a solo-running sister is treated as `medium`.
4. Correlated `watch`+ events on **both units of a pair within 60 s** are a fleet event (Section 11), not two tickets.

### 11. Correlated and fleet-level events

**Definition:** Two or more units entering `watch` or above within a 60-second window.

Correlated events usually indicate a shared root cause, not simultaneous independent mechanical faults:
- Chilled-water supply upset (all of one aisle drifts together)
- Facility power-quality event (electrical signatures on multiple motors)
- Major floor work (structure-borne transient across adjacent units — usually suppressed, but sustained work can push persistence over threshold)

**Response:** Open a single **site event** rather than per-unit tickets. Notify the Regional Reliability Lead. Investigate the shared cause first; only split into per-unit tickets if the shared-cause hypothesis is ruled out.

---

## PART V — LIFECYCLE, ROLES, COMPLIANCE

### 12. Ticket lifecycle and re-baselining

States: `open` → `acknowledged` → `in_progress` → `resolved` → `verified`.

**Verification requires a re-baseline period** — continuous healthy operation with no recurrence of the original fault code:

| Severity | Re-baseline period | Sign-off |
| --- | --- | --- |
| `medium` | 2 h continuous | Technician |
| `high` | 6 h continuous | Shift supervisor |
| `critical` | 12 h continuous | Site Ops Head + Regional Reliability; RCA filed ≤ 5 working days |

**Mandatory baseline re-learn:** after any physical intervention that changes the unit's mechanical state (bearing replacement, belt change, mount replacement, node remounting), the unit's Dhwani vibration baseline **must** be re-learned before the ticket may move to `verified`. A stale baseline produces both false alarms and missed detections. The re-learn is initiated from the hub dashboard and requires ~25 s of confirmed-healthy operation.

### 13. Roles and responsibilities

| Role | Responsibility |
| --- | --- |
| On-shift facility technician | First response, all severities. Executes Section 8 interventions. Owns `watch`/`medium` observation. Carries the roving confirmation phone. |
| Shift supervisor | Owns `medium`/`high` tickets to closure. Coordinates N+1 load shifts. Signs off `high` re-baselines. |
| Site Operations Head | Owns `critical` tickets and the T1 loss-of-cooling protocol. Signs off `critical` re-baselines and RCAs. |
| NOC (regional) | Tenant notification on T1 `critical` events per SLA. Customer communication. |
| Regional Reliability Lead | Fleet events (§11), SOP revisions, quarterly trend review. |
| Compliance Officer | DPDP/RBI-DLR conformance of all telemetry handling (§16). Approves any outbound aggregate. |
| Security | Escorts non-badged OEM field service; door-usage coordination during Aisle A service near the east door. |

### 14. Deviations

Any deviation from a Section 8 action must be recorded on the ticket with justification, and approved by the shift supervisor (`medium`/`high`) or Site Operations Head (`critical`) before closure. Deviations are reviewed monthly as SOP-revision input.

### 15. Training and drills

- New technicians complete a supervised walk-through of one simulated event per fault code (the monitoring system's replay mode is the approved training tool) before solo shift duty.
- The T1 loss-of-cooling protocol (§10.2) is drilled quarterly, including physical spot-cooling deployment to a randomly selected Aisle A zone.
- Suppression literacy: technicians are trained to read the suppression log weekly — understanding *why* events were suppressed is what maintains trust in the alerts that are not.

### 16. Data sovereignty and records (DPDP / RBI-DLR)

1. **All raw telemetry stays on-site.** Vibration events, vision ROI results, fusion decisions, tickets, and the append-only event log are retained on the site hub for a minimum of **24 months**.
2. **No images leave the site.** Vision confirmation stores only the ROI difference score and decision, never frames, except a single reference frame per unit held on-site.
3. **Outbound is aggregate-only.** Regional operations receives hourly event counts per unit class — no per-event timestamps below hour granularity, no raw signals, no ticket text. Each outbound schema change requires Compliance Officer approval.
4. **Decision independence.** No detection, confirmation, suppression, or ticketing function depends on off-site connectivity. A total WAN outage leaves the monitoring fabric fully operational.
5. Retention media follows the operator's regulated-storage destruction SOP at end of retention.

These provisions implement the DPDP Act 2023 obligations attached to the BFSI and government tenancies, RBI's data-localization directive, and MeitY sovereign-cloud guidelines.

### 17. Interaction with the site BMS

EDGE-BLR-01's BMS covers temperature/humidity only (no vibration, no vision). Cross-reference rules:

- A `high`/`critical` Dhwani event on any Aisle A unit should be followed by a BMS supply-air temperature rise in the served zone within 5–10 minutes. **Divergence (Dhwani alerts, BMS never moves)** → flag for reliability review; possible sensing artifact.
- **BMS drift without any Dhwani event** → fault is outside the CRAC boundary (chilled-water, damper) → route to SOP MECH-007, not this document.

### 18. Revision history

| Rev | Date | Change | Owner |
| --- | --- | --- | --- |
| 1.0 | 2026-05-04 | Initial issue at site commissioning | Site Reliability |
| 1.1 | 2026-06-02 | Added suppressed-transient class (§8.8) | Site Reliability |
| 1.2 | 2026-06-28 | Per-unit registry; aisle topology | Site Reliability |
| 2.0 | 2026-07-01 | Full restructure: architecture section (§5), pairing rules (§10.3), fleet events (§11), machine-readable Appendix A | Site Reliability |

---

## APPENDIX A — MACHINE-READABLE ACTION TABLE

This appendix is the canonical `(fault_code, severity) → action` source consumed by the monitoring system's grounding layer. It mirrors Section 8 exactly; Section 8 is authoritative in any conflict. The system may rephrase `action` text for the operator but may not alter its content, response time, or escalation.

```json
{
  "sop_id": "DHW-SOP-EDGE-BLR-01",
  "revision": "2.0",
  "site": "EDGE-BLR-01",
  "tiers": {
    "FAN-01": "T1", "FAN-02": "T1", "FAN-03": "T1", "FAN-04": "T1",
    "FAN-05": "T2", "FAN-06": "T2", "FAN-07": "T2", "FAN-08": "T2"
  },
  "pairs": {
    "FAN-05": "FAN-06", "FAN-06": "FAN-05",
    "FAN-07": "FAN-08", "FAN-08": "FAN-07"
  },
  "zones": {
    "FAN-01": "A1", "FAN-02": "A2", "FAN-03": "A3", "FAN-04": "A4",
    "FAN-05": "B-West", "FAN-06": "B-West", "FAN-07": "B-East", "FAN-08": "B-East"
  },
  "response_time_hours": {
    "T1": {"watch": null, "medium": 8, "high": 0, "critical": 0},
    "T2": {"watch": null, "medium": 24, "high": 24, "critical": 0}
  },
  "actions": {
    "bearing_wear": {
      "watch":    {"action": "Log drift against commissioning signature. Cross-check BMS supply-air trend for the served zone. No physical intervention.", "sop_ref": "8.1"},
      "medium":   {"action": "Inspect drive-end bearing and belt tension within the response window. Check filter differential pressure. Record findings on the ticket.", "sop_ref": "8.1"},
      "high":     {"action": "Schedule bearing replacement within the response window. Order bearing SKF 6208-2RS1 from stores immediately. T1 units: do not wait for shift boundary.", "sop_ref": "8.1"},
      "critical": {"action": "Stop the unit per LOTO. T1 units: deploy portable spot cooling to the served zone within 15 minutes; confirm NOC tenant notification per SLA. Do not restart until bearing replaced and shaft runout verified below 0.05 mm TIR.", "sop_ref": "8.1"}
    },
    "imbalance": {
      "watch":    {"action": "Note in shift log. No action.", "sop_ref": "8.2"},
      "medium":   {"action": "Visually inspect blades at next planned stop; clean if fouled. Check filter integrity upstream.", "sop_ref": "8.2"},
      "high":     {"action": "Stop unit at earliest safe opportunity within the response window; clean or balance the rotor; verify no consequential bearing damage before return to service.", "sop_ref": "8.2"},
      "critical": {"action": "Stop immediately. Do not restart until the rotor is inspected, corrected, and the unit re-baselined.", "sop_ref": "8.2"}
    },
    "belt_slip_or_wear": {
      "watch":    {"action": "Log. Check tension at next handover.", "sop_ref": "8.3"},
      "medium":   {"action": "Tension-check against reference; inspect for cracking or glazing; re-tension or replace as indicated.", "sop_ref": "8.3"},
      "high":     {"action": "Replace belt DC-BELT-A within the response window; verify sheave alignment and wear at the same visit.", "sop_ref": "8.3"},
      "critical": {"action": "Stop unit; belt failure imminent; replace before restart. Reinstall guard before re-energizing.", "sop_ref": "8.3"}
    },
    "electrical_fault": {
      "watch":    {"action": "Log. Verify supply voltage and current balance at next opportunity.", "sop_ref": "8.4"},
      "medium":   {"action": "Measure phase-current balance and insulation resistance; compare against commissioning values; record on ticket.", "sop_ref": "8.4"},
      "high":     {"action": "Stop unit within the response window; perform full electrical test (IR, PI); consult motor OEM before return to service.", "sop_ref": "8.4"},
      "critical": {"action": "Stop and isolate. Certified electrician only. Fault may progress to winding failure or ground fault.", "sop_ref": "8.4"}
    },
    "airflow_obstruction": {
      "watch":    {"action": "Visual check at next walk-through.", "sop_ref": "8.5"},
      "medium":   {"action": "Clear obstruction within the response window; inspect filter mounting; verify airflow restored via supply-air temperature recovery.", "sop_ref": "8.5"},
      "high":     {"action": "Clear immediately; verify no debris ingested into the blower; inspect blades before releasing the ticket.", "sop_ref": "8.5"},
      "critical": {"action": "Stop unit if debris has entered the blower housing; inspect and clear per LOTO before restart.", "sop_ref": "8.5"}
    },
    "mounting_looseness": {
      "watch":    {"action": "Log; torque-check at next handover.", "sop_ref": "8.6"},
      "medium":   {"action": "Torque all mounting fasteners to specification; inspect anti-vibration mounts for compression set.", "sop_ref": "8.6"},
      "high":     {"action": "Full mounting audit within the response window; replace failed mounts; re-torque per torque map; re-learn the unit's vibration baseline after intervention.", "sop_ref": "8.6"},
      "critical": {"action": "Stop unit; do not restart until the mounting is corrected and consequential damage ruled out.", "sop_ref": "8.6"}
    },
    "sensor_or_node_fault": {
      "watch":    {"action": "Confirm node heartbeat on the hub; power-cycle the node remotely if supported.", "sop_ref": "8.7"},
      "medium":   {"action": "Physically inspect the node and mounting within the response window; reseat power and network; verify plausible readings return.", "sop_ref": "8.7"},
      "high":     {"action": "Replace node from spares (staging S1) within the response window; re-learn baseline; until restored, add the unit to the hourly manual walk-through checklist.", "sop_ref": "8.7"},
      "critical": {"action": "Not applicable — sensor faults cap at high.", "sop_ref": "8.7"}
    },
    "suppressed_transient": {
      "any": {"action": "No maintenance action. Logged for audit. Escalate to reliability engineering only if suppression rate exceeds 30 events/hour sustained on a single unit.", "sop_ref": "8.8"}
    }
  },
  "pairing_rules": {
    "solo_operation_limit_hours": 72,
    "sister_escalation_when_pair_stressed": "+1 severity tier",
    "correlated_window_seconds": 60
  }
}
```

---

*End of document DHW-SOP-EDGE-BLR-01 rev 2.0.*
