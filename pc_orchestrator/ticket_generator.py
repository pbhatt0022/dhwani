"""Maintenance ticket from a fusion alert, grounded in a tiny maintenance SOP."""
import itertools
import time

_counter = itertools.count(1)
_slm_npu_hook = None

SOP_ACTIONS = {
    "critical": {
        "section": "SOP 4.1",
        "title": "Immediate rotating-assembly shutdown",
        "action": "Stop the machine immediately, isolate power, and inspect the rotating assembly before restart.",
    },
    "high": {
        "section": "SOP 4.2",
        "title": "Rotating-assembly inspection",
        "action": "Likely rotating-assembly issue; check mounting, lubrication, and visible obstruction within 48h.",
    },
    "medium": {
        "section": "SOP 4.3",
        "title": "Next-shift inspection",
        "action": "Schedule inspection during the next shift and compare vibration trend against the healthy baseline.",
    },
    "watch": {
        "section": "SOP 4.4",
        "title": "Observation only",
        "action": "Keep monitoring; no maintenance action needed yet.",
    },
}


def set_slm_npu_hook(hook):
    """Optional hook: hook(ticket_context) -> {'recommended_action': str, 'inference_benchmark': dict}."""
    global _slm_npu_hook
    _slm_npu_hook = hook


def make_ticket(machine_id, fusion, timestamp):
    severity = fusion["severity"]
    sop = SOP_ACTIONS.get(severity, SOP_ACTIONS["watch"])
    action = f"{sop['action']} Per {sop['section']}."
    ticket = {
        "event_type": "ticket",
        "ticket_id": f"tkt_{next(_counter):04d}",
        "machine_id": machine_id,
        "timestamp": timestamp,
        "severity": severity,
        "confidence": fusion["confidence"],
        "recommended_action": action,
        "explanation": fusion["explanation"],
        "sop_reference": f"{sop['section']}: {sop['title']}",
        "action_grounding": "Grounded in SOP; SLM/NPU may only rewrite the wording.",
        "inference_benchmark": {
            "backend": "deterministic_sop",
            "slm_npu_used": False,
            "latency_ms": 0.0,
            "energy_mj": None,
        },
    }
    return _apply_slm_npu_hook(ticket, sop["section"])


def _apply_slm_npu_hook(ticket, sop_section):
    if _slm_npu_hook is None:
        return ticket
    started = time.perf_counter()
    try:
        result = _slm_npu_hook(dict(ticket)) or {}
    except Exception as exc:
        ticket["inference_benchmark"]["error"] = str(exc)
        return ticket
    action = result.get("recommended_action")
    if isinstance(action, str) and action.strip():
        action = action.strip()
        ticket["recommended_action"] = action if sop_section in action else f"{action} Per {sop_section}."
    ticket["inference_benchmark"] = {
        "backend": result.get("backend", "slm_npu"),
        "slm_npu_used": True,
        "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        "energy_mj": result.get("energy_mj"),
    }
    return ticket


if __name__ == "__main__":
    fusion = {"severity": "high", "confidence": 0.89, "explanation": "temp rising 7 IQR, power climbing"}
    ticket = make_ticket("pump_1", fusion, "2026-07-11T10:00:00+05:30")
    assert "SOP 4.2" in ticket["recommended_action"]
    assert not ticket["inference_benchmark"]["slm_npu_used"]

    set_slm_npu_hook(lambda ctx: {"recommended_action": "Likely rotating-assembly issue on Pump 1; inspect within 48h."})
    ticket = make_ticket("pump_1", fusion, "2026-07-11T10:00:01+05:30")
    assert "SOP 4.2" in ticket["recommended_action"]
    assert ticket["inference_benchmark"]["slm_npu_used"]
    print("ok  ticket_generator")
