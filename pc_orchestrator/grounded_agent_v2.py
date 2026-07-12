from __future__ import annotations

from .sop_rag import get_action
from .grounded_agent import _chat, _format_context, CHECKER_SYSTEM, CHECKER_USER

MAKER_SYSTEM_V2 = """You are the ticket writer for an industrial condition-monitoring system at an edge data centre. You write ONE short operator-facing paragraph (2-5 sentences) for a maintenance ticket.

HARD RULES — violating any of these makes the output unusable:
1. The REQUIRED ACTION is site policy. Include its full meaning. You may rephrase for flow but may NOT change, soften, add to, or omit any step, time limit, part number, or escalation in it.
2. The SOP CONTEXT is authoritative (rules, definitions, procedures). You may cite it and use its facts. Cite as (SOP §X.Y).
3. PAST RESOLUTIONS are informative history from previous fixes on this unit. You may reference them briefly to help the technician, but they are NOT policy. Never present a past resolution's approach as a recommendation. If a past resolution deviated from the SOP, note it as a caution, never as a suggestion to repeat.
4. If NO past resolutions are provided, do not mention them or invent any.
5. Cite sources inline: (SOP §X.Y) for SOP, (past res <id>) for past resolutions.
6. No greetings, no markdown, no bullet points. Plain sentences a technician reads in five seconds.
7. Write in {language}."""

MAKER_USER_V2 = """EVENT:
- unit: {unit_id} (zone {zone}, tier {tier})
- fault code: {fault_code}
- severity: {severity}
- evidence: {evidence}

REQUIRED ACTION (site policy, include fully): \"{action}\" (SOP §{sop_ref})

SOP CONTEXT (binding — cite as SOP §X.Y):
{sop_context}

PAST RESOLUTIONS (history — cite as past res <id>, never as policy):
{res_context}

Write the ticket paragraph now."""


def generate_ticket_text_v2(sop_index, appendix, resolution_store, *, unit_id: str,
                            fault_code: str, severity: str, evidence: str,
                            language: str = "English") -> dict:
    entry = get_action(appendix, fault_code, severity)
    action, sop_ref = entry["action"], entry["sop_ref"]
    tier = appendix["tiers"].get(unit_id, "?")
    zone = appendix["zones"].get(unit_id, "?")
    verbatim = f"[{unit_id} · {severity.upper()} · {fault_code}] {action} (SOP §{sop_ref})"
    sop_chunks = sop_index.retrieve_for_event(fault_code, unit_id, severity)
    res_hits = resolution_store.retrieve_for_event(fault_code=fault_code, unit_id=unit_id, k=2)
    sop_context = _format_context(sop_chunks, budget_chars=2500)
    res_context = "\n---\n".join(f"[{h['resolution_id']}] {h['text']}" for h in res_hits) if res_hits else "(none — this is the first recorded event of this kind on this unit)"
    try:
        draft = _chat([
            {"role": "system", "content": MAKER_SYSTEM_V2.format(language=language)},
            {"role": "user", "content": MAKER_USER_V2.format(unit_id=unit_id, zone=zone, tier=tier, fault_code=fault_code, severity=severity, evidence=evidence, action=action, sop_ref=sop_ref, sop_context=sop_context, res_context=res_context)},
        ])
        checker_context = f"=== SOP ===\n{sop_context}\n\n=== PAST RESOLUTIONS ===\n{res_context}"
        verdict = _chat([
            {"role": "system", "content": CHECKER_SYSTEM},
            {"role": "user", "content": CHECKER_USER.format(action=action, context=checker_context, draft=draft)},
        ], max_tokens=30, temperature=0.0)
        if verdict.strip().upper().startswith("PASS"):
            return {"text": draft, "grounded": True, "sop_ref": sop_ref, "path": "slm_checked", "used_resolutions": [h["resolution_id"] for h in res_hits]}
        return {"text": verbatim, "grounded": True, "sop_ref": sop_ref, "path": "slm_rejected", "checker_verdict": verdict.strip(), "used_resolutions": []}
    except Exception as exc:
        return {"text": verbatim, "grounded": True, "sop_ref": sop_ref, "path": "fallback_verbatim", "error": f"{type(exc).__name__}: {exc}", "used_resolutions": []}