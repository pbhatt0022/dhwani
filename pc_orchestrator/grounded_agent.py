"""
grounded_agent.py — Grounded ticket generation + judge Q&A via Phi-4-mini.

Architecture (maker-checker, grounded by sop_rag):

  fusion event ──► sop_rag.get_action()          DETERMINISTIC action (never SLM)
        │                 │
        │                 ▼
        └────────► sop_rag.retrieve_for_event()  grounded context chunks
                          │
                          ▼
                   MAKER  (Phi-4-mini): writes the operator-facing ticket
                          │              sentence USING ONLY the SOP action +
                          │              retrieved chunks. Cites §refs.
                          ▼
                   CHECKER (Phi-4-mini, 2nd pass): verifies every factual
                          │              claim in the maker's text appears in
                          │              the provided context. PASS/FAIL.
                          ▼
                   PASS → rich ticket text     FAIL/timeout → verbatim SOP
                                                action text (always safe)

The SLM NEVER decides the maintenance policy. It rephrases and contextualizes
a policy that was selected deterministically. If anything fails — model down,
slow, or checker rejects — the ticket ships with the raw SOP action verbatim.
The demo can never be blocked by the SLM.

Model serving — Phi-4-mini on the Snapdragon X AI PC:
  Option A (recommended): Microsoft Foundry Local — `foundry model run phi-4-mini`
     exposes an OpenAI-compatible endpoint; NPU-accelerated via ONNX Runtime QNN.
  Option B: onnxruntime-genai with the phi-4-mini QNN build, wrapped in any
     OpenAI-compatible shim.
  Option C (phone): Phi-4-mini via NexaSDK/ExecuTorch on the handset, exposed
     over the hotspot. Same client code — just change BASE_URL.
This module only assumes an OpenAI-style /v1/chat/completions endpoint.
Set DHWANI_SLM_URL and DHWANI_SLM_MODEL env vars to point at it.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request

from .sop_rag import get_action

# Same serving stack as the voicebot brain (slm_agent.py): Ollama exposes an
# OpenAI-compatible /v1 endpoint, so with no config at all both agents share
# the one local phi4-mini. Set DHWANI_SLM_URL to switch to Foundry Local /
# onnxruntime-genai / a phone-hosted endpoint without touching code.
_OLLAMA = os.environ.get("OLLAMA_URL", "http://localhost:11434")
BASE_URL = os.environ.get("DHWANI_SLM_URL", f"{_OLLAMA}/v1")
MODEL = (os.environ.get("DHWANI_SLM_MODEL")
         or os.environ.get("OLLAMA_MODEL") or "phi4-mini")
TIMEOUT_S = float(os.environ.get("DHWANI_SLM_TIMEOUT", "10"))


def _slm_disabled() -> bool:
    return os.environ.get("DHWANI_SLM", "").lower() in ("off", "0", "false")

# ---------------------------------------------------------------------------
# Minimal OpenAI-compatible chat client (stdlib only — no new dependencies)
# ---------------------------------------------------------------------------

def _chat(messages: list[dict], max_tokens: int = 220,
          temperature: float = 0.1) -> str:
    body = json.dumps({
        "model": MODEL,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }).encode()
    req = urllib.request.Request(
        f"{BASE_URL}/chat/completions", data=body,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        data = json.loads(resp.read())
    return data["choices"][0]["message"]["content"].strip()


# ---------------------------------------------------------------------------
# MAKER — writes the ticket sentence, grounded
# ---------------------------------------------------------------------------

MAKER_SYSTEM = """You are the ticket writer for an industrial condition-monitoring system at an edge data centre. You write ONE short operator-facing paragraph (2-4 sentences) for a maintenance ticket.

HARD RULES — violating any of these makes the output unusable:
1. The REQUIRED ACTION text given to you is site policy. Include its full meaning. You may rephrase for flow but may NOT change, soften, add to, or omit any step, time limit, part number, or escalation in it.
2. Every other statement you make must be traceable to the CONTEXT sections provided. Do not use outside knowledge. Do not speculate about causes not listed.
3. Cite SOP sections inline like (SOP §8.1) for each claim.
4. No greetings, no markdown, no bullet points. Plain sentences an on-shift technician reads in five seconds.
5. Do NOT hallucinate, do NOT make up clauses.
6. Stricty refer to the RAG system and reason as to which of them fit the use case based on analysis metrics received. 
7. Write in {language}."""

MAKER_USER = """EVENT:
- unit: {unit_id} (zone {zone}, tier {tier})
- fault code: {fault_code}
- severity: {severity}
- evidence: {evidence}

REQUIRED ACTION (site policy, include fully): "{action}" (SOP §{sop_ref})

CONTEXT (the only permitted knowledge source):
{context}

Write the ticket paragraph now."""


def _format_context(chunks: list[dict], budget_chars: int = 3500) -> str:
    parts, used = [], 0
    for c in chunks:
        t = c["text"][: max(0, budget_chars - used)]
        if not t:
            break
        parts.append(t)
        used += len(t)
    return "\n---\n".join(parts)


# ---------------------------------------------------------------------------
# CHECKER — verifies the maker stayed inside the context
# ---------------------------------------------------------------------------

CHECKER_SYSTEM = """You are a strict verification auditor. You receive a DRAFT ticket paragraph, the REQUIRED ACTION it must contain, and the CONTEXT it was allowed to use.

Answer with EXACTLY one line:
PASS: <ten-word reason it is faithful to the action and context>
or
FAIL: <ten-word reason>

FAIL if ANY of these hold:
- the draft omits or alters any step, time limit, part number, or escalation from the REQUIRED ACTION
- the draft asserts any fact (cause, number, procedure, location) not present in the CONTEXT
- evidence of the ananlysis is contrary to the clause fetched
- the draft recommends any action beyond the REQUIRED ACTION"""

CHECKER_USER = """REQUIRED ACTION: "{action}"

CONTEXT:
{context}

DRAFT:
{draft}"""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_ticket_text(index, appendix, *, unit_id: str, fault_code: str,
                         severity: str, evidence: str,
                         language: str = "English") -> dict:
    """Returns {"text", "grounded", "sop_ref", "path"} where path is one of
    slm_checked | slm_unchecked_rejected | fallback_verbatim."""
    entry = get_action(appendix, fault_code, severity)   # raises if unknown — by design
    action, sop_ref = entry["action"], entry["sop_ref"]
    tier = appendix["tiers"].get(unit_id, "?")
    zone = appendix["zones"].get(unit_id, "?")

    verbatim = (f"[{unit_id} · {severity.upper()} · {fault_code}] "
                f"{action} (SOP §{sop_ref})")

    chunks = index.retrieve_for_event(fault_code, unit_id, severity)
    context = _format_context(chunks)

    if _slm_disabled():
        return {"text": verbatim, "grounded": True, "sop_ref": sop_ref,
                "path": "fallback_verbatim", "error": "DHWANI_SLM=off"}
    try:
        draft = _chat([
            {"role": "system", "content": MAKER_SYSTEM.format(language=language)},
            {"role": "user", "content": MAKER_USER.format(
                unit_id=unit_id, zone=zone, tier=tier, fault_code=fault_code,
                severity=severity, evidence=evidence, action=action,
                sop_ref=sop_ref, context=context)},
        ])
        verdict = _chat([
            {"role": "system", "content": CHECKER_SYSTEM},
            {"role": "user", "content": CHECKER_USER.format(
                action=action, context=context, draft=draft)},
        ], max_tokens=30, temperature=0.0)

        if verdict.strip().upper().startswith("PASS"):
            return {"text": draft, "grounded": True,
                    "sop_ref": sop_ref, "path": "slm_checked",
                    "maker_draft": draft, "checker_verdict": verdict.strip()}
        return {"text": verbatim, "grounded": True, "sop_ref": sop_ref,
                "path": "slm_unchecked_rejected",
                "maker_draft": draft, "checker_verdict": verdict.strip()}
    except Exception as e:
        return {"text": verbatim, "grounded": True, "sop_ref": sop_ref,
                "path": "fallback_verbatim", "error": f"{type(e).__name__}: {e}"}


QA_SYSTEM = """You answer questions about site EDGE-BLR-01's maintenance SOP for an on-site audience. Use ONLY the CONTEXT sections provided. Cite sections like (SOP §10.2). If the context does not contain the answer, say exactly: "That is not covered by the site SOP." Keep answers under 80 words. Answer in {language}."""


def answer_question(index, question: str, language: str = "English") -> dict:
    """Judge/operator Q&A over the SOP. Same grounding rules, free-text path."""
    chunks = index.retrieve(question, k=4)
    context = _format_context(chunks)
    if _slm_disabled():
        best = chunks[0] if chunks else None
        fallback = (f"(model off) Closest SOP section §{best['section_ref']}: "
                    f"{best['text'][:400]}" if best
                    else "(model off, no matching SOP section)")
        return {"text": fallback, "sections": [c["section_ref"] for c in chunks],
                "path": "fallback_retrieval_only", "error": "DHWANI_SLM=off"}
    try:
        answer = _chat([
            {"role": "system", "content": QA_SYSTEM.format(language=language)},
            {"role": "user",
             "content": f"CONTEXT:\n{context}\n\nQUESTION: {question}"},
        ], max_tokens=160)
        return {"text": answer, "sections": [c["section_ref"] for c in chunks],
                "path": "slm"}
    except Exception as e:
        best = chunks[0] if chunks else None
        fallback = (f"(model offline) Closest SOP section §{best['section_ref']}: "
                    f"{best['text'][:400]}" if best
                    else "(model offline, no matching SOP section)")
        return {"text": fallback, "sections": [c["section_ref"] for c in chunks],
                "path": "fallback_retrieval_only", "error": str(e)}


# ---------------------------------------------------------------------------
# Demo / smoke test
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # run from the repo root: python -m pc_orchestrator.grounded_agent
    from pathlib import Path

    from .sop_rag import load_grounding
    sop = Path(__file__).resolve().parent.parent / "docs" / "SOP_EDGE_BLR_01.md"
    index, appendix = load_grounding(str(sop))

    print("\n=== ticket: FAN-07 bearing_wear high ===")
    t = generate_ticket_text(
        index, appendix, unit_id="FAN-07", fault_code="bearing_wear",
        severity="high",
        evidence="vibration z=4.1 sigma sustained 3 windows; phone ROI diff 0.91 visible wobble")
    print(f"path={t['path']}\n{t['text']}")

    print("\n=== QA: why was FAN-03's spike suppressed? ===")
    q = answer_question(index, "why would a vibration spike on FAN-03 be suppressed?")
    print(f"path={q['path']} sections={q['sections']}\n{q['text']}")
