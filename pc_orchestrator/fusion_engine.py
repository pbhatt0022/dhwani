"""Fusion logic (plan section 7). Pure functions -- no I/O, fully unit-testable."""

ALERT_SUSPICION = 0.70
VISION_CONFIRM = 0.60
VISION_NEGATIVE = 0.40
SUPPRESS_MAX_DURATION_S = 3.0
HSP_STANDALONE_WATCH = 0.70   # heat/sound/power score that escalates on its own


def mechanical_suspicion(vibration_score, audio_score=0.0, persistence_score=0.0,
                         thermal_acoustic_power_score=0.0):
    """Vibration leads; audio and heat/sound/power corroborate. The heat/sound/power
    node also counts toward suspicion so a temp/power shift alongside vibration
    pushes a borderline case over the line."""
    base = 0.70 * vibration_score + 0.10 * persistence_score
    # audio and heat/sound/power corroborate on top, capped so they lift a
    # borderline vibration case over the line without dominating it
    corroboration = min(0.20, 0.20 * audio_score + 0.20 * thermal_acoustic_power_score)
    return base + corroboration


def fuse(vibration_score, vision_score=0.0, audio_score=0.0, persistence_score=0.0,
         anomaly_duration_s=999.0, vision_available=True,
         thermal_acoustic_power_score=0.0):
    """Fuse the modalities into a decision dict: decision, severity, confidence, explanation.

    thermal_acoustic_power_score is the Circuit Playground heat/sound/power node
    (Random Forest + rolling baseline). It corroborates vibration via suspicion,
    and can raise a watch on its own — a bearing can overheat or draw abnormal
    power before it rattles, and that early signal shouldn't be swallowed."""
    suspicion = mechanical_suspicion(vibration_score, audio_score, persistence_score,
                                     thermal_acoustic_power_score)
    visual_confirmed = vision_available and vision_score >= VISION_CONFIRM

    suppressed = (vision_available and vibration_score >= 0.70
                  and vision_score < VISION_NEGATIVE
                  and anomaly_duration_s < SUPPRESS_MAX_DURATION_S)

    if suppressed:
        decision, severity = "suppressed", "normal"
        confidence = round(0.6 + 0.4 * (1 - vision_score), 2)
        explanation = (f"Vibration spike detected, but visual confirmation was negative "
                       f"and the anomaly lasted only {anomaly_duration_s:.1f} seconds.")
    elif suspicion >= ALERT_SUSPICION and visual_confirmed:
        decision = "maintenance_alert"
        severity = "critical" if (persistence_score >= 1.0 and vision_score >= 0.9
                                  and vibration_score >= 0.9) else "high"
        confidence = round(0.5 * suspicion + 0.5 * vision_score, 2)
        explanation = "Mechanical anomaly detected by vibration and corroborated visually."
    elif suspicion >= ALERT_SUSPICION:
        decision = "watch"
        severity = "medium" if persistence_score >= 0.6 else "watch"
        confidence = round(suspicion, 2)
        explanation = ("Repeated vibration anomaly without visual confirmation — "
                       "escalating for review, not alerting.")
    elif vibration_score >= 0.5:
        decision, severity = "watch", "watch"
        confidence = round(vibration_score, 2)
        explanation = "Vibration drift above baseline; watching for persistence."
    elif thermal_acoustic_power_score >= HSP_STANDALONE_WATCH:
        decision, severity = "watch", "watch"
        confidence = round(thermal_acoustic_power_score, 2)
        explanation = ("Heat/sound/power anomaly without vibration — an early "
                       "thermal or electrical signal; watching for escalation.")
    else:
        decision, severity = "normal", "normal"
        confidence = round(1 - vibration_score, 2)
        explanation = "All signals within healthy baseline."

    modalities = ["vibration"]
    if audio_score > 0:
        modalities.append("audio")
    if thermal_acoustic_power_score > 0:
        modalities.append("thermal_acoustic_power")
    if vision_available:
        modalities.append("vision")
    return {
        "decision": decision,
        "severity": severity,
        "confidence": confidence,
        "false_alarm_suppressed": suppressed,
        "modalities_used": modalities,
        "explanation": explanation,
    }
