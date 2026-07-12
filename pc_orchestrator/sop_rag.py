"""SOP grounding for Dhwani.

Pure-Python on purpose: the corpus is tiny, and hashed token vectors are enough
to keep ticket generation grounded without shipping a vector DB.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

_HEADER_RE = re.compile(r"^(#{2,4})\s+(.*)$", re.MULTILINE)
_SECTION_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")
MAX_CHUNK_CHARS = 1600
OVERLAP_CHARS = 200


@dataclass
class SopChunk:
    chunk_id: str
    text: str
    section_ref: str
    section_title: str
    part: str
    metadata: dict = field(default_factory=dict)


def chunk_sop(markdown_text: str) -> list[SopChunk]:
    """Split SOP markdown into citable, section-aware chunks."""
    matches = list(_HEADER_RE.finditer(markdown_text))
    chunks: list[SopChunk] = []
    current_part = "FRONT MATTER"

    for i, match in enumerate(matches):
        title = match.group(2).strip()
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(markdown_text)
        body = markdown_text[start:end].strip()

        if title.upper().startswith("PART"):
            current_part = title
            if not body:
                continue
        if title.upper().startswith("APPENDIX") or not body:
            continue

        num_match = _SECTION_NUM_RE.search(title)
        section_ref = num_match.group(1) if num_match else title[:24]
        clean_title = title.replace("`", "").strip()
        fc_match = re.match(r"^\d+\.\d+\s+([a-z0-9_]+)$", clean_title)

        pieces = [body]
        if len(body) > MAX_CHUNK_CHARS:
            pieces, pos = [], 0
            while pos < len(body):
                pieces.append(body[pos: pos + MAX_CHUNK_CHARS])
                pos += MAX_CHUNK_CHARS - OVERLAP_CHARS

        for j, piece in enumerate(pieces):
            suffix = f"::{j}" if len(pieces) > 1 else ""
            chunks.append(SopChunk(
                chunk_id=f"sop_{section_ref}{suffix}",
                text=f"[SOP section {section_ref} - {clean_title}]\n{piece}",
                section_ref=section_ref,
                section_title=clean_title,
                part=current_part,
                metadata={"fault_code": fc_match.group(1) if fc_match else ""},
            ))
    return chunks


def load_appendix(markdown_text: str) -> dict:
    """Extract Appendix A's machine-readable JSON block."""
    match = re.search(r"```json\n(.*?)\n```", markdown_text, re.DOTALL)
    if not match:
        raise ValueError("Appendix A JSON block not found in SOP")
    return json.loads(match.group(1))


def get_action(appendix: dict, fault_code: str, severity: str) -> dict:
    """Deterministic (fault_code, severity) -> action lookup."""
    fault = appendix["actions"][fault_code]
    entry = fault.get(severity) or fault.get("any")
    if entry is None:
        raise KeyError(f"No SOP action for ({fault_code}, {severity})")
    return entry


class _HashingEmbedder:
    DIM = 384

    def __call__(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vec = [0.0] * self.DIM
            toks = re.findall(r"[a-z0-9_]+", text.lower())
            grams = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
            for gram in grams:
                h = int(hashlib.md5(gram.encode()).hexdigest(), 16)
                vec[h % self.DIM] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


class _SopStore:
    def __init__(self):
        self.embed = _HashingEmbedder()
        self.ids: list[str] = []
        self.docs: list[str] = []
        self.metas: list[dict] = []
        self.vecs: list[list[float]] = []

    def clear(self) -> None:
        self.ids.clear()
        self.docs.clear()
        self.metas.clear()
        self.vecs.clear()

    def add(self, ids: list[str], documents: list[str], metadatas: list[dict]) -> None:
        self.ids.extend(ids)
        self.docs.extend(documents)
        self.metas.extend(metadatas)
        self.vecs.extend(self.embed(documents))

    def by_fault(self, fault_code: str) -> list[dict]:
        return [self._row(i, 0.0) for i, meta in enumerate(self.metas)
                if meta.get("fault_code") == fault_code]

    def search(self, query: str, k: int) -> list[dict]:
        if not self.docs:
            return []
        q = self.embed([query])[0]
        scored = sorted((1.0 - sum(a * b for a, b in zip(q, v)), i)
                        for i, v in enumerate(self.vecs))[:k]
        return [self._row(i, dist) for dist, i in scored]

    def _row(self, i: int, distance: float) -> dict:
        meta = self.metas[i]
        return {
            "text": self.docs[i],
            "section_ref": meta["section_ref"],
            "section_title": meta["section_title"],
            "distance": round(distance, 4),
        }


class SopIndex:
    def __init__(self, persist_dir: str = "./chroma_sop"):
        self.persist_dir = persist_dir
        self.store = _SopStore()
        self.backend = "python"

    def build(self, chunks: list[SopChunk], force: bool = False) -> int:
        if self.store.docs and not force and len(self.store.docs) == len(chunks):
            return len(self.store.docs)
        self.store.clear()
        self.store.add(
            ids=[c.chunk_id for c in chunks],
            documents=[c.text for c in chunks],
            metadatas=[{
                "section_ref": c.section_ref,
                "section_title": c.section_title,
                "part": c.part,
                "fault_code": c.metadata.get("fault_code", ""),
            } for c in chunks],
        )
        return len(self.store.docs)

    def retrieve(self, query: str, k: int = 4) -> list[dict]:
        return self.store.search(query, k)

    def retrieve_for_event(self, fault_code: str, unit_id: str,
                           severity: str, k: int = 5) -> list[dict]:
        out = self.store.by_fault(fault_code)
        seen = {r["text"] for r in out}
        query = (f"{fault_code.replace('_', ' ')} on unit {unit_id} severity {severity} "
                 f"response time escalation zone criticality pairing safety")
        for row in self.retrieve(query, k=k):
            if row["text"] not in seen:
                out.append(row)
                seen.add(row["text"])
            if len(out) >= k + 1:
                break
        return out[:k + 1]


def load_grounding(sop_path: str, persist_dir: str = "./chroma_sop"):
    """Return (SopIndex, appendix) for hub startup."""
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
    print(get_action(appendix, "bearing_wear", "high"))
    for row in index.retrieve_for_event("bearing_wear", "FAN-07", "high"):
        print(f"{row['section_ref']:>6}  d={row['distance']:.3f}  {row['section_title'][:60]}")
