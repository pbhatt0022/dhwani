# Dhwani grounding layer — RAG over the site SOP + maker-checker SLM tickets

## Files
- [SOP_EDGE_BLR_01.md](SOP_EDGE_BLR_01.md) — the canonical site SOP (source of ALL policy)
- [sop_rag.py](../pc_orchestrator/sop_rag.py) — chunking, embedding, ChromaDB index,
  hybrid retrieval, Appendix-A parser
- [grounded_agent.py](../pc_orchestrator/grounded_agent.py) — maker-checker ticket
  writer + SOP Q&A (any OpenAI-compatible endpoint; Ollama phi4-mini by default)
- [ticket_generator.py](../pc_orchestrator/ticket_generator.py) — `classify_fault`
  evidence→taxonomy rules and the grounded/template ticket assembly

## Architecture
```
fusion event ─► get_action(fault, severity)      DETERMINISTIC — SLM never picks policy
      │               │
      └► retrieve_for_event(fault, unit, sev)    hybrid: fault §8.x guaranteed + semantic
                      │
                      ▼
              MAKER (SLM) writes ticket paragraph, cites §refs
                      ▼
              CHECKER (SLM) audits draft vs context → PASS/FAIL
                      ▼
        PASS → rich text     FAIL / model down / timeout → verbatim SOP action
```
Anti-hallucination stack (defense in depth):
1. Policy is a dict lookup (Appendix A), not generation
2. Maker sees ONLY retrieved SOP chunks, hard instruction to stay inside them
3. Checker pass audits the draft against the same context
4. Any failure anywhere → verbatim SOP text ships (demo can never be blocked)

## How it is wired into the hub
- `api_server.py` startup builds/loads the index in a background thread
  (`_load_grounding_blocking`; persist dir `chroma_sop/` at the repo root).
  chromadb missing → the hub logs it and runs exactly as before (template tickets).
- On `maintenance_alert`, `_fuse` calls `ticket_generator.make_ticket(...)` with the
  latest vibration + heat/sound/power events and the grounding handles. The ticket
  event gains `fault_code`, `sop_reference`, and `generation_path`
  (`slm_checked | slm_unchecked_rejected | fallback_verbatim | template`) — both
  dashboards display the SOP §ref, and the control-room ticket tile shows whether
  the text is checked-SLM or verbatim SOP.
- `POST /api/ask` `{"text": ..., "language"?: "hi"}` answers policy questions from
  the SOP with §-citations (broadcast as a `sop_qa` event). This complements
  `POST /api/voicebot/ask`, which answers from LIVE fleet state.
- `classify_fault` starter rules (evidence → SOP §8 taxonomy): hsp `power_w`
  flagged or a ~100 Hz (2× line frequency) dominant tone → `electrical_fault`;
  crest factor ≥ 6 (impulsive) → `bearing_wear`; narrowband low-entropy tone →
  `imbalance`; broadband/default → `bearing_wear`.
- Unit ids map `fan_01` → `FAN-01` to match the SOP asset registry.

## Setup
**Zero extra dependencies required.** `SopIndex` uses chromadb when installed and
otherwise a built-in pure-Python in-memory store (hashing embeddings + cosine
search — fine for the ~40-chunk corpus, rebuilt at startup in milliseconds).

**Snapdragon PC (win_arm64): chromadb has NO wheels** (verified July 11 on the
ARM64 machine — chromadb 1.x and chroma-hnswlib both lack win_arm64 builds, so
`pip install chromadb --only-binary :all:` fails). The pure-Python store is the
path there; don't burn venue time trying.

On x64 dev machines chromadb is a nice-to-have upgrade:
```bash
pip install chromadb --only-binary :all:
# first run with internet caches the MiniLM ONNX embedder (~80 MB) to
# ~/.cache/chroma/onnx_models; offline it falls back to the hashing embedder.
```
Smoke tests (either backend):
```bash
python -m pc_orchestrator.sop_rag          # index + retrieval smoke test
python -m pc_orchestrator.grounded_agent   # end-to-end ticket + QA smoke test
```

## Serving the SLM (pick one)
A. **Ollama** (default — same model the voicebot brain already uses):
   `ollama pull phi4-mini` — no config needed, the agent hits `OLLAMA_URL/v1`.
B. **Foundry Local on the Snapdragon PC** (NPU via ONNX Runtime QNN):
   `foundry model run phi-4-mini` → note the port →
   `set DHWANI_SLM_URL=http://localhost:<port>/v1` and
   `set DHWANI_SLM_MODEL=phi-4-mini`
C. **On the phone** via NexaSDK/ExecuTorch, served over the hotspot — same client,
   just point `DHWANI_SLM_URL` at the phone's IP.

Env vars: `DHWANI_SLM_URL` (default `OLLAMA_URL/v1` = http://localhost:11434/v1),
`DHWANI_SLM_MODEL` (default phi4-mini), `DHWANI_SLM_TIMEOUT` (default 10 s),
`DHWANI_SLM=off` disables generation (tickets ship verbatim SOP text — still
grounded, still cited).

## Demo talking points
- "The SLM can only rephrase policy, never write it — policy is a dict lookup."
- "Every sentence cites its SOP section; scroll to §8.1 and the text matches."
- "Kill the model mid-demo (we can) — tickets still ship, verbatim from the SOP."
- The ticket tile shows `SLM ✓ checked` vs `SOP verbatim` so judges SEE the
  maker-checker outcome live.

## Q&A examples (judge-facing)
```bash
curl -X POST http://localhost:8000/api/ask -H "Content-Type: application/json" \
     -d '{"text": "what happens when a T1 fan fails critically?"}'
curl -X POST http://localhost:8000/api/ask -H "Content-Type: application/json" \
     -d '{"text": "why would a vibration spike be suppressed?", "language": "hi"}'
```
