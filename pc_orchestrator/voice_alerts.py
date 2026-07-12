"""Regional-language voice + translation for Dhwani alerts — provider-agnostic.

The floor supervisor who needs to hear "Pump 1 is overheating" may not read English.
This module turns the alert text Dhwani already generates into a translated string
AND a spoken audio clip, in an Indian language, through a swappable provider.

WHY THIS SHAPE. At build time we don't yet know Sarvam's exact API surface (their
edge-vs-hosted story is covered in the Sarvam session). So the code is written to a
small interface — Translator.translate() and TTS.speak() — with three backends:

  - SarvamProvider    : the intended production path (Indian-language TTS + translate).
                        Endpoint/keys are read from env; fill in once confirmed.
  - LocalSLMProvider  : on-device fallback via an Ollama/LM-Studio SLM (Phi-class).
                        Runs fully on the edge — zero cloud, which is also a Top-prize
                        optimisation talking point — but weaker on low-resource langs.
  - EchoProvider      : no network, no model. Returns the text unchanged and writes a
                        silent/placeholder clip. Guarantees the pipeline and the demo
                        run even with no provider configured. Default.

Swapping providers is one line (get_provider("sarvam"|"local_slm"|"echo")), so the
rest of the system — and the demo — never blocks on the Sarvam integration landing.

Alerts are a small, fixed set of strings, so we also keep a hand-checked phrase table
for the most common alerts per language. When present it's used verbatim (fast, and
correct for the demo); otherwise we fall back to the configured translator. This means
even the EchoProvider can show real regional text for the canonical fault messages.
"""
from __future__ import annotations

import os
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
    "as": "Assamese",
    "bn": "Bengali",
    "brx": "Bodo",
    "doi": "Dogri",
    "gu": "Gujarati",
    "hi": "Hindi",
    "kn": "Kannada",
    "ks": "Kashmiri",
    "kok": "Konkani",
    "mai": "Maithili",
    "ml": "Malayalam",
    "mni": "Manipuri",
    "mr": "Marathi",
    "ne": "Nepali",
    "or": "Odia",
    "pa": "Punjabi",
    "sa": "Sanskrit",
    "sat": "Santali",
    "sd": "Sindhi",
    "ta": "Tamil",
    "te": "Telugu",
    "ur": "Urdu",
    "en": "English",
}

TTS_LANGUAGES = {"en", "hi", "ta", "te", "kn", "mr", "bn", "gu"}

# Hand-checked translations for the canonical alert phrases Dhwani emits. Keyed by a
# stable message id, then language. These are the exact strings a supervisor hears in
# the demo, so they're verified rather than machine-translated on the fly. Machine
# translation (Sarvam / local SLM) handles anything not in this table.
PHRASE_TABLE = {
    "overheat": {
        "en": "Warning: {machine} is overheating.",
        "hi": "चेतावनी: {machine} अधिक गरम हो रही है।",
        "ta": "எச்சரிக்கை: {machine} அதிக வெப்பமடைகிறது.",
        "te": "హెచ్చరిక: {machine} వేడెక్కుతోంది.",
        "kn": "ಎಚ್ಚರಿಕೆ: {machine} ಅಧಿಕ ಬಿಸಿಯಾಗುತ್ತಿದೆ.",
        "mr": "इशारा: {machine} जास्त गरम होत आहे.",
        "bn": "সতর্কতা: {machine} অতিরিক্ত গরম হচ্ছে।",
        "gu": "ચેતવણી: {machine} વધુ ગરમ થઈ રહી છે.",
    },
    "abnormal_sound": {
        "en": "Warning: {machine} has an abnormal sound.",
        "hi": "चेतावनी: {machine} से असामान्य आवाज़ आ रही है।",
        "ta": "எச்சரிக்கை: {machine} இல் இயல்பற்ற ஒலி உள்ளது.",
        "te": "హెచ్చరిక: {machine} నుండి అసాధారణ శబ్దం వస్తోంది.",
        "kn": "ಎಚ್ಚರಿಕೆ: {machine} ನಿಂದ ಅಸಾಮಾನ್ಯ ಶಬ್ದ ಬರುತ್ತಿದೆ.",
        "mr": "इशारा: {machine} मधून असामान्य आवाज येत आहे.",
        "bn": "সতর্কতা: {machine} থেকে অস্বাভাবিক শব্দ হচ্ছে।",
        "gu": "ચેતવણી: {machine} માંથી અસામાન્ય અવાજ આવે છે.",
    },
    "power_anomaly": {
        "en": "Warning: {machine} is drawing abnormal power.",
        "hi": "चेतावनी: {machine} असामान्य बिजली खपत कर रही है।",
        "ta": "எச்சரிக்கை: {machine} அசாதாரண மின்சாரத்தை எடுக்கிறது.",
        "te": "హెచ్చరిక: {machine} అసాధారణ విద్యుత్‌ను వినియోగిస్తోంది.",
        "kn": "ಎಚ್ಚರಿಕೆ: {machine} ಅಸಾಮಾನ್ಯ ವಿದ್ಯುತ್ ಬಳಸುತ್ತಿದೆ.",
        "mr": "इशारा: {machine} असामान्य वीज वापरत आहे.",
        "bn": "সতর্কতা: {machine} অস্বাভাবিক বিদ্যুৎ টানছে।",
        "gu": "ચેતવણી: {machine} અસામાન્ય વીજળી વાપરે છે.",
    },
    "vibration_anomaly": {
        "en": "Warning: {machine} has abnormal vibration.",
        "hi": "चेतावनी: {machine} में असामान्य कंपन है।",
        "ta": "எச்சரிக்கை: {machine} இல் இயல்பற்ற அதிர்வு உள்ளது.",
        "te": "హెచ్చరిక: {machine} లో అసాధారణ కంపనం ఉంది.",
        "kn": "ಎಚ್ಚರಿಕೆ: {machine} ನಲ್ಲಿ ಅಸಾಮಾನ್ಯ ಕಂಪನವಿದೆ.",
        "mr": "इशारा: {machine} मध्ये असामान्य कंपन आहे.",
        "bn": "সতর্কতা: {machine} এ অস্বাভাবিক কম্পন রয়েছে।",
        "gu": "ચેતવણી: {machine} માં અસામાન્ય કંપન છે.",
    },
    "future_anomaly": {
        "en": "Heads up: {machine} may fail soon. Inspection recommended.",
        "hi": "ध्यान दें: {machine} जल्द ख़राब हो सकती है। जाँच की सलाह है।",
        "ta": "கவனிக்கவும்: {machine} விரைவில் பழுதடையலாம். பரிசோதனை பரிந்துரைக்கப்படுகிறது.",
        "te": "గమనిక: {machine} త్వరలో విఫలం కావచ్చు. తనిఖీ సిఫార్సు చేయబడింది.",
        "kn": "ಗಮನಿಸಿ: {machine} ಶೀಘ್ರದಲ್ಲೇ ವಿಫಲವಾಗಬಹುದು. ಪರಿಶೀಲನೆ ಶಿಫಾರಸು ಮಾಡಲಾಗಿದೆ.",
        "mr": "लक्ष द्या: {machine} लवकरच बिघडू शकते. तपासणीची शिफारस.",
        "bn": "সতর্ক থাকুন: {machine} শীঘ্রই বিকল হতে পারে। পরিদর্শনের সুপারিশ।",
        "gu": "ધ્યાન આપો: {machine} ટૂંક સમયમાં નિષ્ફળ થઈ શકે. તપાસની ભલામણ.",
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
            tmpl = table.get(alert.language)
            if tmpl:
                return tmpl.format(machine=alert.machine)
            # For languages not hand-coded in the phrase table, translate the
            # English canonical phrase through the active provider.
            base = (table.get("en") or "Alert on {machine}.").format(
                machine=alert.machine)
            if alert.language == "en":
                return base
            return self.translate(Alert(machine=alert.machine, message_id="",
                                        language=alert.language,
                                        raw_english=base))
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
    (api.sarvam.ai — translate=mayura, TTS=bulbul, STT=saaras). Reads config from
    env so no secrets live in code:
        SARVAM_API_KEY        subscription key (required to activate)
        SARVAM_BASE_URL       default https://api.sarvam.ai
        SARVAM_TTS_MODEL      default bulbul:v2   SARVAM_TTS_SPEAKER  default anushka
        SARVAM_STT_MODEL      default saaras:v3
        SARVAM_TRANSLATE_MODEL default mayura:v1
    If unset or a call fails, we fall back to the phrase table / placeholder so
    nothing breaks. Kept import-light (requests only imported when calling out)."""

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
            return text  # not configured yet -> passthrough
        try:
            import requests  # local import; only when we actually call out
            r = requests.post(
                self.base + self.tr_path,
                headers={"api-subscription-key": self.api_key},
                json={"input": text, "source_language_code": "en-IN",
                      "target_language_code": _sarvam_lang(alert.language),
                      "model": self.tr_model},
                timeout=8,
            )
            r.raise_for_status()
            return r.json().get("translated_text") or text
        except Exception as exc:  # graceful: never break the alert path
            print(f"[sarvam.translate] falling back ({exc})")
            return text

    def speak(self, text: str, language: str, out_path: str) -> Optional[str]:
        if not self.api_key:
            return None
        if language not in TTS_LANGUAGES:
            return None
        try:
            import base64
            import requests
            r = requests.post(
                self.base + self.tts_path,
                headers={"api-subscription-key": self.api_key},
                json={"text": text, "target_language_code": _sarvam_lang(language),
                      "speaker": self.tts_speaker, "model": self.tts_model,
                      "speech_sample_rate": 22050},
                timeout=12,
            )
            r.raise_for_status()
            audios = r.json().get("audios") or []
            if audios:
                Path(out_path).parent.mkdir(parents=True, exist_ok=True)
                Path(out_path).write_bytes(base64.b64decode(audios[0]))
                return out_path
            return None
        except Exception as exc:
            print(f"[sarvam.speak] falling back ({exc})")
            return None

    def transcribe(self, audio_bytes: bytes, mime: str = "audio/wav",
                   language_code: str = "unknown") -> Optional[dict]:
        """Sarvam speech-to-text (saaras auto-detects the spoken language).
        Returns {'transcript', 'language_code'} or None if unconfigured/failed."""
        if not self.api_key:
            return None
        try:
            import requests
            r = requests.post(
                self.base + self.stt_path,
                headers={"api-subscription-key": self.api_key},
                files={"file": ("audio.wav", audio_bytes, mime)},
                data={"model": self.stt_model, "language_code": language_code},
                timeout=20,
            )
            r.raise_for_status()
            j = r.json()
            return {"transcript": j.get("transcript", ""),
                    "language_code": j.get("language_code")}
        except Exception as exc:
            print(f"[sarvam.transcribe] failed ({exc})")
            return None


class LocalSLMProvider(VoiceTranslationProvider):
    """On-device fallback: translate short alert strings with a local Phi-class SLM
    via Ollama (http://localhost:11434). Fully on the edge — zero cloud — which is
    also a Top-prize optimisation point. TTS isn't the SLM's job, so speak() writes
    a placeholder (pair this with an on-device TTS engine if one is available).

    Weaker than Sarvam on low-resource Indian languages, so this is a fallback, not
    the preferred path for languages Sarvam covers well."""

    name = "local_slm"

    def __init__(self, model: str = None):
        self.model = model or os.environ.get("OLLAMA_MODEL", "phi4-mini")
        self.base = os.environ.get("OLLAMA_URL", "http://localhost:11434")

    def translate(self, alert: Alert) -> str:
        text = alert.raw_english or f"Alert on {alert.machine}."
        lang = LANGUAGES.get(alert.language, "the target language")
        try:
            import requests
            prompt = (f"Translate this short factory maintenance alert into {lang}. "
                      f"Reply with ONLY the translation, no explanation:\n{text}")
            r = requests.post(f"{self.base}/api/generate",
                              json={"model": self.model, "prompt": prompt, "stream": False},
                              timeout=20)
            r.raise_for_status()
            return (r.json().get("response") or text).strip()
        except Exception as exc:
            print(f"[local_slm.translate] falling back ({exc})")
            return text

    def speak(self, text: str, language: str, out_path: str) -> Optional[str]:
        return _write_placeholder_wav(out_path)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
_PROVIDERS = {
    "echo": EchoProvider,
    "sarvam": SarvamProvider,
    "local_slm": LocalSLMProvider,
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
                   out_dir: str = "/tmp/dhwani_audio") -> dict:
    """Full path: alert -> {text, audio_path, language, provider}. Never raises."""
    provider = provider or get_provider()
    text = provider.resolve_text(alert)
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
def _sarvam_lang(code: str) -> str:
    """Map our short codes to Sarvam's *-IN style codes. Confirm exact codes at the
    Sarvam session; this is the commonly-documented pattern."""
    return {
        "as": "as-IN", "bn": "bn-IN", "brx": "brx-IN", "doi": "doi-IN",
        "gu": "gu-IN", "hi": "hi-IN", "kn": "kn-IN", "ks": "ks-IN",
        "kok": "kok-IN", "mai": "mai-IN", "ml": "ml-IN", "mni": "mni-IN",
        "mr": "mr-IN", "ne": "ne-IN", "or": "or-IN", "pa": "pa-IN",
        "sa": "sa-IN", "sat": "sat-IN", "sd": "sd-IN", "ta": "ta-IN",
        "te": "te-IN", "ur": "ur-IN", "en": "en-IN",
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
    for prov_name in ("echo", "sarvam", "local_slm"):
        prov = get_provider(prov_name)
        print(f"provider = {prov.name}")
        for lang in ("en", "ta", "hi", "kn"):
            a = alert_from_detection("Pump 1", "temp_c", language=lang)
            out = localize_alert(a, prov)
            print(f"  [{lang}] {out['text']}   (audio: {'ok' if out['audio_path'] else 'none'})")
        print()
