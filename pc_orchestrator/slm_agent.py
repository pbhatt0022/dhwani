"""Agentic SLM layer: the voicebot's brain, running fully on-device via Ollama.

The flow the voicebot follows for every spoken question:

    Sarvam STT (query) ──► this agent
                              │ fetches the live ANALYSIS OUTPUT — the same
                              │ per-machine snapshots /api/machines serves
                              │ (Isolation Forest scores from both the
                              │ accelerometer and the Adafruit heat/sound/power
                              │ node, fusion decisions, forecasts)
                              ▼
                       local SLM (phi4-mini) reasons over that state
                              │ one concise English answer
                              ▼
             api_server translates it ──► Sarvam TTS ──► spoken to the operator

Zero cloud in the reasoning loop. If Ollama is down, the model is missing, or a
call times out, the caller (api_server.voicebot_ask) falls back to its rule-based
answerer — the voicebot never goes silent.

Config (env):
    OLLAMA_URL          default http://localhost:11434
    DHWANI_SLM_MODEL    preferred model (falls back to OLLAMA_MODEL, then phi4-mini)
    DHWANI_SLM_TIMEOUT  seconds per generation call (default 30)
    DHWANI_SLM=off      disable the SLM entirely (rules-only voicebot)
"""
import json
import os
import re
import time
import urllib.request

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
MODEL = (os.environ.get("DHWANI_SLM_MODEL")
         or os.environ.get("OLLAMA_MODEL") or "phi4-mini")
TIMEOUT_S = float(os.environ.get("DHWANI_SLM_TIMEOUT", "30"))

SYSTEM_PROMPT = """You are Dhwani, the voice assistant of a factory condition-monitoring system for rotating machinery. You are given the LIVE fleet state as JSON: one entry per machine with its status (ok / watch / alert / no_data), the latest anomaly scores from two independent detectors (vibration = accelerometer node, hsp = heat/sound/power node, both 0..1 where >=0.7 is anomalous), the flagged channel, the fusion engine's decision and explanation, and any predictive forecast.

Most machines also carry a "pm" block from the predictive-maintenance analyzer (per-channel profile + Isolation Forest + frozen-anchor detector, benchmark F1 0.98): verdict HEALTHY/ANOMALOUS, which channels faulted, the likely fault cause, spike (stall) event count, and days_to_maintenance (0 = maintenance needed now, null = not within the 14-day horizon).

Answer the operator's question from this state ONLY — never invent readings. Machines are labelled Pump 1..8 (ids fan_01..fan_08).

Rules:
- Answer in ONE to THREE short spoken-style sentences. No markdown, no lists, no code.
- Say scores to two decimals only when they matter to the answer.
- If a machine has status no_data, say it has no live data yet.
- If asked something unrelated to the machines, briefly redirect to what you can help with.
- Your answer will be translated and spoken aloud, so keep it plain and clear."""

# probe cache so a dead Ollama doesn't add latency to every question
_probe = {"at": 0.0, "ok": False}


def available() -> bool:
    """Quick health probe: is Ollama up and is the model present? Cached 30 s."""
    if os.environ.get("DHWANI_SLM", "").lower() in ("off", "0", "false"):
        return False
    now = time.time()
    if now - _probe["at"] < 30:
        return _probe["ok"]
    ok = False
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=2) as r:
            names = [m.get("name", "") for m in json.load(r).get("models", [])]
            ok = any(n == MODEL or n.startswith(MODEL + ":") for n in names)
    except Exception:
        ok = False
    _probe.update(at=now, ok=ok)
    return ok


def _compact_state(machines: list) -> list:
    """Strip the snapshots to what the SLM needs — small context, fast generation."""
    out = []
    for m in machines:
        entry = {"id": m["machine_id"], "label": m["label"], "status": m["status"]}
        if m.get("vibration_score") is not None:
            entry["vibration_score"] = round(m["vibration_score"], 2)
        if m.get("hsp_score") is not None:
            entry["hsp_score"] = round(m["hsp_score"], 2)
        if m.get("hsp_channel"):
            entry["flagged_channel"] = m["hsp_channel"]
        f = m.get("fusion")
        if f:
            entry["decision"] = f.get("decision")
            entry["explanation"] = f.get("explanation")
        fc = m.get("forecast")
        if fc and fc.get("will_be_anomalous"):
            entry["forecast"] = f"may fail soon ({fc.get('channel_flagged')})"
        pm = m.get("pm")
        if pm:
            entry["pm"] = {
                "verdict": pm.get("verdict"),
                "faulted_channels": pm.get("faulted_channel_labels") or [],
                "fault_cause": pm.get("fault_code"),
                "spike_events": pm.get("spike_events"),
                "days_to_maintenance": pm.get("days_to_maintenance"),
                "maintenance": pm.get("maintenance"),
            }
        out.append(entry)
    return out


def _machine_from_text(*texts) -> str | None:
    for t in texts:
        m = re.search(r"(?:pump|fan|machine)[\s_]*(?:number\s*)?(\d+)", (t or "").lower())
        if m and 1 <= int(m.group(1)) <= 99:
            return f"fan_{int(m.group(1)):02d}"
    return None


def answer(question: str, machines: list) -> dict | None:
    """question + live analysis snapshots -> {'answer_en', 'machine_id', 'model'}.
    Returns None on any failure so the caller can fall back to rules."""
    if not available():
        return None
    try:
        payload = json.dumps({
            "model": MODEL,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT
                 + "\n\nLIVE FLEET STATE:\n" + json.dumps(_compact_state(machines))},
                {"role": "user", "content": question},
            ],
            "stream": False,
            "options": {"temperature": 0.2, "num_predict": 160},
        }).encode()
        req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=payload,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            text = (json.load(r).get("message") or {}).get("content", "").strip()
        if not text:
            return None
        # models sometimes wrap answers in quotes or emit thinking tags — clean up
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip().strip('"')
        return {"answer_en": text,
                "machine_id": _machine_from_text(question, text),
                "model": MODEL}
    except Exception as exc:
        print(f"[slm_agent] falling back to rules ({exc})")
        return None


PM_ALERT_PROMPT = """You are Dhwani's alert writer. Given one machine's predictive-maintenance report as JSON, write ONE or TWO short spoken-style sentences telling an operator: which machine, what is wrong (faulted channels / fault cause / spike events), and when maintenance is needed (days_to_maintenance: 0 means now, null means not within the horizon). Plain words, no markdown, no numbers beyond what matters. The sentence will be translated and spoken aloud."""


def compose_pm_alert(label: str, pm_report: dict) -> dict:
    """SLM -> voicebot direction: turn a PM analyzer report into a spoken alert
    sentence. Falls back to a deterministic template when the SLM is down, so
    the voice path never goes silent."""
    compact = {
        "machine": label,
        "verdict": pm_report.get("verdict"),
        "faulted_channels": pm_report.get("faulted_channel_labels") or [],
        "fault_cause": pm_report.get("fault_code"),
        "fault_reason": pm_report.get("fault_reason"),
        "spike_events": pm_report.get("spike_events"),
        "days_to_maintenance": pm_report.get("days_to_maintenance"),
        "maintenance": pm_report.get("maintenance"),
    }
    if available():
        try:
            payload = json.dumps({
                "model": MODEL,
                "messages": [
                    {"role": "system", "content": PM_ALERT_PROMPT},
                    {"role": "user", "content": json.dumps(compact)},
                ],
                "stream": False,
                "options": {"temperature": 0.2, "num_predict": 120},
            }).encode()
            req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=payload,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
                text = (json.load(r).get("message") or {}).get("content", "").strip()
            text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip().strip('"')
            if text:
                return {"text": text, "brain": f"slm:{MODEL}"}
        except Exception as exc:
            print(f"[slm_agent] compose_pm_alert fell back to template ({exc})")
    # deterministic template fallback
    if compact["verdict"] != "ANOMALOUS":
        text = f"{label} is healthy. No maintenance needed within the forecast horizon."
    else:
        cause = compact["fault_cause"] or "anomaly"
        via = (", ".join(compact["faulted_channels"])
               if compact["faulted_channels"]
               else f"{compact['spike_events']} stall events")
        when = ("now" if compact["days_to_maintenance"] == 0
                else f"in about {compact['days_to_maintenance']} days"
                if compact["days_to_maintenance"] is not None
                else "soon")
        text = (f"{label} is anomalous: {cause}, detected via {via}. "
                f"Maintenance is needed {when}.")
    return {"text": text, "brain": "rules"}


def warm_up():
    """Fire a tiny generation so the model is loaded into memory before the first
    real question (cold load can take many seconds; warm calls are fast)."""
    if not available():
        return
    try:
        payload = json.dumps({"model": MODEL, "prompt": "ok", "stream": False,
                              "options": {"num_predict": 1},
                              "keep_alive": "30m"}).encode()
        req = urllib.request.Request(f"{OLLAMA_URL}/api/generate", data=payload,
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=120).read()
        print(f"[slm_agent] {MODEL} warmed up")
    except Exception as exc:
        print(f"[slm_agent] warm-up skipped ({exc})")


if __name__ == "__main__":
    # quick self-check against a fake fleet
    fleet = [{"machine_id": "fan_03", "label": "Pump 3", "status": "alert",
              "vibration_score": 0.91, "hsp_score": 0.88, "hsp_channel": "temp_c",
              "fusion": {"decision": "maintenance_alert",
                         "explanation": "Overheating with abnormal vibration."},
              "forecast": None},
             {"machine_id": "fan_01", "label": "Pump 1", "status": "ok",
              "vibration_score": 0.12, "hsp_score": None, "hsp_channel": None,
              "fusion": None, "forecast": None}]
    print("available:", available())
    t0 = time.time()
    print(answer("which machines need attention right now?", fleet))
    print(f"({time.time() - t0:.1f}s)")
