"""SOP grounding layer: chunking, Appendix-A lookup, fault classification,
and the ticket fallback path. Deliberately chromadb-free — everything here
must pass on a bare install, mirroring how the hub degrades."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from pc_orchestrator import sop_rag, ticket_generator  # noqa: E402

SOP_PATH = pathlib.Path(__file__).resolve().parent.parent / "docs" / "SOP_EDGE_BLR_01.md"
SOP_TEXT = SOP_PATH.read_text(encoding="utf-8")


def test_chunking_is_section_aware():
    chunks = sop_rag.chunk_sop(SOP_TEXT)
    assert len(chunks) > 20
    refs = {c.section_ref for c in chunks}
    assert "8.1" in refs and "10.2" in refs  # fault taxonomy + T1 protocol citable
    bearing = [c for c in chunks if c.metadata.get("fault_code") == "bearing_wear"]
    assert bearing, "fault_code metadata must tag the §8.x sections"


def test_appendix_lookup_is_deterministic():
    appendix = sop_rag.load_appendix(SOP_TEXT)
    entry = sop_rag.get_action(appendix, "bearing_wear", "high")
    assert "SKF 6208-2RS1" in entry["action"] and entry["sop_ref"] == "8.1"
    # suppressed transients fall through to the severity-agnostic "any" entry
    assert sop_rag.get_action(appendix, "suppressed_transient", "watch")["sop_ref"] == "8.8"
    # every fusion severity a ticket can carry must resolve for every fault code
    for fault in appendix["actions"]:
        for sev in ("high", "critical"):
            assert sop_rag.get_action(appendix, fault, sev)["action"]


def test_classify_fault_rules():
    vib = lambda **f: {"features": f}  # noqa: E731
    assert ticket_generator.classify_fault(
        vib(dominant_frequency_hz=100.0, spectral_entropy=0.5, crest_factor=2.0)
    ) == "electrical_fault"
    assert ticket_generator.classify_fault(
        vib(dominant_frequency_hz=47.0, spectral_entropy=0.9, crest_factor=9.0)
    ) == "bearing_wear"
    assert ticket_generator.classify_fault(
        vib(dominant_frequency_hz=47.0, spectral_entropy=0.4, crest_factor=2.0)
    ) == "imbalance"
    assert ticket_generator.classify_fault(
        vib(dominant_frequency_hz=47.0, spectral_entropy=0.4),
        {"channel_flagged": "power_w"},
    ) == "electrical_fault"
    assert ticket_generator.classify_fault(None, None) == "bearing_wear"


def test_event_retrieval_guarantees_fault_section():
    """Hybrid retrieval must always include the fault's own §8.x chunk —
    works on either backend (chromadb or the pure-Python fallback store)."""
    import tempfile
    index = sop_rag.SopIndex(persist_dir=tempfile.mkdtemp(prefix="chroma_test_"))
    index.build(sop_rag.chunk_sop(SOP_TEXT))
    hits = index.retrieve_for_event("bearing_wear", "FAN-07", "high")
    assert any(h["section_ref"] == "8.1" for h in hits)
    free = index.retrieve("what happens when a T1 unit fails critically")
    assert free and all("section_ref" in h for h in free)


def test_ticket_without_grounding_matches_template():
    fusion = {"severity": "high", "confidence": 0.9, "explanation": "test"}
    t = ticket_generator.make_ticket("fan_03", fusion, "2026-07-11T10:00:00")
    assert t["generation_path"] == "template"
    assert t["recommended_action"] == ticket_generator.ACTIONS["high"]
    assert "sop_reference" not in t


def test_sop_unit_id_mapping():
    assert ticket_generator.sop_unit_id("fan_01") == "FAN-01"
    assert ticket_generator.sop_unit_id("fan_08") == "FAN-08"


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok  {name}")
