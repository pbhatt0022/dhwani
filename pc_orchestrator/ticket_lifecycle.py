from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path


class State(str, Enum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    VERIFIED = "verified"


class Role(str, Enum):
    TECHNICIAN = "technician"
    SHIFT_SUPERVISOR = "shift_supervisor"
    SITE_OPS_HEAD = "site_ops_head"
    REGIONAL_RELIABILITY_LEAD = "regional_reliability_lead"
    COMPLIANCE_OFFICER = "compliance_officer"


_ALLOWED_TRANSITIONS: dict[tuple[State, State], set[Role]] = {
    (State.OPEN, State.ACKNOWLEDGED): {Role.TECHNICIAN, Role.SHIFT_SUPERVISOR},
    (State.ACKNOWLEDGED, State.IN_PROGRESS): {Role.TECHNICIAN, Role.SHIFT_SUPERVISOR},
    (State.IN_PROGRESS, State.RESOLVED): {Role.TECHNICIAN, Role.SHIFT_SUPERVISOR},
    (State.RESOLVED, State.VERIFIED): {
        Role.TECHNICIAN,
        Role.SHIFT_SUPERVISOR,
        Role.SITE_OPS_HEAD,
        Role.REGIONAL_RELIABILITY_LEAD,
    },
}

_VERIFY_REQUIREMENTS = {
    "medium": {"signers": [{Role.TECHNICIAN, Role.SHIFT_SUPERVISOR, Role.SITE_OPS_HEAD}],
               "rebaseline_hours": 2, "requires_rca": False},
    "high": {"signers": [{Role.SHIFT_SUPERVISOR, Role.SITE_OPS_HEAD}],
             "rebaseline_hours": 6, "requires_rca": False},
    "critical": {"signers": [{Role.SITE_OPS_HEAD}, {Role.REGIONAL_RELIABILITY_LEAD}],
                 "rebaseline_hours": 12, "requires_rca": True},
}

_BASELINE_RELEARN_FAULTS = {
    "bearing_wear", "belt_slip_or_wear", "mounting_looseness",
    "imbalance", "sensor_or_node_fault",
}


@dataclass
class Ticket:
    ticket_id: str
    unit_id: str
    fault_code: str
    severity: str
    tier: str
    sop_ref: str | None
    recommended_action: str
    state: str = State.OPEN.value
    opened_at: float = field(default_factory=time.time)
    history: list[dict] = field(default_factory=list)
    resolution_id: str | None = None
    signoffs: list[dict] = field(default_factory=list)
    baseline_relearn_confirmed: bool = False
    rca_reference: str | None = None
    deviation_flag: bool = False
    machine_id: str | None = None
    generation_path: str | None = None
    maker_checker: dict | None = None
    explanation: str | None = None


class LifecycleError(Exception):
    pass


class TicketStore:
    def __init__(self, log_path: str = "./tickets.jsonl"):
        self._lock = threading.RLock()
        self._tickets: dict[str, Ticket] = {}
        self._log = Path(log_path)
        self._log.parent.mkdir(parents=True, exist_ok=True)
        self._replay()

    def _append(self, record: dict) -> None:
        with self._log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")

    def _replay(self) -> None:
        if not self._log.exists():
            return
        for line in self._log.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("kind") == "ticket_created":
                t = Ticket(**rec["ticket"])
                self._tickets[t.ticket_id] = t
            elif rec.get("kind") == "ticket_updated":
                t = self._tickets.get(rec["ticket_id"])
                if not t:
                    continue
                for k, v in rec["patch"].items():
                    setattr(t, k, v)

    def get(self, ticket_id: str) -> Ticket:
        with self._lock:
            t = self._tickets.get(ticket_id)
            if not t:
                raise LifecycleError(f"unknown ticket {ticket_id}")
            return t

    def list(self, unit_id: str | None = None, state: State | None = None) -> list[Ticket]:
        with self._lock:
            out = list(self._tickets.values())
            if unit_id:
                out = [t for t in out if t.unit_id == unit_id]
            if state:
                out = [t for t in out if t.state == state.value]
            return sorted(out, key=lambda t: t.opened_at, reverse=True)

    def create_from_event(self, *, unit_id: str, fault_code: str, severity: str,
                          tier: str, sop_ref: str | None, recommended_action: str) -> Ticket:
        if severity not in _VERIFY_REQUIREMENTS:
            raise LifecycleError(f"severity {severity!r} does not create a ticket")
        tid = f"TKT-{uuid.uuid4().hex[:10].upper()}"
        t = Ticket(ticket_id=tid, unit_id=unit_id, fault_code=fault_code,
                   severity=severity, tier=tier, sop_ref=sop_ref,
                   recommended_action=recommended_action)
        t.history.append({"at": time.time(), "event": "opened", "actor": "system:fusion"})
        with self._lock:
            self._tickets[tid] = t
            self._append({"kind": "ticket_created", "ticket": asdict(t)})
        return t

    def create_or_update_external(self, *, ticket_id: str, unit_id: str, fault_code: str,
                                  severity: str, tier: str, sop_ref: str | None,
                                  recommended_action: str, machine_id: str | None = None,
                                  generation_path: str | None = None,
                                  maker_checker: dict | None = None,
                                  explanation: str | None = None) -> Ticket:
        with self._lock:
            existing = self._tickets.get(ticket_id)
            if existing:
                patch = {
                    "unit_id": unit_id,
                    "fault_code": fault_code,
                    "severity": severity,
                    "tier": tier,
                    "sop_ref": sop_ref,
                    "recommended_action": recommended_action,
                    "machine_id": machine_id,
                    "generation_path": generation_path,
                    "maker_checker": maker_checker,
                    "explanation": explanation,
                }
                for k, v in patch.items():
                    setattr(existing, k, v)
                self._append({"kind": "ticket_updated", "ticket_id": ticket_id, "patch": patch})
                return existing
            t = Ticket(
                ticket_id=ticket_id,
                unit_id=unit_id,
                fault_code=fault_code,
                severity=severity,
                tier=tier,
                sop_ref=sop_ref,
                recommended_action=recommended_action,
                machine_id=machine_id,
                generation_path=generation_path,
                maker_checker=maker_checker,
                explanation=explanation,
            )
            t.history.append({"at": time.time(), "event": "opened", "actor": "system:fusion"})
            self._tickets[ticket_id] = t
            self._append({"kind": "ticket_created", "ticket": asdict(t)})
            return t

    def transition(self, ticket_id: str, target: State, *, actor: str, role: Role,
                   note: str | None = None) -> Ticket:
        with self._lock:
            t = self.get(ticket_id)
            src = State(t.state)
            key = (src, target)
            if key not in _ALLOWED_TRANSITIONS:
                raise LifecycleError(f"illegal transition {src.value} -> {target.value} (ticket {ticket_id})")
            if role not in _ALLOWED_TRANSITIONS[key]:
                raise LifecycleError(f"role {role.value} not authorised for {src.value} -> {target.value} (SOP §13)")
            if target == State.RESOLVED and not t.resolution_id:
                raise LifecycleError("cannot mark RESOLVED without an attached resolution (call submit_resolution first)")
            if target == State.VERIFIED:
                raise LifecycleError("VERIFIED must be reached via verify() — it enforces sign-off quorum and re-baseline per SOP §12")
            t.state = target.value
            t.history.append({"at": time.time(), "event": f"->{target.value}", "actor": actor, "role": role.value, "note": note})
            self._append({"kind": "ticket_updated", "ticket_id": ticket_id,
                          "patch": {"state": t.state, "history": t.history}})
            return t

    def attach_signoff(self, ticket_id: str, *, actor: str, role: Role, note: str | None = None) -> Ticket:
        with self._lock:
            t = self.get(ticket_id)
            if t.state != State.RESOLVED.value:
                raise LifecycleError(f"sign-off only accepted on RESOLVED tickets (current: {t.state})")
            t.signoffs.append({"role": role.value, "actor": actor, "at": time.time(), "note": note})
            self._append({"kind": "ticket_updated", "ticket_id": ticket_id, "patch": {"signoffs": t.signoffs}})
            return t

    def confirm_baseline_relearn(self, ticket_id: str, *, actor: str) -> Ticket:
        with self._lock:
            t = self.get(ticket_id)
            t.baseline_relearn_confirmed = True
            t.history.append({"at": time.time(), "event": "baseline_relearn", "actor": actor})
            self._append({"kind": "ticket_updated", "ticket_id": ticket_id,
                          "patch": {"baseline_relearn_confirmed": True, "history": t.history}})
            return t

    def attach_rca(self, ticket_id: str, rca_reference: str) -> Ticket:
        with self._lock:
            t = self.get(ticket_id)
            t.rca_reference = rca_reference
            self._append({"kind": "ticket_updated", "ticket_id": ticket_id, "patch": {"rca_reference": rca_reference}})
            return t

    def attach_resolution(self, ticket_id: str, resolution_id: str, deviation: bool) -> Ticket:
        with self._lock:
            t = self.get(ticket_id)
            t.resolution_id = resolution_id
            t.deviation_flag = deviation
            self._append({"kind": "ticket_updated", "ticket_id": ticket_id,
                          "patch": {"resolution_id": resolution_id, "deviation_flag": deviation}})
            return t

    def verify(self, ticket_id: str, *, actor: str, role: Role) -> Ticket:
        with self._lock:
            t = self.get(ticket_id)
            if t.state != State.RESOLVED.value:
                raise LifecycleError(f"verify() requires state=RESOLVED (current: {t.state})")
            req = _VERIFY_REQUIREMENTS[t.severity]
            present_roles = {Role(s["role"]) for s in t.signoffs}
            for group in req["signers"]:
                if not (group & present_roles):
                    needed = " or ".join(r.value for r in group)
                    raise LifecycleError(f"missing sign-off from {needed} (severity {t.severity} per SOP §13)")
            if not any(role in group for group in req["signers"]):
                raise LifecycleError(f"role {role.value} cannot finalise VERIFIED for severity {t.severity} (SOP §12)")
            if t.fault_code in _BASELINE_RELEARN_FAULTS and not t.baseline_relearn_confirmed:
                raise LifecycleError(f"baseline re-learn required for fault {t.fault_code} before VERIFIED (SOP §12)")
            if req["requires_rca"] and not t.rca_reference:
                raise LifecycleError("critical tickets require an attached RCA reference before VERIFIED (SOP §12)")
            resolved_at = next((h["at"] for h in reversed(t.history) if h["event"] == "->resolved"), None)
            if resolved_at is None:
                raise LifecycleError("no RESOLVED timestamp in history")
            elapsed_h = (time.time() - resolved_at) / 3600.0
            required_h = req["rebaseline_hours"]
            if elapsed_h < required_h:
                remaining_m = (required_h - elapsed_h) * 60.0
                raise LifecycleError(f"re-baseline period not met: need {required_h} h, elapsed {elapsed_h:.2f} h ({remaining_m:.0f} min remaining) — SOP §12")
            t.state = State.VERIFIED.value
            t.history.append({"at": time.time(), "event": "->verified", "actor": actor, "role": role.value})
            self._append({"kind": "ticket_updated", "ticket_id": ticket_id,
                          "patch": {"state": t.state, "history": t.history}})
            return t

    def demo_fast_forward(self, ticket_id: str, hours: float) -> None:
        with self._lock:
            t = self.get(ticket_id)
            for h in reversed(t.history):
                if h["event"] == "->resolved":
                    h["at"] -= hours * 3600.0
                    self._append({"kind": "demo_override", "ticket_id": ticket_id,
                                  "fast_forward_hours": hours})
                    return
            raise LifecycleError("no RESOLVED timestamp to fast-forward")