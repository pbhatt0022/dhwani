# Dhwani grounding layer - SOP-grounded tickets

## Files

- [SOP_EDGE_BLR_01.md](SOP_EDGE_BLR_01.md): canonical site SOP and policy source.
- [sop_rag.py](../pc_orchestrator/sop_rag.py): chunking, pure-Python retrieval, Appendix-A parser.
- [grounded_agent.py](../pc_orchestrator/grounded_agent.py): maker-checker ticket writer + SOP Q&A.
- [ticket_generator.py](../pc_orchestrator/ticket_generator.py): evidence-to-taxonomy rules and grounded/template ticket assembly.

## Architecture

```text
fusion event -> get_action(fault, severity)      deterministic policy lookup
            -> retrieve_for_event(fault, unit)   fault section guaranteed + search context
            -> maker SLM drafts ticket paragraph
            -> checker SLM audits draft vs context
            -> failure anywhere returns verbatim SOP action
```

Anti-hallucination stack:

1. Policy is a dict lookup from Appendix A, not generation.
2. Maker sees only retrieved SOP chunks and must cite section refs.
3. Checker audits the draft against the same context.
4. Any failure returns verbatim SOP text.

## Hub wiring

- `api_server.py` builds the SOP index in a background thread at startup.
- On `maintenance_alert`, `_fuse` calls `ticket_generator.make_ticket(...)` with the latest events and grounding handles.
- Ticket events include `fault_code`, `sop_reference`, and `generation_path`.
- `POST /api/ask` answers SOP questions with section citations.

## Setup

No extra dependencies are required. `SopIndex` uses a built-in hashing embedder and cosine search over the small SOP corpus, rebuilt at startup.

```bash
python -m pc_orchestrator.sop_rag
python -m pc_orchestrator.grounded_agent
```

## Serving the SLM

- Ollama default: `ollama pull phi4-mini`.
- Foundry Local: run the model and set `DHWANI_SLM_URL=http://localhost:<port>/v1`.
- Phone-hosted model: set `DHWANI_SLM_URL` to the phone endpoint.

Env vars: `DHWANI_SLM_URL`, `DHWANI_SLM_MODEL`, `DHWANI_SLM_TIMEOUT`, `DHWANI_SLM=off`.

## Demo talking points

- The SLM can rephrase policy, but policy comes from Appendix A.
- Every generated ticket cites SOP sections.
- If the model is down, tickets still ship as verbatim SOP actions.
