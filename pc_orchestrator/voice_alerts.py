"""Regional-language voice + translation for Dhwani alerts â€” provider-agnostic.

The floor supervisor who needs to hear "Pump 1 is overheating" may not read English.
This module turns the alert text Dhwani already generates into a translated string
AND a spoken audio clip, in an Indian language, through a swappable provider.

WHY THIS SHAPE. At build time we don't yet know Sarvam's exact API surface (their
edge-vs-hosted story is covered in the Sarvam session). So the code is written to a
small interface â€” Translator.translate() and TTS.speak() â€” with two backends:

  - SarvamProvider    : the intended production path (Indian-language TTS + translate).
                        Endpoint/keys are read from env; fill in once confirmed.
  - EchoProvider      : no network, no model. Returns the text unchanged and writes a
                        silent/placeholder clip. Guarantees the pipeline and the demo
                        run even with no provider configured. Default.

Swapping providers is one line (get_provider("sarvam"|"echo")), so the
rest of the system â€” and the demo â€” never blocks on the Sarvam integration landing.

Alerts are a small, fixed set of strings, so we also keep a hand-checked phrase table
for the most common alerts per language. When present it's used verbatim (fast, and
correct for the demo); otherwise we fall back to the configured translator. This means
even the EchoProvider can show real regional text for the canonical fault messages.
"""
from __future__ import annotations

import os
import base64
import json
import urllib.request
import tempfile
import wave
import struct
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Supported languages (extend freely; codes follow common BCP-47-ish usage)
# ---------------------------------------------------------------------------
LANGUAGES = {
    "hi": "Hindi",
    "ta": "Tamil",
    "te": "Telugu",
    "kn": "Kannada",
    "mr": "Marathi",
    "bn": "Bengali",
    "gu": "Gujarati",
    "en": "English",
}

# Hand-checked translations for the canonical alert phrases Dhwani emits. Keyed by a
# stable message id, then language. These are the exact strings a supervisor hears in
# the demo, so they're verified rather than machine-translated on the fly. Machine
# translation (Sarvam / local SLM) handles anything not in this table.
PHRASE_TABLE = {
    "overheat": {
        "en": "Warning: {machine} is overheating.",
        "hi": "à¤šà¥‡à¤¤à¤¾à¤µà¤¨à¥€: {machine} à¤…à¤§à¤¿à¤• à¤—à¤°à¤® à¤¹à¥‹ à¤°à¤¹à¥€ à¤¹à¥ˆà¥¤",
        "ta": "à®Žà®šà¯à®šà®°à®¿à®•à¯à®•à¯ˆ: {machine} à®…à®¤à®¿à®• à®µà¯†à®ªà¯à®ªà®®à®Ÿà¯ˆà®•à®¿à®±à®¤à¯.",
        "te": "à°¹à±†à°šà±à°šà°°à°¿à°•: {machine} à°µà±‡à°¡à±†à°•à±à°•à±à°¤à±‹à°‚à°¦à°¿.",
        "kn": "à²Žà²šà³à²šà²°à²¿à²•à³†: {machine} à²…à²§à²¿à²• à²¬à²¿à²¸à²¿à²¯à²¾à²—à³à²¤à³à²¤à²¿à²¦à³†.",
        "mr": "à¤‡à¤¶à¤¾à¤°à¤¾: {machine} à¤œà¤¾à¤¸à¥à¤¤ à¤—à¤°à¤® à¤¹à¥‹à¤¤ à¤†à¤¹à¥‡.",
        "bn": "à¦¸à¦¤à¦°à§à¦•à¦¤à¦¾: {machine} à¦…à¦¤à¦¿à¦°à¦¿à¦•à§à¦¤ à¦—à¦°à¦® à¦¹à¦šà§à¦›à§‡à¥¤",
        "gu": "àªšà«‡àª¤àªµàª£à«€: {machine} àªµàª§à« àª—àª°àª® àª¥àªˆ àª°àª¹à«€ àª›à«‡.",
    },
    "abnormal_sound": {
        "en": "Warning: {machine} has an abnormal sound.",
        "hi": "à¤šà¥‡à¤¤à¤¾à¤µà¤¨à¥€: {machine} à¤¸à¥‡ à¤…à¤¸à¤¾à¤®à¤¾à¤¨à¥à¤¯ à¤†à¤µà¤¾à¤œà¤¼ à¤† à¤°à¤¹à¥€ à¤¹à¥ˆà¥¤",
        "ta": "à®Žà®šà¯à®šà®°à®¿à®•à¯à®•à¯ˆ: {machine} à®‡à®²à¯ à®‡à®¯à®²à¯à®ªà®±à¯à®± à®’à®²à®¿ à®‰à®³à¯à®³à®¤à¯.",
        "te": "à°¹à±†à°šà±à°šà°°à°¿à°•: {machine} à°¨à±à°‚à°¡à°¿ à°…à°¸à°¾à°§à°¾à°°à°£ à°¶à°¬à±à°¦à°‚ à°µà°¸à±à°¤à±‹à°‚à°¦à°¿.",
        "kn": "à²Žà²šà³à²šà²°à²¿à²•à³†: {machine} à²¨à²¿à²‚à²¦ à²…à²¸à²¾à²®à²¾à²¨à³à²¯ à²¶à²¬à³à²¦ à²¬à²°à³à²¤à³à²¤à²¿à²¦à³†.",
        "mr": "à¤‡à¤¶à¤¾à¤°à¤¾: {machine} à¤®à¤§à¥‚à¤¨ à¤…à¤¸à¤¾à¤®à¤¾à¤¨à¥à¤¯ à¤†à¤µà¤¾à¤œ à¤¯à¥‡à¤¤ à¤†à¤¹à¥‡.",
        "bn": "à¦¸à¦¤à¦°à§à¦•à¦¤à¦¾: {machine} à¦¥à§‡à¦•à§‡ à¦…à¦¸à§à¦¬à¦¾à¦­à¦¾à¦¬à¦¿à¦• à¦¶à¦¬à§à¦¦ à¦¹à¦šà§à¦›à§‡à¥¤",
        "gu": "àªšà«‡àª¤àªµàª£à«€: {machine} àª®àª¾àª‚àª¥à«€ àª…àª¸àª¾àª®àª¾àª¨à«àª¯ àª…àªµàª¾àªœ àª†àªµà«‡ àª›à«‡.",
    },
    "power_anomaly": {
        "en": "Warning: {machine} is drawing abnormal power.",
        "hi": "à¤šà¥‡à¤¤à¤¾à¤µà¤¨à¥€: {machine} à¤…à¤¸à¤¾à¤®à¤¾à¤¨à¥à¤¯ à¤¬à¤¿à¤œà¤²à¥€ à¤–à¤ªà¤¤ à¤•à¤° à¤°à¤¹à¥€ à¤¹à¥ˆà¥¤",
        "ta": "à®Žà®šà¯à®šà®°à®¿à®•à¯à®•à¯ˆ: {machine} à®…à®šà®¾à®¤à®¾à®°à®£ à®®à®¿à®©à¯à®šà®¾à®°à®¤à¯à®¤à¯ˆ à®Žà®Ÿà¯à®•à¯à®•à®¿à®±à®¤à¯.",
        "te": "à°¹à±†à°šà±à°šà°°à°¿à°•: {machine} à°…à°¸à°¾à°§à°¾à°°à°£ à°µà°¿à°¦à±à°¯à±à°¤à±â€Œà°¨à± à°µà°¿à°¨à°¿à°¯à±‹à°—à°¿à°¸à±à°¤à±‹à°‚à°¦à°¿.",
        "kn": "à²Žà²šà³à²šà²°à²¿à²•à³†: {machine} à²…à²¸à²¾à²®à²¾à²¨à³à²¯ à²µà²¿à²¦à³à²¯à³à²¤à³ à²¬à²³à²¸à³à²¤à³à²¤à²¿à²¦à³†.",
        "mr": "à¤‡à¤¶à¤¾à¤°à¤¾: {machine} à¤…à¤¸à¤¾à¤®à¤¾à¤¨à¥à¤¯ à¤µà¥€à¤œ à¤µà¤¾à¤ªà¤°à¤¤ à¤†à¤¹à¥‡.",
        "bn": "à¦¸à¦¤à¦°à§à¦•à¦¤à¦¾: {machine} à¦…à¦¸à§à¦¬à¦¾à¦­à¦¾à¦¬à¦¿à¦• à¦¬à¦¿à¦¦à§à¦¯à§à§Ž à¦Ÿà¦¾à¦¨à¦›à§‡à¥¤",
        "gu": "àªšà«‡àª¤àªµàª£à«€: {machine} àª…àª¸àª¾àª®àª¾àª¨à«àª¯ àªµà«€àªœàª³à«€ àªµàª¾àªªàª°à«‡ àª›à«‡.",
    },
    "vibration_anomaly": {
        "en": "Warning: {machine} has abnormal vibration.",
        "hi": "à¤šà¥‡à¤¤à¤¾à¤µà¤¨à¥€: {machine} à¤®à¥‡à¤‚ à¤…à¤¸à¤¾à¤®à¤¾à¤¨à¥à¤¯ à¤•à¤‚à¤ªà¤¨ à¤¹à¥ˆà¥¤",
        "ta": "à®Žà®šà¯à®šà®°à®¿à®•à¯à®•à¯ˆ: {machine} à®‡à®²à¯ à®‡à®¯à®²à¯à®ªà®±à¯à®± à®…à®¤à®¿à®°à¯à®µà¯ à®‰à®³à¯à®³à®¤à¯.",
        "te": "à°¹à±†à°šà±à°šà°°à°¿à°•: {machine} à°²à±‹ à°…à°¸à°¾à°§à°¾à°°à°£ à°•à°‚à°ªà°¨à°‚ à°‰à°‚à°¦à°¿.",
        "kn": "à²Žà²šà³à²šà²°à²¿à²•à³†: {machine} à²¨à²²à³à²²à²¿ à²…à²¸à²¾à²®à²¾à²¨à³à²¯ à²•à²‚à²ªà²¨à²µà²¿à²¦à³†.",
        "mr": "à¤‡à¤¶à¤¾à¤°à¤¾: {machine} à¤®à¤§à¥à¤¯à¥‡ à¤…à¤¸à¤¾à¤®à¤¾à¤¨à¥à¤¯ à¤•à¤‚à¤ªà¤¨ à¤†à¤¹à¥‡.",
        "bn": "à¦¸à¦¤à¦°à§à¦•à¦¤à¦¾: {machine} à¦ à¦…à¦¸à§à¦¬à¦¾à¦­à¦¾à¦¬à¦¿à¦• à¦•à¦®à§à¦ªà¦¨ à¦°à¦¯à¦¼à§‡à¦›à§‡à¥¤",
        "gu": "àªšà«‡àª¤àªµàª£à«€: {machine} àª®àª¾àª‚ àª…àª¸àª¾àª®àª¾àª¨à«àª¯ àª•àª‚àªªàª¨ àª›à«‡.",
    },
    "future_anomaly": {
        "en": "Heads up: {machine} may fail soon. Inspection recommended.",
        "hi": "à¤§à¥à¤¯à¤¾à¤¨ à¤¦à¥‡à¤‚: {machine} à¤œà¤²à¥à¤¦ à¤–à¤¼à¤°à¤¾à¤¬ à¤¹à¥‹ à¤¸à¤•à¤¤à¥€ à¤¹à¥ˆà¥¤ à¤œà¤¾à¤à¤š à¤•à¥€ à¤¸à¤²à¤¾à¤¹ à¤¹à¥ˆà¥¤",
        "ta": "à®•à®µà®©à®¿à®•à¯à®•à®µà¯à®®à¯: {machine} à®µà®¿à®°à¯ˆà®µà®¿à®²à¯ à®ªà®´à¯à®¤à®Ÿà¯ˆà®¯à®²à®¾à®®à¯. à®ªà®°à®¿à®šà¯‹à®¤à®©à¯ˆ à®ªà®°à®¿à®¨à¯à®¤à¯à®°à¯ˆà®•à¯à®•à®ªà¯à®ªà®Ÿà¯à®•à®¿à®±à®¤à¯.",
        "te": "à°—à°®à°¨à°¿à°•: {machine} à°¤à±à°µà°°à°²à±‹ à°µà°¿à°«à°²à°‚ à°•à°¾à°µà°šà±à°šà±. à°¤à°¨à°¿à°–à±€ à°¸à°¿à°«à°¾à°°à±à°¸à± à°šà±‡à°¯à°¬à°¡à°¿à°‚à°¦à°¿.",
        "kn": "à²—à²®à²¨à²¿à²¸à²¿: {machine} à²¶à³€à²˜à³à²°à²¦à²²à³à²²à³‡ à²µà²¿à²«à²²à²µà²¾à²—à²¬à²¹à³à²¦à³. à²ªà²°à²¿à²¶à³€à²²à²¨à³† à²¶à²¿à²«à²¾à²°à²¸à³ à²®à²¾à²¡à²²à²¾à²—à²¿à²¦à³†.",
        "mr": "à¤²à¤•à¥à¤· à¤¦à¥à¤¯à¤¾: {machine} à¤²à¤µà¤•à¤°à¤š à¤¬à¤¿à¤˜à¤¡à¥‚ à¤¶à¤•à¤¤à¥‡. à¤¤à¤ªà¤¾à¤¸à¤£à¥€à¤šà¥€ à¤¶à¤¿à¤«à¤¾à¤°à¤¸.",
        "bn": "à¦¸à¦¤à¦°à§à¦• à¦¥à¦¾à¦•à§à¦¨: {machine} à¦¶à§€à¦˜à§à¦°à¦‡ à¦¬à¦¿à¦•à¦² à¦¹à¦¤à§‡ à¦ªà¦¾à¦°à§‡à¥¤ à¦ªà¦°à¦¿à¦¦à¦°à§à¦¶à¦¨à§‡à¦° à¦¸à§à¦ªà¦¾à¦°à¦¿à¦¶à¥¤",
        "gu": "àª§à«àª¯àª¾àª¨ àª†àªªà«‹: {machine} àªŸà«‚àª‚àª• àª¸àª®àª¯àª®àª¾àª‚ àª¨àª¿àª·à«àª«àª³ àª¥àªˆ àª¶àª•à«‡. àª¤àªªàª¾àª¸àª¨à«€ àª­àª²àª¾àª®àª£.",
    },
}

# Map a detector's flagged channel -> canonical message id
CHANNEL_TO_MESSAGE = {
    "temp_c": "overheat",
    "sound_rms": "abnormal_sound",
    "power_w": "power_anomaly",
    "vibration": "vibration_anomaly",
}


@dataclass
class Alert:
    """One alert ready for localisation."""
    machine: str                     # e.g. "Pump 1"
    message_id: str                  # key into PHRASE_TABLE, e.g. "overheat"
    language: str = "en"             # target language code
    raw_english: Optional[str] = None  # optional free-form text if not a canonical id


# ---------------------------------------------------------------------------
# Provider interface
# ---------------------------------------------------------------------------
class VoiceTranslationProvider:
    """Backends implement translate() and speak(). Both are best-effort: on any
    failure they must degrade gracefully rather than raise, so the alert path and
    the demo never break."""

    name = "base"

    def translate(self, alert: Alert) -> str:
        raise NotImplementedError

    def speak(self, text: str, language: str, out_path: str) -> Optional[str]:
        raise NotImplementedError

    # shared helper: resolve the display/spoken text for an alert
    def resolve_text(self, alert: Alert) -> str:
        table = PHRASE_TABLE.get(alert.message_id)
        if table:
            tmpl = table.get(alert.language) or table.get("en")
            return tmpl.format(machine=alert.machine)
        # not a canonical phrase -> defer to the backend translator on the raw text
        base = alert.raw_english or f"Alert on {alert.machine}."
        if alert.language == "en":
            return base
        return self.translate(Alert(machine=alert.machine, message_id="",
                                    language=alert.language, raw_english=base))


class EchoProvider(VoiceTranslationProvider):
    """No network, no model. Uses the verified phrase table for canonical alerts
    (so regional text still shows in the demo), echoes anything else, and writes a
    short placeholder tone as the 'spoken' clip. Always available; the safe default."""

    name = "echo"

    def translate(self, alert: Alert) -> str:
        # echo: return the raw English unchanged (canonical phrases handled upstream)
        return alert.raw_english or f"Alert on {alert.machine}."

    def speak(self, text: str, language: str, out_path: str) -> Optional[str]:
        return _write_placeholder_wav(out_path, seconds=0.6)


class SarvamProvider(VoiceTranslationProvider):
    """Production path: Sarvam Indian-language translate + TTS + STT
    (api.sarvam.ai â€” translate=mayura, TTS=bulbul, STT=saaras). Reads config from
    env so no secrets live in code:
        SARVAM_API_KEY        subscription key (required to activate)
        SARVAM_BASE_URL       default https://api.sarvam.ai
        SARVAM_TTS_MODEL      default bulbul:v2   SARVAM_TTS_SPEAKER  default anushka
        SARVAM_STT_MODEL      default saaras:v3
        SARVAM_TRANSLATE_MODEL default mayura:v1
    If unset or a call fails, we fall back to the phrase table / placeholder so
    nothing breaks. Uses the standard library HTTP client so the hub does not need requests."""

    name = "sarvam"

    def __init__(self):
        self.api_key = os.environ.get("SARVAM_API_KEY")
        self.base = os.environ.get("SARVAM_BASE_URL", "https://api.sarvam.ai")
        self.tts_path = os.environ.get("SARVAM_TTS_PATH", "/text-to-speech")
        self.tr_path = os.environ.get("SARVAM_TRANSLATE_PATH", "/translate")
        self.stt_path = os.environ.get("SARVAM_STT_PATH", "/speech-to-text")
        self.tts_model = os.environ.get("SARVAM_TTS_MODEL", "bulbul:v2")
        self.tts_speaker = os.environ.get("SARVAM_TTS_SPEAKER") or (
            "shubh" if self.tts_model.startswith("bulbul:v3") else "anushka")
        self.stt_model = os.environ.get("SARVAM_STT_MODEL", "saaras:v3")
        self.tr_model = os.environ.get("SARVAM_TRANSLATE_MODEL", "mayura:v1")

    def translate(self, alert: Alert) -> str:
        text = alert.raw_english or f"Alert on {alert.machine}."
        if not self.api_key:
            return text
        try:
            data = _post_json(
                self.base + self.tr_path,
                {"api-subscription-key": self.api_key},
                {"input": text, "source_language_code": "en-IN",
                 "target_language_code": _sarvam_lang(alert.language),
                 "model": self.tr_model},
                timeout=8,
            )
            return data.get("translated_text") or text
        except Exception as exc:
            print(f"[sarvam.translate] falling back ({exc})")
            return text

    def speak(self, text: str, language: str, out_path: str) -> Optional[str]:
        if not self.api_key:
            return _write_placeholder_wav(out_path)
        try:
            data = _post_json(
                self.base + self.tts_path,
                {"api-subscription-key": self.api_key},
                {"text": text, "target_language_code": _sarvam_lang(language),
                 "speaker": self.tts_speaker, "model": self.tts_model,
                 "speech_sample_rate": 22050},
                timeout=12,
            )
            audios = data.get("audios") or []
            if audios:
                Path(out_path).parent.mkdir(parents=True, exist_ok=True)
                Path(out_path).write_bytes(base64.b64decode(audios[0]))
                return out_path
            return _write_placeholder_wav(out_path)
        except Exception as exc:
            print(f"[sarvam.speak] falling back ({exc})")
            return _write_placeholder_wav(out_path)

    def transcribe(self, audio_bytes: bytes, mime: str = "audio/wav",
                   language_code: str = "unknown") -> Optional[dict]:
        # Browser speech recognition covers demo voice input. Keep Sarvam STT out
        # until the exact multipart contract is locked down.
        return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
_PROVIDERS = {
    "echo": EchoProvider,
    "sarvam": SarvamProvider,
}


def get_provider(name: str = None) -> VoiceTranslationProvider:
    """Pick a provider. Order of precedence: explicit arg, DHWANI_VOICE_PROVIDER env,
    then sarvam automatically when SARVAM_API_KEY is set, else 'echo'
    (always-works default)."""
    default = "sarvam" if os.environ.get("SARVAM_API_KEY") else "echo"
    name = (name or os.environ.get("DHWANI_VOICE_PROVIDER") or default).lower()
    return _PROVIDERS.get(name, EchoProvider)()


def alert_from_detection(machine_label: str, channel: str, is_forecast: bool = False,
                         language: str = "en") -> Alert:
    """Build an Alert from a detector result (the channel it flagged)."""
    if is_forecast:
        msg = "future_anomaly"
    else:
        msg = CHANNEL_TO_MESSAGE.get(channel, "vibration_anomaly")
    return Alert(machine=machine_label, message_id=msg, language=language)


def localize_alert(alert: Alert, provider: VoiceTranslationProvider = None,
                   out_dir: str = None) -> dict:
    """Full path: alert -> {text, audio_path, language, provider}. Never raises."""
    provider = provider or get_provider()
    text = provider.resolve_text(alert)
    out_dir = out_dir or str(Path(tempfile.gettempdir()) / "dhwani_audio")
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    safe = alert.machine.replace(" ", "_")
    out_path = str(Path(out_dir) / f"{safe}_{alert.message_id}_{alert.language}.wav")
    audio = provider.speak(text, alert.language, out_path)
    return {"text": text, "audio_path": audio, "language": alert.language,
            "language_name": LANGUAGES.get(alert.language, alert.language),
            "provider": provider.name, "machine": alert.machine,
            "message_id": alert.message_id}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _post_json(url: str, headers: dict, payload: dict, timeout: int) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))
def _sarvam_lang(code: str) -> str:
    """Map our short codes to Sarvam's *-IN style codes. Confirm exact codes at the
    Sarvam session; this is the commonly-documented pattern."""
    return {
        "hi": "hi-IN", "ta": "ta-IN", "te": "te-IN", "kn": "kn-IN",
        "mr": "mr-IN", "bn": "bn-IN", "gu": "gu-IN", "en": "en-IN",
    }.get(code, "en-IN")


def _write_placeholder_wav(path: str, seconds: float = 0.5, freq: float = 440.0,
                           rate: int = 16000) -> str:
    """Write a short sine tone as a stand-in 'spoken' clip so the audio path always
    yields a playable file, even with no TTS provider configured."""
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        n = int(rate * seconds)
        with wave.open(path, "w") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            for i in range(n):
                # gentle fade so it isn't a harsh beep
                env = min(1.0, i / (0.05 * rate), (n - i) / (0.05 * rate))
                val = int(0.25 * env * 32767 * math.sin(2 * math.pi * freq * i / rate))
                w.writeframes(struct.pack("<h", val))
        return path
    except Exception:
        return None


if __name__ == "__main__":
    # quick self-check across providers and languages
    print("Languages:", ", ".join(f"{k}={v}" for k, v in LANGUAGES.items()))
    print()
    for prov_name in ("echo", "sarvam"):
        prov = get_provider(prov_name)
        print(f"provider = {prov.name}")
        for lang in ("en", "ta", "hi", "kn"):
            a = alert_from_detection("Pump 1", "temp_c", language=lang)
            out = localize_alert(a, prov)
            print(f"  [{lang}] {out['text']}   (audio: {'ok' if out['audio_path'] else 'none'})")
        print()

