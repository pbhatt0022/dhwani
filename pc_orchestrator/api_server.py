"""Dhwani control hub: events API, WebSockets, dashboard + phone web app hosting.

Run from the repo root:
    uvicorn pc_orchestrator.api_server:app --host 0.0.0.0 --port 8000
"""
import asyncio
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

from . import event_store, fusion_engine, pc_vision_fallback, placement_policy, ticket_generator

VISION_TIMEOUT_S = 8.0
WINDOWS_TO_FULL_PERSISTENCE = 3  # consecutive anomaly windows until persistence_score = 1.0

app = FastAPI(title="Dhwani")

state = {
    "placement": "phone",
    "phone": {"battery": 100, "battery_source": "unknown", "last_seen": 0.0},
    "uno_q": {"last_seen": 0.0},
    "consecutive_anomalies": {},  # machine_id -> count
    "pending": {},                # event_id -> sensor event awaiting visual confirmation
}
dash_clients = set()
phone_clients = set()


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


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
        "devices": {
            "uno_q": {"online": now - state["uno_q"]["last_seen"] < 10},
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


async def _handle_vibration(ev):
    state["uno_q"]["last_seen"] = time.time()
    mid = ev["machine_id"]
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
        persistence_score=min(1.0, consecutive / WINDOWS_TO_FULL_PERSISTENCE),
        anomaly_duration_s=duration_s,
        vision_available=vision is not None,
    )
    await publish({
        "event_type": "fusion", "event_id": sensor["event_id"], "machine_id": mid,
        "timestamp": now_iso(), "source_device": "snapdragon_ai_pc",
        "device_role": "fusion_orchestrator", **result,
    })
    if result["decision"] == "maintenance_alert":
        await publish(ticket_generator.make_ticket(mid, result, now_iso()))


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
    state["pending"].clear()
    state["consecutive_anomalies"].clear()
    await _send_all(dash_clients, {"type": "reset"})
    return {"ok": True}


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
    import qrcode
    import qrcode.image.svg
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


BASE = Path(__file__).resolve().parent.parent
app.mount("/phone", StaticFiles(directory=BASE / "phone_web", html=True), name="phone")
app.mount("/", StaticFiles(directory=BASE / "dashboard", html=True), name="dashboard")
