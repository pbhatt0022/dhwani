from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .grounded_agent_v2 import generate_ticket_text_v2
from .ticket_lifecycle import LifecycleError, Role, State

router = APIRouter(prefix="/api")


class OpenTicketRequest(BaseModel):
    unit_id: str
    fault_code: str
    severity: str
    evidence: str
    language: str = "English"


class TransitionRequest(BaseModel):
    actor: str
    role: str


class SignoffRequest(BaseModel):
    actor: str
    role: str
    note: str | None = None


class BaselineRelearnRequest(BaseModel):
    actor: str


class RcaRequest(BaseModel):
    rca_reference: str = Field(..., min_length=1)


class ResolutionSubmit(BaseModel):
    actor: str
    role: str
    what_i_found: str = Field(..., min_length=3, max_length=1500)
    what_i_did: str = Field(..., min_length=3, max_length=1500)
    parts_used: list[str] = []
    time_minutes: int = Field(..., gt=0)
    matched_sop: bool
    deviation_reason: str | None = None


class VerifyRequest(BaseModel):
    actor: str
    role: str


def _role(s: str) -> Role:
    try:
        return Role(s)
    except ValueError:
        raise HTTPException(400, f"unknown role {s!r}")


def _state(s: str) -> State:
    try:
        return State(s)
    except ValueError:
        raise HTTPException(400, f"unknown state {s!r}")


@router.post("/tickets/open")
def open_ticket(req: OpenTicketRequest, request: Request):
    idx = request.app.state.sop_index
    app_ = request.app.state.sop_appendix
    tickets = request.app.state.tickets
    resolutions = request.app.state.resolutions
    if req.unit_id not in app_["tiers"]:
        raise HTTPException(400, f"unknown unit {req.unit_id}")
    tier = app_["tiers"][req.unit_id]
    gen = generate_ticket_text_v2(idx, app_, resolutions, unit_id=req.unit_id,
                                  fault_code=req.fault_code, severity=req.severity,
                                  evidence=req.evidence, language=req.language)
    try:
        t = tickets.create_from_event(unit_id=req.unit_id, fault_code=req.fault_code,
                                      severity=req.severity, tier=tier,
                                      sop_ref=gen["sop_ref"],
                                      recommended_action=gen["text"])
    except LifecycleError as exc:
        raise HTTPException(400, str(exc))
    return {"ticket": _serialize(t), "generation": gen}


@router.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: str, request: Request):
    try:
        t = request.app.state.tickets.get(ticket_id)
    except LifecycleError as exc:
        raise HTTPException(404, str(exc))
    resp = {"ticket": _serialize(t)}
    if t.resolution_id:
        try:
            resp["resolution"] = _serialize_resolution(request.app.state.resolutions.get(t.resolution_id))
        except KeyError:
            pass
    return resp


@router.get("/tickets")
def list_tickets(request: Request, unit_id: str | None = None, state: str | None = None):
    st = _state(state) if state else None
    ts = request.app.state.tickets.list(unit_id=unit_id, state=st)
    return {"tickets": [_serialize(t) for t in ts]}


@router.post("/tickets/{ticket_id}/acknowledge")
def acknowledge(ticket_id: str, req: TransitionRequest, request: Request):
    return _transition(request, ticket_id, State.ACKNOWLEDGED, req)


@router.post("/tickets/{ticket_id}/start")
def start(ticket_id: str, req: TransitionRequest, request: Request):
    return _transition(request, ticket_id, State.IN_PROGRESS, req)


def _transition(request: Request, ticket_id: str, target: State, req: TransitionRequest):
    try:
        t = request.app.state.tickets.transition(ticket_id, target, actor=req.actor, role=_role(req.role))
        return {"ticket": _serialize(t)}
    except LifecycleError as exc:
        raise HTTPException(409, str(exc))


@router.post("/tickets/{ticket_id}/resolve")
def submit_resolution(ticket_id: str, req: ResolutionSubmit, request: Request):
    tickets = request.app.state.tickets
    resolutions = request.app.state.resolutions
    try:
        t = tickets.get(ticket_id)
    except LifecycleError as exc:
        raise HTTPException(404, str(exc))
    if t.state != State.IN_PROGRESS.value:
        raise HTTPException(409, f"can only resolve tickets in IN_PROGRESS (current: {t.state}). Call /start first.")
    role = _role(req.role)
    if role not in (Role.TECHNICIAN, Role.SHIFT_SUPERVISOR):
        raise HTTPException(403, f"role {req.role} not permitted to submit a resolution")
    try:
        r = resolutions.submit(ticket_id=ticket_id, unit_id=t.unit_id, fault_code=t.fault_code,
                               severity=t.severity, what_i_found=req.what_i_found,
                               what_i_did=req.what_i_did, parts_used=req.parts_used,
                               time_minutes=req.time_minutes, matched_sop=req.matched_sop,
                               deviation_reason=req.deviation_reason, technician=req.actor)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    tickets.attach_resolution(ticket_id, r.resolution_id, deviation=not req.matched_sop)
    try:
        t = tickets.transition(ticket_id, State.RESOLVED, actor=req.actor, role=role,
                               note=f"resolution {r.resolution_id}")
    except LifecycleError as exc:
        raise HTTPException(409, str(exc))
    return {"ticket": _serialize(t), "resolution": _serialize_resolution(r), "deviation_flagged": not req.matched_sop}


@router.post("/tickets/{ticket_id}/signoff")
def signoff(ticket_id: str, req: SignoffRequest, request: Request):
    try:
        t = request.app.state.tickets.attach_signoff(ticket_id, actor=req.actor, role=_role(req.role), note=req.note)
        return {"ticket": _serialize(t)}
    except LifecycleError as exc:
        raise HTTPException(409, str(exc))


@router.post("/tickets/{ticket_id}/baseline-relearn")
def baseline_relearn(ticket_id: str, req: BaselineRelearnRequest, request: Request):
    try:
        t = request.app.state.tickets.confirm_baseline_relearn(ticket_id, actor=req.actor)
        return {"ticket": _serialize(t)}
    except LifecycleError as exc:
        raise HTTPException(409, str(exc))


@router.post("/tickets/{ticket_id}/rca")
def attach_rca(ticket_id: str, req: RcaRequest, request: Request):
    try:
        t = request.app.state.tickets.attach_rca(ticket_id, req.rca_reference)
        return {"ticket": _serialize(t)}
    except LifecycleError as exc:
        raise HTTPException(409, str(exc))


@router.post("/tickets/{ticket_id}/verify")
def verify(ticket_id: str, req: VerifyRequest, request: Request):
    tickets = request.app.state.tickets
    resolutions = request.app.state.resolutions
    try:
        t = tickets.verify(ticket_id, actor=req.actor, role=_role(req.role))
    except LifecycleError as exc:
        raise HTTPException(409, str(exc))
    if t.resolution_id:
        resolutions.mark_verified(t.resolution_id)
    return {"ticket": _serialize(t), "resolution_now_retrievable": bool(t.resolution_id)}


@router.get("/units/{unit_id}/resolutions")
def unit_history(unit_id: str, request: Request):
    rs = request.app.state.resolutions.list_for_unit(unit_id, verified_only=True)
    return {"unit_id": unit_id, "resolutions": [_serialize_resolution(r) for r in rs]}


@router.get("/deviations")
def deviations(request: Request):
    rs = request.app.state.resolutions.deviations()
    return {"deviations": [_serialize_resolution(r) for r in rs]}


def _serialize(t):
    return asdict(t)


def _serialize_resolution(r):
    return asdict(r)