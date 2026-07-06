"""Maintenance ticket from a fusion alert. Template-based (LLM version is roadmap)."""
import itertools

_counter = itertools.count(1)

ACTIONS = {
    "critical": "Stop the machine immediately and remove the obstruction near the rotating assembly.",
    "high": "Stop the fan and inspect obstruction near rotating assembly.",
    "medium": "Schedule an inspection within the next shift.",
    "watch": "Keep monitoring; no action needed yet.",
}


def make_ticket(machine_id, fusion, timestamp):
    return {
        "event_type": "ticket",
        "ticket_id": f"tkt_{next(_counter):04d}",
        "machine_id": machine_id,
        "timestamp": timestamp,
        "severity": fusion["severity"],
        "confidence": fusion["confidence"],
        "recommended_action": ACTIONS.get(fusion["severity"], ACTIONS["watch"]),
        "explanation": fusion["explanation"],
    }
