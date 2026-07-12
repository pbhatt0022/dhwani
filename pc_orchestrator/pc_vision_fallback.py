"""PC-webcam visual confirmation — same ROI-diff logic and event schema as the phone.

cv2 is importable-optional (plan section 11.2): if OpenCV or the webcam is missing,
we fall back to a clearly-labeled simulated confirmation so the placement-switch
demo (Scene 4) never dies on the ARM64 PC.
"""
try:
    import cv2
except ImportError:
    cv2 = None

_reference = None
SCALE = 5.0  # keep in sync with phone_web/camera_roi.js


def _grab_roi():
    cap = cv2.VideoCapture(0)
    ok, frame = cap.read()
    cap.release()
    if not ok:
        return None
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    return gray[h // 5:4 * h // 5, w // 5:4 * w // 5].astype("float32")


def confirm(sensor_event, timestamp):
    global _reference
    score = reason = None
    if cv2 is not None:
        roi = _grab_roi()
        if roi is not None:
            if _reference is None or _reference.shape != roi.shape:
                _reference = roi  # first grab becomes the healthy reference
                score = 0.0
                reason = "PC webcam reference frame captured; nothing to compare yet"
            else:
                ratio = float(abs(roi - _reference).mean()) / 255.0
                score = min(1.0, ratio * SCALE)
                reason = f"PC webcam ROI difference ratio {ratio:.3f}"
    if score is None:
        # ponytail: simulated fallback, disclosed in the event reason — becomes real by
        # pointing a USB webcam at the machine and installing opencv-python
        score = 0.75 if sensor_event.get("anomaly_score", 0) >= 0.85 else 0.15
        reason = "SIMULATED PC confirmation (no webcam/OpenCV available)"
    return {
        "event_id": sensor_event["event_id"],
        "machine_id": sensor_event["machine_id"],
        "timestamp": timestamp,
        "source_device": "snapdragon_ai_pc",
        "device_role": "visual_confirmation_node",
        "modality": "vision",
        "placement": "ai_pc",
        "vision_score": round(score, 2),
        "label": "visible_change" if score >= 0.6 else "no_visible_change",
        "status": "confirmed" if score >= 0.6 else "not_confirmed",
        "reason": reason,
    }
