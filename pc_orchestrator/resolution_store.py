from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

import chromadb

from .sop_rag import _make_embedding_function


@dataclass
class Resolution:
    resolution_id: str
    ticket_id: str
    unit_id: str
    fault_code: str
    severity: str
    what_i_found: str
    what_i_did: str
    parts_used: list[str]
    time_minutes: int
    matched_sop: bool
    deviation_reason: str | None
    technician: str
    submitted_at: float
    verified: bool = False


def _make_retrieval_text(r: Resolution) -> str:
    parts_str = ", ".join(r.parts_used) if r.parts_used else "none"
    sop_line = ("Matched SOP recommendation." if r.matched_sop
                else f"Deviated from SOP. Reason: {r.deviation_reason or 'not stated'}")
    return (
        f"[PAST RESOLUTION — unit {r.unit_id}, fault {r.fault_code}, severity {r.severity}]\n"
        f"Found: {r.what_i_found}\n"
        f"Did: {r.what_i_did}\n"
        f"Parts: {parts_str}. Time: {r.time_minutes} min.\n"
        f"{sop_line}"
    )


class ResolutionStore:
    def __init__(self, log_path: str = "./resolutions.jsonl", persist_dir: str = "./chroma_resolutions"):
        self._log = Path(log_path)
        self._log.parent.mkdir(parents=True, exist_ok=True)
        self._resolutions: dict[str, Resolution] = {}
        self._client = chromadb.PersistentClient(path=persist_dir)
        self._collection = self._client.get_or_create_collection(
            name="dhwani_resolutions",
            metadata={"hnsw:space": "cosine"},
            embedding_function=_make_embedding_function(),
        )
        self._replay()

    def _replay(self) -> None:
        if not self._log.exists():
            return
        for line in self._log.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            r = Resolution(**rec)
            self._resolutions[r.resolution_id] = r
            if r.verified:
                self._safe_index(r)

    def _safe_index(self, r: Resolution) -> None:
        try:
            self._collection.get(ids=[r.resolution_id])
            self._collection.delete(ids=[r.resolution_id])
        except Exception:
            pass
        self._collection.add(
            ids=[r.resolution_id],
            documents=[_make_retrieval_text(r)],
            metadatas=[{
                "unit_id": r.unit_id,
                "fault_code": r.fault_code,
                "severity": r.severity,
                "matched_sop": r.matched_sop,
                "ticket_id": r.ticket_id,
                "submitted_at": r.submitted_at,
            }],
        )

    def _append(self, r: Resolution) -> None:
        with self._log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(r)) + "\n")

    def submit(self, *, ticket_id: str, unit_id: str, fault_code: str, severity: str,
               what_i_found: str, what_i_did: str, parts_used: list[str], time_minutes: int,
               matched_sop: bool, deviation_reason: str | None, technician: str) -> Resolution:
        if not what_i_found.strip() or not what_i_did.strip():
            raise ValueError("what_i_found and what_i_did are required")
        if not matched_sop and not (deviation_reason and deviation_reason.strip()):
            raise ValueError("deviation_reason is required when matched_sop=False (SOP §14)")
        if time_minutes <= 0:
            raise ValueError("time_minutes must be > 0")
        rid = f"RES-{uuid.uuid4().hex[:10].upper()}"
        r = Resolution(
            resolution_id=rid,
            ticket_id=ticket_id,
            unit_id=unit_id,
            fault_code=fault_code,
            severity=severity,
            what_i_found=what_i_found.strip(),
            what_i_did=what_i_did.strip(),
            parts_used=[p.strip() for p in parts_used if p.strip()],
            time_minutes=int(time_minutes),
            matched_sop=bool(matched_sop),
            deviation_reason=(deviation_reason.strip() if deviation_reason else None),
            technician=technician,
            submitted_at=time.time(),
            verified=False,
        )
        self._resolutions[rid] = r
        self._append(r)
        return r

    def mark_verified(self, resolution_id: str) -> Resolution:
        r = self._resolutions[resolution_id]
        if r.verified:
            return r
        r.verified = True
        self._append(r)
        self._safe_index(r)
        return r

    def retrieve_for_event(self, *, fault_code: str, unit_id: str, k: int = 3) -> list[dict]:
        query = f"unit {unit_id} fault {fault_code.replace('_', ' ')} what was found and what was done"
        try:
            res = self._collection.query(query_texts=[query], n_results=max(k * 3, 6))
        except Exception:
            return []
        if not res["ids"] or not res["ids"][0]:
            return []
        hits = []
        for i, rid in enumerate(res["ids"][0]):
            meta = res["metadatas"][0][i]
            hits.append({
                "resolution_id": rid,
                "text": res["documents"][0][i],
                "unit_id": meta["unit_id"],
                "fault_code": meta["fault_code"],
                "matched_sop": meta.get("matched_sop", True),
                "distance": res["distances"][0][i],
            })
        def rank_key(h):
            same_unit = h["unit_id"] == unit_id
            same_fault = h["fault_code"] == fault_code
            tier = 0 if (same_unit and same_fault) else (1 if same_fault else (2 if same_unit else 3))
            return (tier, h["distance"])
        hits.sort(key=rank_key)
        return hits[:k]

    def get(self, resolution_id: str) -> Resolution:
        return self._resolutions[resolution_id]

    def list_for_unit(self, unit_id: str, verified_only: bool = True) -> list[Resolution]:
        out = [r for r in self._resolutions.values() if r.unit_id == unit_id]
        if verified_only:
            out = [r for r in out if r.verified]
        return sorted(out, key=lambda r: r.submitted_at, reverse=True)

    def deviations(self, since_ts: float | None = None) -> list[Resolution]:
        out = [r for r in self._resolutions.values() if not r.matched_sop and r.verified]
        if since_ts:
            out = [r for r in out if r.submitted_at >= since_ts]
        return sorted(out, key=lambda r: r.submitted_at, reverse=True)