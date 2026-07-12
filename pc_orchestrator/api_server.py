"""Dhwani control hub: events API, WebSockets, dashboard + phone web app hosting.

Run from the repo root:
    uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000
"""
import asyncio
import os
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import event_store, fusion_engine, pc_vision_fallback, placement_policy, ticket_generator
from . import csv_analysis, fleet_stream, grounded_agent, slm_agent, voice_alerts
from .resolution_api import router as resolution_router
from .resolution_store import ResolutionStore
from .ticket_lifecycle import LifecycleError, Role, State, TicketStore


def _load_env_file():
    """Load KEY=VALUE pairs from a repo-root .env (if present) so secrets like
    SARVAM_API_KEY never need to live in the shell profile or the code.
    Real environment variables win over .env values."""
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_file()

VISION_TIMEOUT_S = 8.0
WINDOWS_TO_FULL_PERSISTENCE = 3  # consecutive anomaly windows until persistence_score = 1.0
# default regional language for spoken alerts; switchable at runtime via POST /api/language
ALERT_LANGUAGE = os.environ.get("ALERT_LANGUAGE", "ta")
FAN_IDS = tuple(f"fan_{i:02d}" for i in range(1, 9))  # the canonical floor fleet

app = FastAPI(title="Dhwani")

state = {
    "placement": "phone",
    "language": ALERT_LANGUAGE,   # current alert language (see /api/language)
    "phone": {"battery": 100, "battery_source": "unknown", "last_seen": 0.0},
    "uno_q": {"last_seen": 0.0},
    "playground": {"last_seen": 0.0},
    "consecutive_anomalies": {},  # machine_id -> count
    "pending": {},                # event_id -> sensor event awaiting visual confirmation
    "vib_score": {},              # machine_id -> latest vibration anomaly score
    "vib_event": {},              # machine_id -> latest vibration event
    "hsp_score": {},              # machine_id -> latest heat/sound/power anomaly score
    "hsp_event": {},              # machine_id -> latest heat/sound/power event (for context)
    "hsp_forecast": {},           # machine_id -> latest LSTM forecast verdict
    "fusion": {},                 # machine_id -> latest fusion result
    "last_voice": {},             # machine_id -> latest voice_alert event
    "fleet_ready": False,         # workflow-fleet PM analysis warmed up
}
ui_translation_cache = {}          # (language, english_text) -> translated_text
STREAM_INTERVAL_S = float(os.environ.get("DHWANI_STREAM_INTERVAL", "1.0"))
dash_clients = set()
phone_clients = set()

# SOP grounding layer (sop_rag + grounded_agent), filled in at startup.
# Needs no extra deps: sop_rag uses chromadb when installed and a pure-Python
# store otherwise. Only an unexpected failure (e.g. the SOP file missing)
# leaves this empty — then tickets use the template path and /api/ask reports
# grounding_unavailable.
grounding = {"index": None, "appendix": None}


class TicketTransitionBody(BaseModel):
    actor: str
    role: str


class TicketResolutionBody(BaseModel):
    actor: str
    role: str
    what_i_found: str = Field(..., min_length=3, max_length=1500)
    what_i_did: str = Field(..., min_length=3, max_length=1500)
    parts_used: list[str] = []
    time_minutes: int = Field(..., gt=0)
    matched_sop: bool
    deviation_reason: str | None = None


class TicketSignoffBody(BaseModel):
    actor: str
    role: str
    note: str | None = None


class TicketBaselineBody(BaseModel):
    actor: str


class TicketRcaBody(BaseModel):
    rca_reference: str = Field(..., min_length=1)


class TicketVerifyBody(BaseModel):
    actor: str
    role: str


def _ticket_role(value: str) -> Role:
    try:
        return Role(value)
    except ValueError as exc:
        raise HTTPException(400, f"unknown role {value!r}") from exc


def _ticket_state(value: str | None) -> State | None:
    if not value:
        return None
    try:
        return State(value)
    except ValueError as exc:
        raise HTTPException(400, f"unknown state {value!r}") from exc


def _ticket_unit_id(machine_id: str) -> str:
    return (machine_id or "").upper().replace("_", "-")


def _ticket_tier(machine_id: str) -> str:
    appendix = grounding.get("appendix") or {}
    return (appendix.get("tiers") or {}).get(_ticket_unit_id(machine_id), "T2")


def _sync_ticket_lifecycle(ticket: dict) -> None:
    tickets = getattr(app.state, "tickets", None)
    if tickets is None:
        return
    machine_id = ticket.get("machine_id") or ""
    tickets.create_or_update_external(
        ticket_id=ticket.get("ticket_id") or f"TKT-{int(time.time())}",
        unit_id=_ticket_unit_id(machine_id),
        fault_code=ticket.get("fault_code") or "bearing_wear",
        severity=ticket.get("severity") or "high",
        tier=_ticket_tier(machine_id),
        sop_ref=ticket.get("sop_reference"),
        recommended_action=ticket.get("recommended_action") or "",
        machine_id=machine_id,
        generation_path=ticket.get("generation_path"),
        maker_checker=ticket.get("maker_checker"),
        explanation=ticket.get("explanation"),
    )


def _load_grounding_blocking():
    sop_path = Path(__file__).resolve().parent.parent / "docs" / "SOP_EDGE_BLR_01.md"
    try:
        from . import sop_rag
        index, appendix = sop_rag.load_grounding(
            str(sop_path), persist_dir=str(sop_path.parent.parent / "chroma_sop"))
        grounding.update(index=index, appendix=appendix)
    except Exception as exc:
        print(f"[grounding] SOP grounding unavailable ({exc}) — "
              f"template tickets only, /api/ask disabled")


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def machine_label(machine_id: str) -> str:
    """Human-friendly machine name for spoken/displayed alerts (fan_01 -> 'Pump 1').
    Falls back to a title-cased id for anything not mapped."""
    labels = {"fan_01": "Pump 1", "fan_02": "Pump 2", "fan_03": "Pump 3",
              "fan_04": "Pump 4", "fan_05": "Pump 5", "fan_06": "Pump 6",
              "fan_07": "Pump 7", "fan_08": "Pump 8"}
    return labels.get(machine_id, machine_id.replace("_", " ").title())


async def emit_voice_alert(machine_id: str, channel: str, is_forecast: bool = False,
                           text: str = None, language: str = None):
    """Localise an alert (regional text + spoken clip) and push it to the dashboard.
    Provider-agnostic: uses whatever DHWANI_VOICE_PROVIDER is set to (echo by default,
    sarvam/local_slm when configured). Best-effort — never blocks the detection path.
    Pass `text` to voice a free-form sentence (e.g. from the voicebot button or an
    SLM layer) instead of a canonical detector phrase."""
    try:
        lang = language or state["language"]
        if text:
            alert = voice_alerts.Alert(machine=machine_label(machine_id),
                                       message_id="custom", language=lang,
                                       raw_english=text)
        else:
            alert = voice_alerts.alert_from_detection(
                machine_label(machine_id), channel, is_forecast=is_forecast,
                language=lang)
        # provider call does network I/O (Sarvam translate + TTS can take
        # seconds) — run it off the event loop so ingest stays responsive
        out = await asyncio.to_thread(voice_alerts.localize_alert, alert)
        # expose the audio over HTTP so the dashboard can play it
        audio_url = None
        if out.get("audio_path"):
            audio_url = f"/audio/{Path(out['audio_path']).name}"
        event = {
            "event_type": "voice_alert", "machine_id": machine_id,
            "timestamp": now_iso(), "source_device": "snapdragon_ai_pc",
            "device_role": "regional_alert",
            "text": out["text"], "language": out["language"],
            "language_name": out["language_name"], "provider": out["provider"],
            "audio_url": audio_url, "is_forecast": is_forecast,
        }
        state["last_voice"][machine_id] = event
        await publish(event)
        return event
    except Exception as exc:  # alerts must never break detection
        print(f"[voice_alert] skipped: {exc}")
        return None


async def _send_all(clients, msg):
    for ws in list(clients):
        try:
            await ws.send_json(msg)
        except Exception:
            clients.discard(ws)


async def publish(event):
    event_store.append(event)
    await _send_all(dash_clients, {"type": "event", "event": event})


def status_snapshot():
    now = time.time()
    return {
        "type": "status",
        "placement": state["placement"],
        "language": state["language"],
        "devices": {
            "uno_q": {"online": now - state["uno_q"]["last_seen"] < 10},
            "playground": {"online": now - state["playground"]["last_seen"] < 10,
                           "hsp_score": max(state["hsp_score"].values(), default=0.0)},
            "phone": {"online": bool(phone_clients) or now - state["phone"]["last_seen"] < 45,
                      "battery": state["phone"]["battery"],
                      "battery_source": state["phone"]["battery_source"]},
            "ai_pc": {"online": True},
            "cloud": {"online": False},  # stretch: AI Cloud 100 fleet trend log
        },
    }


async def ingest(event):
    await publish(event)
    modality = event.get("modality")
    if modality == "vibration":
        await _handle_vibration(event)
    elif modality == "vision":
        await _handle_vision(event)
    elif modality == "thermal_acoustic_power":
        await _handle_hsp(event)
    elif modality == "thermal_acoustic_power_forecast":
        await _handle_hsp_forecast(event)


async def _handle_vibration(ev):
    state["uno_q"]["last_seen"] = time.time()
    mid = ev["machine_id"]
    state["vib_score"][mid] = ev.get("anomaly_score", 0.0)
    state["vib_event"][mid] = ev
    if ev.get("status") != "anomaly_suspected":
        state["consecutive_anomalies"][mid] = 0
        return
    state["consecutive_anomalies"][mid] = state["consecutive_anomalies"].get(mid, 0) + 1
    state["pending"][ev["event_id"]] = ev
    await publish({
        "event_type": "cue", "event_id": ev["event_id"], "machine_id": mid,
        "timestamp": now_iso(), "source_device": "snapdragon_ai_pc",
        "reason": f"Visual confirmation requested ({state['placement']})",
    })
    if state["placement"] == "ai_pc":
        await ingest(pc_vision_fallback.confirm(ev, now_iso()))
    else:
        if phone_clients:
            await _send_all(phone_clients,
                            {"type": "cue", "event_id": ev["event_id"], "machine_id": mid})
        asyncio.get_running_loop().create_task(_vision_timeout(ev["event_id"]))


async def _handle_hsp(ev):
    """Heat/sound/power node from the Circuit Playground. This is a corroborating
    mechanical modality: its score feeds the fusion engine's audio_score slot so a
    confirmed vibration anomaly backed by a temp/sound/power shift scores higher.
    It also stands alone — if this node fires strongly while vibration is quiet
    (e.g. a bearing overheating before it rattles), we still escalate to watch."""
    state["playground"]["last_seen"] = time.time()
    mid = ev["machine_id"]
    score = ev.get("anomaly_score", 0.0)
    state["hsp_score"][mid] = score
    state["hsp_event"][mid] = ev
    if ev.get("status") != "anomaly_suspected":
        return
    # standalone escalation only when vibration isn't already driving the loop for
    # this machine (no pending vision request) — avoids double-fusing the same asset
    pending_for_machine = any(e["machine_id"] == mid for e in state["pending"].values())
    if not pending_for_machine:
        result = fusion_engine.fuse(
            vibration_score=0.0,
            thermal_acoustic_power_score=score,
            vision_available=False,
        )
        ch = ev.get("channel_flagged")
        result["explanation"] = (
            f"Heat/sound/power node flagged {ch or 'a channel'}: {ev.get('reason', '')}"
            if result["decision"] != "normal" else result["explanation"])
        result["modalities_used"] = ["thermal_acoustic_power"]
        state["fusion"][mid] = {**result, "timestamp": now_iso()}
        await publish({
            "event_type": "fusion", "event_id": ev["event_id"], "machine_id": mid,
            "timestamp": now_iso(), "source_device": "snapdragon_ai_pc",
            "device_role": "fusion_orchestrator", **result,
        })
        if result["decision"] != "normal":
            # regional spoken alert for the flagged channel — in the background,
            # so the posting node isn't held for the TTS round-trip
            asyncio.get_running_loop().create_task(emit_voice_alert(mid, ch))


async def _handle_hsp_forecast(ev):
    """LSTM forecast verdict from the Playground: 'will this device be anomalous in
    the near future, and why?'. This is predictive, not a live reading, so it does
    NOT drive fusion or raise an alert — it's an early-warning advisory shown on the
    dashboard. Operators get lead time; the live detectors still make the actual call
    when (if) the fault materialises."""
    state["playground"]["last_seen"] = time.time()
    mid = ev["machine_id"]
    state["hsp_forecast"][mid] = ev
    if ev.get("will_be_anomalous"):
        await publish({
            "event_type": "forecast_advisory", "event_id": ev["event_id"],
            "machine_id": mid, "timestamp": now_iso(),
            "source_device": "snapdragon_ai_pc", "device_role": "forecast_advisor",
            "horizon_steps": ev.get("horizon_steps"),
            "channel_flagged": ev.get("channel_flagged"),
            "first_anomalous_step": ev.get("first_anomalous_step"),
            "explanation": f"Predictive early warning: {ev.get('reason', '')}",
        })
        asyncio.get_running_loop().create_task(
            emit_voice_alert(mid, ev.get("channel_flagged"), is_forecast=True))


async def _vision_timeout(event_id):
    await asyncio.sleep(VISION_TIMEOUT_S)
    sensor = state["pending"].pop(event_id, None)
    if sensor:  # no visual confirmation arrived — fuse without vision (escalates to watch)
        await _fuse(sensor, None)


async def _handle_vision(ev):
    if ev.get("battery_percent") is not None:
        state["phone"].update(battery=ev["battery_percent"],
                              battery_source="battery_status_api", last_seen=time.time())
    sensor = state["pending"].pop(ev["event_id"], None)
    if sensor:
        await _fuse(sensor, ev)


async def _fuse(sensor, vision):
    mid = sensor["machine_id"]
    consecutive = max(1, state["consecutive_anomalies"].get(mid, 1))
    duration_s = consecutive * sensor.get("window_ms", 1000) / 1000
    result = fusion_engine.fuse(
        vibration_score=sensor.get("anomaly_score", 0.0),
        vision_score=vision.get("vision_score", 0.0) if vision else 0.0,
        thermal_acoustic_power_score=state["hsp_score"].get(mid, 0.0),  # corroboration
        persistence_score=min(1.0, consecutive / WINDOWS_TO_FULL_PERSISTENCE),
        anomaly_duration_s=duration_s,
        vision_available=vision is not None,
    )
    state["fusion"][mid] = {**result, "timestamp": now_iso()}
    await publish({
        "event_type": "fusion", "event_id": sensor["event_id"], "machine_id": mid,
        "timestamp": now_iso(), "source_device": "snapdragon_ai_pc",
        "device_role": "fusion_orchestrator", **result,
    })
    if result["decision"] == "maintenance_alert":
        # ticket + spoken alert run as a background task: the SOP-grounded SLM
        # pass and Sarvam TTS can each take seconds, and the sensor/vision POST
        # that triggered fusion must return immediately (detection never waits
        # on alerting)
        async def _alert_pipeline():
            # SOP-grounded when the grounding layer is up (deterministic
            # Appendix-A action + maker-checker SLM text), template otherwise
            ticket = await asyncio.to_thread(
                ticket_generator.make_ticket, mid, result, now_iso(),
                state["vib_event"].get(mid), state["hsp_event"].get(mid),
                grounding["index"], grounding["appendix"])
            await asyncio.to_thread(_sync_ticket_lifecycle, ticket)
            await publish(ticket)
            # regional spoken alert; prefer the hsp-flagged channel, else vibration
            hsp_ev = state["hsp_event"].get(mid, {})
            await emit_voice_alert(mid, hsp_ev.get("channel_flagged", "vibration"))
        asyncio.get_running_loop().create_task(_alert_pipeline())


async def _update_placement():
    phone_online = bool(phone_clients) or time.time() - state["phone"]["last_seen"] < 45
    best, costs = placement_policy.choose(state["phone"]["battery"], phone_online,
                                          current=state["placement"])
    if best != state["placement"]:
        previous, state["placement"] = state["placement"], best
        await publish({
            "event_type": "policy_update", "task": "visual_confirmation",
            "previous_placement": previous, "new_placement": best,
            "timestamp": now_iso(),
            "reason": (f"Phone battery {state['phone']['battery']}% "
                       f"({state['phone']['battery_source']}); "
                       f"cost phone={costs['phone']} vs ai_pc={costs['ai_pc']}"),
            "battery_phone": state["phone"]["battery"],
            "battery_source": state["phone"]["battery_source"],
        })


@app.get("/")
async def root_dashboard():
    """The original control-room dashboard is the landing page."""
    return FileResponse(str(BASE / "dashboard" / "index.html"))


@app.get("/floor")
async def floor_view():
    """The factory-floor layout view (also reachable via the home-page button)."""
    return FileResponse(str(BASE / "dashboard" / "floor.html"))


@app.get("/classic")
async def classic_dashboard():
    """Alias kept for old links — same page as /."""
    return FileResponse(str(BASE / "dashboard" / "index.html"))


@app.get("/pm")
async def pm_page():
    """Predictive maintenance view: fleet verdicts, fault causes, health
    trajectories and days-to-maintenance from the final detector."""
    return FileResponse(str(BASE / "dashboard" / "pm.html"))


@app.get("/tickets")
async def tickets_page():
    return FileResponse(str(BASE / "dashboard" / "tickets.html"))


@app.get("/resolve")
async def resolve_page():
    return FileResponse(str(BASE / "dashboard" / "resolve.html"))


@app.get("/api/tickets")
async def list_ticket_lifecycle(unit_id: str | None = None, state: str | None = None):
    tickets = app.state.tickets.list(unit_id=unit_id, state=_ticket_state(state))
    return {"tickets": [t.__dict__ for t in tickets]}


@app.get("/api/tickets/{ticket_id}")
async def get_ticket_lifecycle(ticket_id: str):
    try:
        ticket = app.state.tickets.get(ticket_id)
    except LifecycleError as exc:
        raise HTTPException(404, str(exc)) from exc
    payload = {"ticket": ticket.__dict__}
    if ticket.resolution_id:
        try:
            payload["resolution"] = app.state.resolutions.get(ticket.resolution_id).__dict__
        except KeyError:
            pass
    return payload


@app.post("/api/tickets/{ticket_id}/acknowledge")
async def acknowledge_ticket_lifecycle(ticket_id: str, body: TicketTransitionBody):
    try:
        ticket = app.state.tickets.transition(ticket_id, State.ACKNOWLEDGED, actor=body.actor, role=_ticket_role(body.role))
    except LifecycleError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"ticket": ticket.__dict__}


@app.post("/api/tickets/{ticket_id}/start")
async def start_ticket_lifecycle(ticket_id: str, body: TicketTransitionBody):
    try:
        ticket = app.state.tickets.transition(ticket_id, State.IN_PROGRESS, actor=body.actor, role=_ticket_role(body.role))
    except LifecycleError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"ticket": ticket.__dict__}


@app.post("/api/tickets/{ticket_id}/resolve")
async def resolve_ticket_lifecycle(ticket_id: str, body: TicketResolutionBody):
    tickets = app.state.tickets
    resolutions = app.state.resolutions
    try:
        ticket = tickets.get(ticket_id)
    except LifecycleError as exc:
        raise HTTPException(404, str(exc)) from exc
    if ticket.state != State.IN_PROGRESS.value:
        raise HTTPException(409, f"can only resolve tickets in IN_PROGRESS (current: {ticket.state}). Call /start first.")
    role = _ticket_role(body.role)
    if role not in (Role.TECHNICIAN, Role.SHIFT_SUPERVISOR):
        raise HTTPException(403, f"role {body.role} not permitted to submit a resolution")
    try:
        resolution = resolutions.submit(
            ticket_id=ticket_id,
            unit_id=ticket.unit_id,
            fault_code=ticket.fault_code,
            severity=ticket.severity,
            what_i_found=body.what_i_found,
            what_i_did=body.what_i_did,
            parts_used=body.parts_used,
            time_minutes=body.time_minutes,
            matched_sop=body.matched_sop,
            deviation_reason=body.deviation_reason,
            technician=body.actor,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    tickets.attach_resolution(ticket_id, resolution.resolution_id, deviation=not body.matched_sop)
    try:
        ticket = tickets.transition(ticket_id, State.RESOLVED, actor=body.actor, role=role,
                                    note=f"resolution {resolution.resolution_id}")
    except LifecycleError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"ticket": ticket.__dict__, "resolution": resolution.__dict__, "deviation_flagged": not body.matched_sop}


@app.post("/api/tickets/{ticket_id}/signoff")
async def signoff_ticket_lifecycle(ticket_id: str, body: TicketSignoffBody):
    try:
        ticket = app.state.tickets.attach_signoff(ticket_id, actor=body.actor, role=_ticket_role(body.role), note=body.note)
    except LifecycleError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"ticket": ticket.__dict__}


@app.post("/api/tickets/{ticket_id}/baseline-relearn")
async def baseline_relearn_ticket_lifecycle(ticket_id: str, body: TicketBaselineBody):
    try:
        ticket = app.state.tickets.confirm_baseline_relearn(ticket_id, actor=body.actor)
    except LifecycleError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"ticket": ticket.__dict__}


@app.post("/api/tickets/{ticket_id}/rca")
async def rca_ticket_lifecycle(ticket_id: str, body: TicketRcaBody):
    try:
        ticket = app.state.tickets.attach_rca(ticket_id, body.rca_reference)
    except LifecycleError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"ticket": ticket.__dict__}


@app.post("/api/tickets/{ticket_id}/verify")
async def verify_ticket_lifecycle(ticket_id: str, body: TicketVerifyBody):
    try:
        ticket = app.state.tickets.verify(ticket_id, actor=body.actor, role=_ticket_role(body.role))
    except LifecycleError as exc:
        raise HTTPException(409, str(exc)) from exc
    if ticket.resolution_id:
        app.state.resolutions.mark_verified(ticket.resolution_id)
    return {"ticket": ticket.__dict__, "resolution_now_retrievable": bool(ticket.resolution_id)}


@app.get("/api/units/{unit_id}/resolutions")
async def list_unit_resolutions(unit_id: str):
    rows = app.state.resolutions.list_for_unit(unit_id, verified_only=True)
    return {"unit_id": unit_id, "resolutions": [r.__dict__ for r in rows]}


@app.get("/api/deviations")
async def list_resolution_deviations():
    rows = app.state.resolutions.deviations()
    return {"deviations": [r.__dict__ for r in rows]}


@app.get("/api/pm")
async def get_pm():
    """Per-machine PM summaries for the workflow fleet (final detector:
    per-channel profile+IF+frozen-anchor with healthy-max cutoffs + spike
    detector, plus LSTM days-to-maintenance)."""
    if not state["fleet_ready"]:
        return {"ready": False, "machines": []}
    machines = await asyncio.to_thread(csv_analysis.fleet_report)
    for m in machines:
        m["label"] = machine_label(m["machine_id"])
    return {"ready": True, "machines": machines,
            "detector": "per-channel profile+IF+frozen-anchor "
                        "(healthy-max cutoffs) + spike detector",
            "benchmark": {"f1_in_sample": 0.983, "f1_held_out": 0.944}}


@app.get("/api/pm/{machine_id}")
async def get_pm_machine(machine_id: str):
    """Full PM report for one machine, including the daily health trajectory,
    alert thresholds and the 14-day LSTM forecast (for charting)."""
    if not state["fleet_ready"]:
        return {"ok": False, "error": "fleet_not_ready"}
    report = await asyncio.to_thread(csv_analysis.analyze, machine_id)
    if report is None:
        return {"ok": False, "error": f"no workflow CSV for '{machine_id}'"}
    report["label"] = machine_label(machine_id)
    return {"ok": True, "report": report}


@app.post("/api/pm/{machine_id}/announce")
async def announce_pm(machine_id: str, request: Request):
    """SLM -> voicebot direction: the SLM composes a spoken alert sentence
    from the machine's PM report and it is voiced through the alert pipeline
    (translated + TTS + broadcast). Body may carry {"language": "ta"}."""
    if not state["fleet_ready"]:
        return {"ok": False, "error": "fleet_not_ready"}
    report = await asyncio.to_thread(csv_analysis.analyze, machine_id)
    if report is None:
        return {"ok": False, "error": f"no workflow CSV for '{machine_id}'"}
    body = {}
    try:
        body = await request.json()
    except Exception:
        pass
    composed = await asyncio.to_thread(
        slm_agent.compose_pm_alert, machine_label(machine_id), report)
    event = await emit_voice_alert(
        machine_id, channel=None, text=composed["text"],
        language=body.get("language"))
    return {"ok": event is not None, "text": composed["text"],
            "brain": composed["brain"], "event": event}


@app.post("/api/events")
async def post_event(request: Request):
    await ingest(await request.json())
    return {"ok": True}


@app.get("/api/events")
async def get_events(limit: int = 50):
    return event_store.tail(limit)


@app.delete("/api/events")
async def clear_events():
    event_store.clear()
    for key in ("pending", "consecutive_anomalies", "vib_score", "vib_event",
                "hsp_score", "hsp_event", "hsp_forecast", "fusion", "last_voice"):
        state[key].clear()
    await _send_all(dash_clients, {"type": "reset"})
    return {"ok": True}


@app.get("/api/languages")
async def get_languages():
    """Supported alert languages, the one currently active, and which voice
    provider is live (the pages use sarvam_configured to decide between server
    STT and the browser's own speech recognition)."""
    return {"languages": voice_alerts.LANGUAGES, "current": state["language"],
            "provider": voice_alerts.get_provider().name,
            "sarvam_configured": bool(os.environ.get("SARVAM_API_KEY"))}


@app.post("/api/language")
async def set_language(request: Request):
    """Switch the regional alert language at runtime (dashboard language button)."""
    body = await request.json()
    lang = (body.get("language") or "").lower()
    if lang not in voice_alerts.LANGUAGES:
        return {"ok": False, "error": f"unsupported language '{lang}'",
                "supported": list(voice_alerts.LANGUAGES)}
    state["language"] = lang
    await _send_all(dash_clients, status_snapshot())  # sync every open dashboard
    return {"ok": True, "language": lang,
            "language_name": voice_alerts.LANGUAGES[lang]}


@app.post("/api/translate/batch")
async def translate_batch(request: Request):
    """Translate a batch of short UI strings to the selected language using the
    configured voice provider (Sarvam when configured)."""
    body = await request.json()
    lang = (body.get("language") or state["language"] or "en").lower()
    if lang not in voice_alerts.LANGUAGES:
        return {"ok": False, "error": f"unsupported language '{lang}'"}
    texts = body.get("texts") or []
    if not isinstance(texts, list):
        return {"ok": False, "error": "texts_must_be_list"}

    clean = []
    for t in texts:
        if not isinstance(t, str):
            continue
        s = " ".join(t.split())
        if not s or len(s) > 220:
            continue
        clean.append(s)
    # preserve order while deduping
    clean = list(dict.fromkeys(clean))[:240]
    if not clean or lang == "en":
        return {"ok": True, "language": lang,
                "translations": {t: t for t in clean}}

    provider = voice_alerts.get_provider()
    sem = asyncio.Semaphore(6)

    async def _translate_one(text: str):
        key = (lang, text)
        if key in ui_translation_cache:
            return text, ui_translation_cache[key]
        async with sem:
            translated = await asyncio.to_thread(
                provider.translate,
                voice_alerts.Alert(machine="plant", message_id="",
                                   language=lang, raw_english=text),
            )
        translated = translated or text
        ui_translation_cache[key] = translated
        return text, translated

    pairs = await asyncio.gather(*(_translate_one(t) for t in clean))
    return {"ok": True, "language": lang,
            "provider": provider.name,
            "translations": {k: v for k, v in pairs}}


def machine_snapshot(mid: str) -> dict:
    """Everything the hub knows about one machine right now."""
    status_map = {"maintenance_alert": "alert", "watch": "watch",
                  "suppressed": "ok", "normal": "ok"}
    fusion = state["fusion"].get(mid)
    vib = state["vib_score"].get(mid)
    hsp = state["hsp_score"].get(mid)
    # workflow-fleet PM verdict (final detector over the recorded CSVs) —
    # cheap once the startup warm-up has populated the cache
    pm = csv_analysis.summary(mid) if state["fleet_ready"] else None
    if fusion:
        status = status_map.get(fusion["decision"], "watch")
    elif (vib or 0) >= 0.7 or (hsp or 0) >= 0.7:
        status = "watch"
    elif pm:
        status = "alert" if pm["verdict"] == "ANOMALOUS" else "ok"
    elif vib is None and hsp is None:
        status = "no_data"
    else:
        status = "ok"
    forecast = state["hsp_forecast"].get(mid)
    return {
        "machine_id": mid,
        "label": machine_label(mid),
        "status": status,
        "pm": pm,
        "vibration_score": vib,
        "hsp_score": hsp,
        "hsp_channel": (state["hsp_event"].get(mid) or {}).get("channel_flagged"),
        "fusion": fusion,
        "forecast": {
            "will_be_anomalous": forecast.get("will_be_anomalous"),
            "channel_flagged": forecast.get("channel_flagged"),
            "reason": forecast.get("reason"),
            "timestamp": forecast.get("timestamp"),
        } if forecast else None,
        "last_voice_alert": state["last_voice"].get(mid),
    }


def _known_machines():
    return sorted(set(FAN_IDS) | set(state["vib_score"]) | set(state["hsp_score"])
                  | set(state["fusion"]) | set(state["hsp_forecast"]))


@app.get("/api/machines")
async def get_machines():
    """Per-machine snapshot: latest vibration/heat-sound-power scores, fusion
    decision, forecast, and voice alert. One call gives the whole fleet state —
    this is the read model for the dashboard and for an SLM layer on top."""
    return {"machines": [machine_snapshot(mid) for mid in _known_machines()],
            "language": state["language"], "placement": state["placement"]}


def _answer_question(question: str):
    """Placeholder brain for the interactive voicebot: keyword intents answered
    from live fleet state. The planned SLM layer replaces THIS FUNCTION ONLY —
    same contract: question in, (machine_id | None, English answer) out."""
    import re
    ql = question.lower()
    m = re.search(r"(?:pump|fan|machine)\s*(?:number\s*)?(\d+)", ql)
    if m:
        mid = f"fan_{int(m.group(1)):02d}"
        snap = machine_snapshot(mid)
        label = snap["label"]
        if snap["status"] == "no_data":
            return mid, f"No live data for {label} yet. It is being monitored."
        opening = {"alert": f"{label} has an active maintenance alert.",
                   "watch": f"{label} is under watch.",
                   }.get(snap["status"], f"{label} is healthy.")
        parts = [opening]
        if snap["fusion"] and snap["fusion"].get("explanation"):
            parts.append(snap["fusion"]["explanation"])
        scores = []
        if snap["vibration_score"] is not None:
            scores.append(f"vibration {snap['vibration_score']:.2f}")
        if snap["hsp_score"] is not None:
            scores.append(f"heat-sound-power {snap['hsp_score']:.2f}")
        if scores:
            parts.append("Latest scores: " + ", ".join(scores) + ".")
        if snap["forecast"] and snap["forecast"].get("will_be_anomalous"):
            parts.append(f"Predictive warning on {snap['forecast']['channel_flagged']}.")
        pm = snap.get("pm")
        if pm and pm["verdict"] == "ANOMALOUS":
            via = (", ".join(pm["faulted_channel_labels"])
                   or f"{pm['spike_events']} stall events")
            parts.append(f"Predictive maintenance: {pm['fault_code']} "
                         f"detected via {via}; maintenance {pm['maintenance']}.")
        elif pm:
            parts.append("Predictive maintenance sees no fault developing.")
        return mid, " ".join(parts)
    snaps = [machine_snapshot(x) for x in _known_machines()]
    alerts = [s for s in snaps if s["status"] == "alert"]
    watch = [s for s in snaps if s["status"] == "watch"]
    if any(w in ql for w in ("alert", "alarm", "problem", "fault", "wrong",
                             "issue", "attention", "broken")):
        if not alerts and not watch:
            return None, "No machines need attention right now."
        bits = []
        if alerts:
            bits.append("maintenance alerts on " + ", ".join(s["label"] for s in alerts))
        if watch:
            bits.append("watch status on " + ", ".join(s["label"] for s in watch))
        return (alerts or watch)[0]["machine_id"], "There are " + "; ".join(bits) + "."
    if any(w in ql for w in ("status", "overview", "summary", "health", "fleet",
                             "overall", "how many", "everything")):
        ok = sum(1 for s in snaps if s["status"] == "ok")
        nod = sum(1 for s in snaps if s["status"] == "no_data")
        return None, (f"Fleet of {len(snaps)} machines: {ok} healthy, "
                      f"{len(watch)} on watch, {len(alerts)} on alert"
                      + (f", {nod} with no live data yet" if nod else "") + ".")
    return None, ("I can answer questions like: how is pump three, which machines "
                  "have alerts, or give me a fleet summary.")


@app.post("/api/voicebot/ask")
async def voicebot_ask(request: Request):
    """Interactive voicebot. Send audio (Content-Type: audio/*, raw body) for
    Sarvam speech-to-text, or JSON {"text": ...} — then the question is answered
    from live fleet state, translated to the active language, and spoken via the
    configured TTS. Returns the answer + audio URL and broadcasts a voicebot_qa
    event so every open dashboard sees the exchange."""
    ctype = request.headers.get("content-type", "")
    language = request.query_params.get("language") or state["language"]
    fast_tts = str(request.query_params.get("fast", "0")).lower() in ("1", "true", "yes", "on")
    provider = voice_alerts.get_provider()
    question = None
    if ctype.startswith("audio/"):
        audio = await request.body()
        stt = getattr(provider, "transcribe", None)
        result = await asyncio.to_thread(stt, audio, ctype) if stt else None
        if not result or not result.get("transcript"):
            return {"ok": False, "error": "stt_unavailable",
                    "detail": "Sarvam STT not configured (set SARVAM_API_KEY); "
                              "the page falls back to browser speech recognition."}
        question = result["transcript"].strip()
    else:
        body = await request.json()
        question = (body.get("text") or "").strip()
        language = body.get("language") or language
    if not question:
        return {"ok": False, "error": "empty_question"}

    # brain: the on-device SLM reasons over the live analysis output (both
    # Isolation Forest detectors + fusion); the rule-based answerer is the
    # safety net so the voicebot never goes silent. All blocking calls run
    # off the event loop so dashboards stay live during generation.
    snaps = [machine_snapshot(m) for m in _known_machines()]
    brain, mid, answer_en = "rules", None, None
    slm = await asyncio.to_thread(slm_agent.answer, question, snaps)
    if slm and slm.get("answer_en"):
        answer_en = slm["answer_en"]
        mid = slm.get("machine_id")
        brain = f"slm:{slm['model']}"
    if not answer_en:
        mid, answer_en = _answer_question(question)

    answer = answer_en
    if language != "en":
        answer = await asyncio.to_thread(provider.translate, voice_alerts.Alert(
            machine=machine_label(mid or "plant"), message_id="",
            language=language, raw_english=answer_en))
    audio_url = None
    if not fast_tts:
        fname = f"qa_{int(time.time() * 1000)}.wav"
        audio_path = await asyncio.to_thread(
            provider.speak, answer, language, str(_AUDIO_DIR / fname))
        audio_url = f"/audio/{fname}" if audio_path else None
    payload = {
        "ok": True, "question": question, "answer": answer,
        "answer_english": answer_en, "machine_id": mid,
        "language": language,
        "language_name": voice_alerts.LANGUAGES.get(language, language),
        "provider": provider.name, "brain": brain, "audio_url": audio_url,
        "fast_tts": bool(fast_tts),
    }
    await publish({
        "event_type": "voicebot_qa", "machine_id": mid or "fleet",
        "timestamp": now_iso(), "source_device": "snapdragon_ai_pc",
        "device_role": "voicebot",
        "question": question, "answer": answer, "language": language,
        "provider": provider.name, "brain": brain, "audio_url": audio_url,
    })
    return payload


@app.post("/api/voicebot/say")
async def voicebot_say(request: Request):
    """Voice an alert on demand. Body: {machine_id?, channel?, text?, language?,
    is_forecast?}. With `text` it speaks a free-form sentence (the hook the SLM
    layer will use); without it, the canonical phrase for `channel` is used."""
    body = await request.json()
    event = await emit_voice_alert(
        body.get("machine_id", "fan_01"),
        body.get("channel", "vibration"),
        is_forecast=bool(body.get("is_forecast")),
        text=body.get("text"),
        language=body.get("language"),
    )
    return {"ok": event is not None, "event": event}


@app.post("/api/ask")
async def ask_sop(request: Request):
    """Judge/operator Q&A over the site SOP. Body: {"text": ..., "language"?: "hi"}.
    Grounded RAG: retrieval from the SOP index, SLM answer with §-citations,
    retrieval-only fallback when the model is down. Distinct from
    /api/voicebot/ask, which answers from LIVE fleet state — this endpoint
    answers from site POLICY (response times, escalation, pairing rules)."""
    body = await request.json()
    question = (body.get("text") or "").strip()
    if not question:
        return {"ok": False, "error": "empty_question"}
    if grounding["index"] is None:
        return {"ok": False, "error": "grounding_unavailable",
                "detail": "SOP index not loaded (pip install chromadb and restart)"}
    lang_code = (body.get("language") or "en").lower()
    language = voice_alerts.LANGUAGES.get(lang_code, "English")
    result = await asyncio.to_thread(
        grounded_agent.answer_question, grounding["index"], question, language)
    await publish({
        "event_type": "sop_qa", "machine_id": "fleet", "timestamp": now_iso(),
        "source_device": "snapdragon_ai_pc", "device_role": "sop_grounding",
        "question": question, "answer": result["text"],
        "sections": result["sections"], "path": result["path"],
    })
    return {"ok": True, "question": question, "answer": result["text"],
            "sections": result["sections"], "path": result["path"],
            "language": lang_code}


@app.post("/api/heartbeat")
async def heartbeat(request: Request):
    hb = await request.json()
    if hb.get("device") == "phone":
        battery = hb.get("battery_percent")
        if battery is not None:
            state["phone"]["battery"] = battery
            state["phone"]["battery_source"] = hb.get("source", "battery_status_api")
        state["phone"]["last_seen"] = time.time()
    await _update_placement()
    await _send_all(dash_clients, status_snapshot())
    return {"ok": True}


@app.get("/qr")
async def qr(text: str):
    import io
    try:
        import qrcode
        import qrcode.image.svg
    except ModuleNotFoundError:
        safe = (text.replace("&", "&amp;")
                    .replace("<", "&lt;")
                    .replace(">", "&gt;"))
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="160" viewBox="0 0 160 160">'
            '<rect width="160" height="160" rx="18" fill="#ffffff"/>'
            '<rect x="12" y="12" width="136" height="136" rx="12" fill="#111827"/>'
            '<text x="80" y="68" text-anchor="middle" font-size="16" font-family="monospace" fill="#ffffff">QR</text>'
            '<text x="80" y="92" text-anchor="middle" font-size="10" font-family="monospace" fill="#9ca3af">install qrcode</text>'
            f'<title>{safe}</title>'
            '</svg>'
        )
        return Response(svg, media_type="image/svg+xml")
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    return Response(buf.getvalue(), media_type="image/svg+xml")


@app.websocket("/ws/dashboard")
async def ws_dashboard(ws: WebSocket):
    await ws.accept()
    dash_clients.add(ws)
    await ws.send_json({"type": "history", "events": event_store.tail(80)})
    await ws.send_json(status_snapshot())
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        dash_clients.discard(ws)


@app.websocket("/ws/phone")
async def ws_phone(ws: WebSocket):
    await ws.accept()
    phone_clients.add(ws)
    state["phone"]["last_seen"] = time.time()
    await _send_all(dash_clients, status_snapshot())
    try:
        while True:
            await ws.receive_text()  # keepalive pings from the page
            state["phone"]["last_seen"] = time.time()
    except WebSocketDisconnect:
        pass
    finally:
        phone_clients.discard(ws)
        await _send_all(dash_clients, status_snapshot())


@app.on_event("startup")
async def _status_ticker():
    async def tick():
        while True:
            await asyncio.sleep(5)
            await _send_all(dash_clients, status_snapshot())
    asyncio.get_running_loop().create_task(tick())
    # pre-load the SLM into memory so the first spoken question answers fast
    asyncio.get_running_loop().run_in_executor(None, slm_agent.warm_up)
    # build/load the SOP grounding index (chroma) without blocking startup
    asyncio.get_running_loop().run_in_executor(None, _load_grounding_blocking)
    app.state.resolutions = ResolutionStore(
        log_path=str(BASE / "pc_orchestrator" / "resolutions.jsonl"),
        persist_dir=str(BASE / "chroma_resolutions"),
    )
    app.state.tickets = TicketStore(
        log_path=str(BASE / "pc_orchestrator" / "tickets.jsonl"),
    )
    app.state.sop_index = grounding["index"]
    app.state.sop_appendix = grounding["appendix"]
    # analyse the workflow fleet with the final detector (cached by mtime —
    # first-ever run takes ~40 s, later boots are instant), then start the
    # live simulated CSV stream for the floor page
    asyncio.get_running_loop().create_task(_fleet_startup())


async def _fleet_startup():
    try:
        await asyncio.to_thread(csv_analysis.warm_up)
        state["fleet_ready"] = True
        print(f"[fleet] PM analysis ready for "
              f"{len(csv_analysis.machine_ids())} machines")
        await asyncio.to_thread(fleet_stream.stream.load)
        app.state.sop_index = grounding["index"]
        app.state.sop_appendix = grounding["appendix"]
        print("[fleet] live CSV stream loaded — broadcasting")
        asyncio.get_running_loop().create_task(_fleet_stream_loop())
    except Exception as exc:
        print(f"[fleet] startup failed ({exc}) — PM view unavailable")


async def _fleet_stream_loop():
    """Broadcast one simulated packet per machine per tick. Not persisted to
    the event log (it's a replay, not a detection event) and skipped entirely
    while no dashboard is connected."""
    while True:
        await asyncio.sleep(STREAM_INTERVAL_S)
        if not dash_clients or not fleet_stream.stream.loaded:
            continue
        try:
            await _send_all(dash_clients, fleet_stream.stream.tick())
        except Exception as exc:
            print(f"[fleet] stream tick failed: {exc}")


BASE = Path(__file__).resolve().parent.parent
_AUDIO_DIR = Path("/tmp/dhwani_audio")
_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
app.include_router(resolution_router)
app.mount("/phone", StaticFiles(directory=BASE / "phone_web", html=True), name="phone")
app.mount("/audio", StaticFiles(directory=str(_AUDIO_DIR)), name="audio")
# dashboard assets (fonts, floor_data, index.html) under /static; floor.html is served
# at / by the root route above. Keeping this last so explicit routes take priority.
app.mount("/fonts", StaticFiles(directory=BASE / "dashboard" / "fonts"), name="fonts")
app.mount("/floor_data", StaticFiles(directory=BASE / "dashboard" / "floor_data"), name="floor_data")
app.mount("/fleet_data", StaticFiles(directory=BASE / "dashboard" / "fleet_data"), name="fleet_data")
app.mount("/", StaticFiles(directory=BASE / "dashboard", html=True), name="dashboard")
