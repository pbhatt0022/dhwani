"""Fusion logic (plan section 7). Pure functions -- no I/O, fully unit-testable."""

ALERT_SUSPICION = 0.70
VISION_CONFIRM = 0.60
VISION_NEGATIVE = 0.40
SUPPRESS_MAX_DURATION_S = 3.0


def mechanical_suspicion(vibration_score, audio_score=0.0, persistence_score=0.0):
    return 0.70 * vibration_score + 0.20 * audio_score + 0.10 * persistence_score


def fuse(vibration_score, vision_score=0.0, audio_score=0.0, persistence_score=0.0,
         anomaly_duration_s=999.0, vision_available=True):
    """Fuse the modalities into a decision dict: decision, severity, confidence, explanation."""
    suspicion = mechanical_suspicion(vibration_score, audio_score, persistence_score)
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
    else:
        decision, severity = "normal", "normal"
        confidence = round(1 - vibration_score, 2)
        explanation = "All signals within healthy baseline."

    modalities = ["vibration"]
    if audio_score > 0:
        modalities.append("audio")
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
