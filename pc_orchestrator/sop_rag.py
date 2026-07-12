"""
sop_rag.py — SOP grounding layer for Dhwani.

Chunks the site SOP (markdown), embeds it, stores it in ChromaDB, and
retrieves grounded context for the SLM ticket/QA layer.

Design:
  - Section-aware chunking: chunks follow the SOP's own header structure,
    so every chunk carries its section reference (e.g. "8.1") as metadata.
    Retrieved chunks can therefore be CITED in the generated ticket.
  - Two retrieval modes:
      retrieve(query)                 -> free-text semantic search (judge Q&A)
      retrieve_for_event(fault, unit) -> event-shaped retrieval (ticket path)
  - The machine-readable Appendix A JSON is parsed separately and exposed
    as a deterministic lookup (get_action). The SLM NEVER generates the
    action policy — it only rephrases/explains around it.

Runs fully offline. Embeddings use ChromaDB's default ONNX MiniLM model
(all-MiniLM-L6-v2 via onnxruntime) — no torch dependency, which matters
on the Snapdragon ARM64 PC where torch wheels are a gamble.
The first run downloads the small ONNX embedding model (~80 MB); do this
once at home and carry the cache (~/.cache/chroma/onnx_models) to the venue.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

# chromadb is imported lazily inside SopIndex and is OPTIONAL: on installs
# where it has no wheels (win_arm64 — the Snapdragon PC — most notably),
# SopIndex drops to a pure-Python in-memory store (_MiniCollection) and the
# whole grounding layer keeps working with zero extra dependencies.

# ---------------------------------------------------------------------------
# 1. Chunking — section-aware, follows the SOP's own structure
# ---------------------------------------------------------------------------

# Matches markdown headers like "### 8.1 `bearing_wear`" or "## 4. Physical topology"
_HEADER_RE = re.compile(r"^(#{2,4})\s+(.*)$", re.MULTILINE)
_SECTION_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")

MAX_CHUNK_CHARS = 1600   # split oversized sections into sub-chunks
OVERLAP_CHARS = 200      # sub-chunk overlap so sentences aren't cut context-free


@dataclass
class SopChunk:
    chunk_id: str
    text: str
    section_ref: str      # e.g. "8.1" — citable
    section_title: str    # e.g. "bearing_wear"
    part: str             # e.g. "PART III — SEVERITY AND FAULT TAXONOMY"
    metadata: dict = field(default_factory=dict)


def chunk_sop(markdown_text: str) -> list[SopChunk]:
    """Split the SOP markdown into section-aware chunks with citable refs."""
    matches = list(_HEADER_RE.finditer(markdown_text))
    chunks: list[SopChunk] = []
    current_part = "FRONT MATTER"

    for i, m in enumerate(matches):
        title = m.group(2).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(markdown_text)
        body = markdown_text[start:end].strip()

        if title.upper().startswith("PART"):
            current_part = title
            # PART headers have no body of their own worth indexing alone
            if not body:
                continue

        # Appendix A is the deterministic lookup (load_appendix), by design NOT
        # part of the vector store — §8 carries the same content in prose form
        if title.upper().startswith("APPENDIX"):
            continue

        num_match = _SECTION_NUM_RE.search(title)
        section_ref = num_match.group(1) if num_match else title[:24]
        clean_title = title.replace("`", "").strip()

        if not body:
            continue

        # Split oversized sections into overlapping sub-chunks
        if len(body) <= MAX_CHUNK_CHARS:
            pieces = [body]
        else:
            pieces, pos = [], 0
            while pos < len(body):
                pieces.append(body[pos: pos + MAX_CHUNK_CHARS])
                pos += MAX_CHUNK_CHARS - OVERLAP_CHARS

        for j, piece in enumerate(pieces):
            suffix = f"::{j}" if len(pieces) > 1 else ""
            fc_match = re.match(r"^\d+\.\d+\s+([a-z0-9_]+)$", clean_title)
            chunks.append(SopChunk(
                chunk_id=f"sop_{section_ref}{suffix}",
                # Prepend the header so the embedding "knows" its context
                text=f"[SOP §{section_ref} — {clean_title}]\n{piece}",
                section_ref=section_ref,
                section_title=clean_title,
                part=current_part,
                metadata={"fault_code": fc_match.group(1) if fc_match else ""},
            ))
    return chunks


# ---------------------------------------------------------------------------
# 2. Appendix A — deterministic action lookup (NOT part of the vector store)
# ---------------------------------------------------------------------------

def load_appendix(markdown_text: str) -> dict:
    """Extract and parse the machine-readable Appendix A JSON block."""
    m = re.search(r"```json\n(.*?)\n```", markdown_text, re.DOTALL)
    if not m:
        raise ValueError("Appendix A JSON block not found in SOP")
    return json.loads(m.group(1))


def get_action(appendix: dict, fault_code: str, severity: str) -> dict:
    """Deterministic (fault_code, severity) -> action. Raises on unknown keys —
    an unknown key means the fusion engine emitted something outside the SOP,
    which must fail loudly, not be papered over by the SLM."""
    fault = appendix["actions"][fault_code]
    entry = fault.get(severity) or fault.get("any")
    if entry is None:
        raise KeyError(f"No SOP action for ({fault_code}, {severity})")
    return entry  # {"action": ..., "sop_ref": ...}


# ---------------------------------------------------------------------------
# 3. Vector store — ChromaDB (persistent, offline)
# ---------------------------------------------------------------------------

class _HashingEmbedder:
    """Fully-offline fallback embedding function (no model download needed).

    Character n-gram hashing -> 384-dim vector. Weaker than MiniLM semantically,
    but deterministic, dependency-light, and good enough for a ~60-chunk corpus
    where section names and fault codes appear verbatim in queries.
    Used automatically if the MiniLM ONNX model isn't cached (e.g. no internet
    at the venue and the cache wasn't carried over).
    """

    DIM = 384

    def name(self) -> str:  # chromadb >= 0.5 identifies EFs by name
        return "dhwani_hashing_embedder"

    # chromadb 1.x EF interface
    def embed_query(self, input: list[str]) -> list[list[float]]:
        return self(input)

    def embed_documents(self, input: list[str]) -> list[list[float]]:
        return self(input)

    def __call__(self, input: list[str]) -> list[list[float]]:
        import hashlib
        import math
        out = []
        for text in input:
            vec = [0.0] * self.DIM
            toks = re.findall(r"[a-z0-9_]+", text.lower())
            grams = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
            for g in grams:
                h = int(hashlib.md5(g.encode()).hexdigest(), 16)
                vec[h % self.DIM] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


def _make_embedding_function():
    """Prefer Chroma's default MiniLM ONNX embedder; fall back to offline hashing.

    VENUE PREP: run this module once at home with internet so the MiniLM ONNX
    model caches to ~/.cache/chroma/onnx_models, then carry that folder to the
    venue on the USB stick along with the wheels."""
    try:
        from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2
        ef = ONNXMiniLM_L6_V2()
        ef(["warmup"])  # force model load/download NOW so failure is caught here
        print("[sop_rag] using MiniLM ONNX embeddings")
        return ef
    except Exception as e:  # no cache + no internet, or missing dep
        print(f"[sop_rag] MiniLM unavailable ({type(e).__name__}); "
              f"falling back to offline hashing embedder")
        return _HashingEmbedder()


class _MiniCollection:
    """chromadb-shaped in-memory store for when chromadb isn't installable —
    notably win_arm64 (the Snapdragon PC), where neither chromadb 1.x nor
    chroma-hnswlib ship wheels. Hashing embeddings + cosine distance over the
    ~40-chunk SOP corpus; rebuilt at startup (fast), no persistence needed.
    Implements only the sliver of the chromadb API that SopIndex uses."""

    def __init__(self, ef):
        self.ef = ef
        self.ids, self.docs, self.metas, self.vecs = [], [], [], []

    def count(self):
        return len(self.ids)

    def add(self, ids, documents, metadatas):
        self.ids += list(ids)
        self.docs += list(documents)
        self.metas += list(metadatas)
        self.vecs += self.ef(list(documents))

    def get(self, where=None):
        if where:
            (key, cond), = where.items()
            keep = [i for i, m in enumerate(self.metas) if m.get(key) == cond["$eq"]]
        else:
            keep = list(range(len(self.ids)))
        return {"ids": [self.ids[i] for i in keep],
                "documents": [self.docs[i] for i in keep],
                "metadatas": [self.metas[i] for i in keep]}

    def delete(self, ids):
        drop = set(ids)
        keep = [i for i, x in enumerate(self.ids) if x not in drop]
        for attr in ("ids", "docs", "metas", "vecs"):
            setattr(self, attr, [getattr(self, attr)[i] for i in keep])

    def query(self, query_texts, n_results=4):
        q = self.ef(query_texts)[0]
        # embedder output is L2-normalised, so cosine distance = 1 - dot product
        scored = sorted((1.0 - sum(a * b for a, b in zip(q, v)), i)
                        for i, v in enumerate(self.vecs))[:n_results]
        return {"documents": [[self.docs[i] for _, i in scored]],
                "metadatas": [[self.metas[i] for _, i in scored]],
                "distances": [[round(d, 6) for d, _ in scored]]}


class SopIndex:
    def __init__(self, persist_dir: str = "./chroma_sop"):
        try:
            import chromadb
            self.client = chromadb.PersistentClient(path=persist_dir)
            self.collection = self.client.get_or_create_collection(
                name="dhwani_sop",
                metadata={"hnsw:space": "cosine"},
                embedding_function=_make_embedding_function(),
            )
            self.backend = "chromadb"
        except ImportError:
            print("[sop_rag] chromadb not installed — using the pure-Python "
                  "in-memory store (hashing embeddings)")
            self.collection = _MiniCollection(_HashingEmbedder())
            self.backend = "python"

    def build(self, chunks: list[SopChunk], force: bool = False) -> int:
        """Index chunks. Skips if already built (same count) unless force."""
        if not force and self.collection.count() == len(chunks):
            return self.collection.count()
        if force and self.collection.count() > 0:
            existing = self.collection.get()["ids"]
            if existing:
                self.collection.delete(ids=existing)
        self.collection.add(
            ids=[c.chunk_id for c in chunks],
            documents=[c.text for c in chunks],
            metadatas=[{
                "section_ref": c.section_ref,
                "section_title": c.section_title,
                "part": c.part,
                "fault_code": c.metadata.get("fault_code", ""),
            } for c in chunks],
        )
        return self.collection.count()

    def retrieve(self, query: str, k: int = 4) -> list[dict]:
        """Free-text semantic retrieval — used for judge Q&A."""
        res = self.collection.query(query_texts=[query], n_results=k)
        out = []
        for doc, meta, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0]):
            out.append({"text": doc, "section_ref": meta["section_ref"],
                        "section_title": meta["section_title"], "distance": round(dist, 4)})
        return out

    def retrieve_for_event(self, fault_code: str, unit_id: str,
                           severity: str, k: int = 5) -> list[dict]:
        """Event-shaped HYBRID retrieval for the ticket path.

        Guarantees (by metadata match, not similarity) that the fault code's
        own SOP section is included, then fills the remaining slots with
        semantic hits for unit/tier/response context. Semantic search alone
        can rank the registry above the fault section; the ticket must always
        see both."""
        guaranteed = self.collection.get(
            where={"fault_code": {"$eq": fault_code}},
        )
        out = [{"text": doc, "section_ref": meta["section_ref"],
                "section_title": meta["section_title"], "distance": 0.0}
               for doc, meta in zip(guaranteed["documents"], guaranteed["metadatas"])]
        seen = {r["text"] for r in out}

        query = (f"{fault_code.replace('_', ' ')} on unit {unit_id} severity {severity} "
                 f"response time escalation zone criticality pairing safety")
        for r in self.retrieve(query, k=k):
            if r["text"] not in seen and len(out) < k + len(seen):
                out.append(r)
        return out[:k + 1]


# ---------------------------------------------------------------------------
# 4. Wiring helper
# ---------------------------------------------------------------------------

def load_grounding(sop_path: str, persist_dir: str = "./chroma_sop"):
    """One call: returns (index, appendix). Use at hub startup."""
    text = Path(sop_path).read_text(encoding="utf-8")
    chunks = chunk_sop(text)
    index = SopIndex(persist_dir)
    n = index.build(chunks)
    appendix = load_appendix(text)
    print(f"[sop_rag] indexed {n} chunks from {sop_path}; "
          f"{len(appendix['actions'])} fault codes in Appendix A")
    return index, appendix


if __name__ == "__main__":
    import sys
    default_sop = Path(__file__).resolve().parent.parent / "docs" / "SOP_EDGE_BLR_01.md"
    sop = sys.argv[1] if len(sys.argv) > 1 else str(default_sop)
    index, appendix = load_grounding(sop)

    print("\n--- deterministic lookup: (bearing_wear, high) ---")
    print(get_action(appendix, "bearing_wear", "high"))

    print("\n--- event retrieval: bearing_wear on FAN-07, high ---")
    for r in index.retrieve_for_event("bearing_wear", "FAN-07", "high"):
        print(f"  §{r['section_ref']:>6}  d={r['distance']:.3f}  {r['section_title'][:60]}")

    print("\n--- free-text: 'what happens when the phone battery is low?' ---")
    for r in index.retrieve("what happens when the technician phone battery is low"):
        print(f"  §{r['section_ref']:>6}  d={r['distance']:.3f}  {r['section_title'][:60]}")
