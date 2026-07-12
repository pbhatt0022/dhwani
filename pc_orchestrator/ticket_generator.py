"""Maintenance ticket from a fusion alert.

Two generation paths, best available wins:
  1. SOP-grounded (when the grounding layer is loaded): the fault is classified
     from detector evidence, the action comes from the SOP's Appendix A as a
     DETERMINISTIC lookup, and the maker-checker SLM (grounded_agent) rephrases
     it with inline SOP citations. Any failure ships the verbatim SOP action.
  2. Template (bare install, grounding unavailable): the original severity ->
     action table below, so a fresh clone with zero extra deps still tickets.

The ticket carries generation_path so the dashboard can show judges whether
they are looking at checked-SLM text or a fallback.
"""
import itertools

_counter = itertools.count(1)

ACTIONS = {
    "critical": "Stop the machine immediately and remove the obstruction near the rotating assembly.",
    "high": "Stop the fan and inspect obstruction near rotating assembly.",
    "medium": "Schedule an inspection within the next shift.",
    "watch": "Keep monitoring; no action needed yet.",
}

LINE_FREQ_HZ = 50.0  # Indian grid; 2x line frequency marks electrical faults


def sop_unit_id(machine_id: str) -> str:
    """Map hub machine ids onto the SOP asset registry (fan_01 -> FAN-01)."""
    return machine_id.upper().replace("_", "-")


def classify_fault(vib_event=None, hsp_event=None) -> str:
    """Starter rules mapping detector evidence onto the SOP §8 fault taxonomy.
    Order matters: the most specific spectral signatures first, broadband
    bearing wear as the default (the SOP's own catch-all for vibration)."""
    features = (vib_event or {}).get("features") or {}
    dominant = features.get("dominant_frequency_hz") or 0.0
    entropy = features.get("spectral_entropy")
    crest = features.get("crest_factor") or 0.0
    channel = (hsp_event or {}).get("channel_flagged")
    if channel == "power_w":
        return "electrical_fault"          # abnormal draw corroborated by hsp node
    if abs(dominant - 2 * LINE_FREQ_HZ) <= 5.0:
        return "electrical_fault"          # 2x line frequency (100 Hz) signature
    if crest >= 6.0:
        return "bearing_wear"              # impulsive impacts, not a smooth tone
    # narrowband tone at rotation speed; 0.75 covers both the simulator's fault
    # windows (entropy ~0.14) and the replay demo's synthetic events (0.71)
    if entropy is not None and entropy < 0.75 and dominant > 0:
        return "imbalance"
    return "bearing_wear"                  # broadband roughness / unknown shape


def make_ticket(machine_id, fusion, timestamp,
                vib_event=None, hsp_event=None, index=None, appendix=None):
    """Build the ticket event. Pass the grounding layer (index + appendix from
    sop_rag.load_grounding) to get SOP-grounded text; without it the template
    path runs exactly as before."""
    ticket = {
        "event_type": "ticket",
        "ticket_id": f"tkt_{next(_counter):04d}",
        "machine_id": machine_id,
        "timestamp": timestamp,
        "severity": fusion["severity"],
        "confidence": fusion["confidence"],
        "recommended_action": ACTIONS.get(fusion["severity"], ACTIONS["watch"]),
        "explanation": fusion["explanation"],
        "generation_path": "template",
        # maker-checker audit trail for the dashboard sidebar: what the maker
        # SLM drafted, what the checker ruled, and the final verdict
        "maker_checker": {"verdict": "fallback",
                          "reasoning": "SOP grounding not loaded — template "
                                       "action shipped without an SLM pass."},
    }
    if index is None or appendix is None:
        return ticket
    try:
        from . import grounded_agent
        fault_code = classify_fault(vib_event, hsp_event)
        evidence = "; ".join(filter(None, [
            fusion.get("explanation"),
            (vib_event or {}).get("reason"),
            (hsp_event or {}).get("reason"),
        ]))
        t = grounded_agent.generate_ticket_text(
            index, appendix,
            unit_id=sop_unit_id(machine_id),
            fault_code=fault_code,
            severity=fusion["severity"],
            evidence=evidence or "fusion alert")
        # verdict for the maker-checker sidebar: approved = checker PASSed the
        # maker's draft; rejected = checker FAILed it (verbatim SOP shipped);
        # fallback = the SLM never ran (model down / disabled)
        verdict = {"slm_checked": "approved",
                   "slm_unchecked_rejected": "rejected"}.get(t["path"], "fallback")
        reasoning = (t.get("checker_verdict")
                     or t.get("error")
                     or "SLM unavailable — verbatim SOP action shipped.")
        ticket.update(
            recommended_action=t["text"],
            generation_path=t["path"],
            sop_reference=t["sop_ref"],
            fault_code=fault_code,
            maker_checker={"verdict": verdict, "reasoning": reasoning,
                           "maker_draft": t.get("maker_draft"),
                           "final_text": t["text"]},
        )
    except Exception as exc:  # grounding must never block a ticket
        print(f"[ticket] SOP grounding failed ({exc}); template action kept")
        ticket["maker_checker"] = {"verdict": "fallback",
                                   "reasoning": f"grounding error: {exc}"}
    return ticket
