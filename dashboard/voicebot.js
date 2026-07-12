/* Shared voicebot + website-translation layer for both dashboard pages.
  Loaded after each page's inline script, so it can rely on #voicebtn, #langsel
  and an optional response surface (#qa-* preferred, falling back to #voice-*).

  1. Sarvam page translation: translates visible UI text when #langsel changes
    by calling the hub's /api/translate/batch endpoint.
   2. Mic "Ask" button: hold a conversation with the hub. Records the question,
      sends it to /api/voicebot/ask (Sarvam speech-to-text when SARVAM_API_KEY is
      configured, browser speech recognition otherwise), and plays/speaks the
      answer that the hub built from live fleet state. */
(function(){
  "use strict";
  const B47 = {
    as:"as-IN", bn:"bn-IN", brx:"brx-IN", doi:"doi-IN", gu:"gu-IN",
    hi:"hi-IN", kn:"kn-IN", ks:"ks-IN", kok:"kok-IN", mai:"mai-IN",
    ml:"ml-IN", mni:"mni-IN", mr:"mr-IN", ne:"ne-IN", or:"or-IN",
    pa:"pa-IN", sa:"sa-IN", sat:"sat-IN", sd:"sd-IN", ta:"ta-IN",
    te:"te-IN", ur:"ur-IN", en:"en-IN"
  };
  const langsel = document.getElementById("langsel");
  const voicebtn = document.getElementById("voicebtn");
  if (!langsel || !voicebtn) return;

  let SARVAM_ON = false;

  /* ---------------- Sarvam page translation ---------------- */
  const TRANS = {
    nodes: [],
    cache: {},
    initialized: false,
    seq: 0,
    applying: false,
    currentLanguage: "en",
    timer: null,
  };

  function isExcludedElement(el){
    const blockedIds = new Set(["askbtn", "voicebtn", "timeline", "feed", "alert-list", "qa-tile", "voice-tile"]);
    let cur = el;
    while (cur){
      if (cur.nodeType !== Node.ELEMENT_NODE){
        cur = cur.parentElement;
        continue;
      }
      if (cur.hasAttribute && cur.hasAttribute("data-no-translate")) return true;
      if (cur.id && blockedIds.has(cur.id)) return true;
      const tag = cur.tagName;
      if (tag === "BUTTON" || tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT" || tag === "OPTION") return true;
      cur = cur.parentElement;
    }
    return false;
  }

  function shouldTranslateText(text){
    if (!text) return false;
    const t = text.trim();
    if (!t || t.length > 220) return false;
    if (!/[A-Za-z]/.test(t)) return false;
    if (/^[0-9\s.,:%()\[\]{}+\-_/]+$/.test(t)) return false;
    return true;
  }

  function trackNode(node){
    if (!node || node.__dhwaniTracked) return;
    if (isExcludedElement(node.parentElement)) return;
    const text = node.nodeValue || "";
    if (!shouldTranslateText(text)) return;
    node.__dhwaniOriginal = text;
    node.__dhwaniTracked = true;
    TRANS.nodes.push(node);
  }

  function scanTranslatableNodes(root){
    if (!root) return;
    if (root.nodeType === Node.TEXT_NODE){
      trackNode(root);
      return;
    }
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode(node){
        const parent = node.parentElement;
        if (!parent) return NodeFilter.FILTER_REJECT;
        if (isExcludedElement(parent)) return NodeFilter.FILTER_REJECT;
        const tag = parent.tagName;
        if (tag === "SCRIPT" || tag === "STYLE" || tag === "NOSCRIPT" ||
            tag === "TEXTAREA" || tag === "INPUT" || tag === "OPTION"){
          return NodeFilter.FILTER_REJECT;
        }
        return shouldTranslateText(node.nodeValue || "")
          ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT;
      }
    });
    let n;
    while ((n = walker.nextNode())){
      trackNode(n);
    }
  }

  function scheduleRetranslate(){
    if (TRANS.currentLanguage === "en") return;
    clearTimeout(TRANS.timer);
    TRANS.timer = setTimeout(() => {
      translatePageWithSarvam(TRANS.currentLanguage).catch(() => {});
    }, 500);
  }

  function initTranslatableNodes(){
    if (TRANS.initialized) return;
    scanTranslatableNodes(document.body);
    const observer = new MutationObserver(mutations => {
      if (TRANS.applying) return;
      let changed = false;
      for (const mutation of mutations){
        if (mutation.type === "characterData"){
          const node = mutation.target;
          if (!node || !shouldTranslateText(node.nodeValue || "")) continue;
          if (isExcludedElement(node.parentElement)) continue;
          if (!node.__dhwaniTracked) trackNode(node);
          node.__dhwaniOriginal = node.nodeValue;
          changed = true;
          continue;
        }
        if (mutation.type === "childList"){
          mutation.addedNodes.forEach(node => scanTranslatableNodes(node));
          if (mutation.addedNodes.length) changed = true;
        }
      }
      if (changed) scheduleRetranslate();
    });
    observer.observe(document.body, {subtree: true, childList: true, characterData: true});
    TRANS.observer = observer;
    TRANS.initialized = true;
  }

  function restoreEnglish(){
    for (const n of TRANS.nodes){
      if (typeof n.__dhwaniOriginal === "string") n.nodeValue = n.__dhwaniOriginal;
    }
  }

  async function translatePageWithSarvam(code){
    initTranslatableNodes();
    TRANS.currentLanguage = code;
    scanTranslatableNodes(document.body);
    if (code === "en"){
      restoreEnglish();
      return;
    }
    const originals = [];
    for (const n of TRANS.nodes){
      const base = (typeof n.__dhwaniOriginal === "string" ? n.__dhwaniOriginal : n.nodeValue || "").trim();
      if (!shouldTranslateText(base)) continue;
      originals.push(base);
    }
    const uniq = Array.from(new Set(originals)).slice(0, 240);
    if (!uniq.length) return;

    const key = code + "::" + uniq.join("\n");
    let map = TRANS.cache[key];
    if (!map){
      const run = ++TRANS.seq;
      const r = await fetch("/api/translate/batch", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({language: code, texts: uniq}),
      });
      const j = await r.json();
      if (run !== TRANS.seq) return;
      if (!j.ok || !j.translations) return;
      map = j.translations;
      TRANS.cache[key] = map;
    }
    TRANS.applying = true;
    try{
      for (const n of TRANS.nodes){
        if (!n || !n.parentElement) continue;
        const base = (typeof n.__dhwaniOriginal === "string" ? n.__dhwaniOriginal : n.nodeValue || "").trim();
        if (!shouldTranslateText(base)) continue;
        n.nodeValue = map[base] || base;
      }
    } finally {
      TRANS.applying = false;
    }
  }

  window.__dhwaniTranslatePage = translatePageWithSarvam;

  // runs alongside the page's own onchange (which sets the hub alert language)
  langsel.addEventListener("change", e => {
    translatePageWithSarvam(e.target.value).catch(() => {});
  });

  fetch("/api/languages").then(r => r.json())
    .then(d => {
      SARVAM_ON = !!d.sarvam_configured;
      const initialLang = d.current || langsel.value || "en";
      translatePageWithSarvam(initialLang).catch(() => {});
    }).catch(() => {
      translatePageWithSarvam(langsel.value || "en").catch(() => {});
    });

  /* ---------------- mic ask button ---------------- */
  let micBtn = document.getElementById("askbtn");
  if (!micBtn){
    micBtn = document.createElement("button");
    micBtn.id = "askbtn";
    voicebtn.parentNode.insertBefore(micBtn, voicebtn.nextSibling);
  }
  micBtn.className = voicebtn.className.replace(/\bon\b/, "").trim();
  micBtn.title = "ask the voicebot about the fleet (e.g. 'how is pump 3?')";
  if (!micBtn.textContent.trim()) micBtn.textContent = "🎤 Ask";

  function currentLang(){ return (window.VOICE && VOICE.lang) || langsel.value || "en"; }

  function sayLocal(text, lang){
    if (!text || !("speechSynthesis" in window)) return;
    const u = new SpeechSynthesisUtterance(text);
    u.lang = B47[lang] || "en-IN";
    speechSynthesis.cancel();
    speechSynthesis.speak(u);
  }

  function getVoiceSurface(){
    const qaTile = document.getElementById("qa-tile");
    const qaText = document.getElementById("qa-text");
    const qaMeta = document.getElementById("qa-meta");
    if (qaTile && qaText && qaMeta) return {tile: qaTile, text: qaText, meta: qaMeta};
    const voiceTile = document.getElementById("voice-tile");
    const voiceText = document.getElementById("voice-text");
    const voiceMeta = document.getElementById("voice-meta");
    if (voiceTile && voiceText && voiceMeta) return {tile: voiceTile, text: voiceText, meta: voiceMeta};
    return null;
  }

  function showQA(d){
    const surface = getVoiceSurface();
    if (surface){
      surface.tile.style.display = "block";
      surface.text.textContent = d.answer || "";
      surface.text.style.color = "";
      surface.meta.textContent =
        `🎙 “${d.question}” · ${(d.language_name || d.language || "").toUpperCase()} · via ${d.provider}${d.brain ? " · " + d.brain : ""}`;
    }
    // Speak immediately in-browser so QA stays responsive even if remote TTS
    // is slow or blocked by autoplay policy.
    sayLocal(d.answer, d.language);
    if (d.audio_url && !d.fast_tts){
      try { new Audio(d.audio_url).play().catch(() => {}); }
      catch(e){}
    }
  }

  function showVoiceNotice(message, detail){
    const surface = getVoiceSurface();
    if (!surface) return;
    surface.tile.style.display = "block";
    surface.text.textContent = message || "";
    surface.text.style.color = "";
    surface.meta.textContent = detail || "VOICEBOT";
  }

  async function askWithText(text){
    const r = await fetch("/api/voicebot/ask?fast=1", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({text, language: currentLang()}),
    });
    return r.json();
  }

  async function askWithAudio(blob){
    const r = await fetch("/api/voicebot/ask?fast=1&language=" + encodeURIComponent(currentLang()),
      {method: "POST", headers: {"Content-Type": "audio/wav"}, body: blob});
    return r.json();
  }

  /* --- browser speech recognition (fallback when Sarvam STT isn't configured) --- */
  function browserSTT(lang){
    return new Promise((resolve, reject) => {
      const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SR) return reject(new Error("speech_recognition_unavailable"));
      const rec = new SR();
      rec.lang = B47[lang] || "en-IN";
      rec.interimResults = false;
      rec.continuous = false;
      let settled = false;
      const settle = (fn, value) => { if (settled) return; settled = true; fn(value); };
      rec.onresult = e => {
        const text = (e.results && e.results[0] && e.results[0][0] && e.results[0][0].transcript || "").trim();
        if (text) settle(resolve, text); else settle(reject, new Error("no speech detected"));
      };
      rec.onerror = e => {
        const error = (e && e.error) || "speech_error";
        const mapped = error === "not-allowed" || error === "service-not-allowed" || error === "audio-capture" ? "mic blocked" : error;
        settle(reject, new Error(mapped));
      };
      rec.onend = () => { if (!settled) settle(reject, new Error("no speech detected")); };
      try { rec.start(); } catch (err) {
        const raw = err && (err.name || err.message || "speech_error");
        const mapped = raw === "NotAllowedError" || raw === "Permission denied" || raw === "SecurityError" ? "mic blocked" : raw;
        settle(reject, new Error(mapped));
      }
    });
  }

  /* --- WAV recorder for the Sarvam server path --- */
  const MIC = {active: false, stream: null, ctx: null, src: null, proc: null,
               chunks: [], rate: 44100, timer: null};

  function normalizeVoiceError(err){
    if (!err) return "couldn't hear you";
    const raw = err && ((typeof err === "string") ? err : (err.message || err.name || ""));
    const text = String(raw || "").toLowerCase();
    if (!text) return "couldn't hear you";
    if (text.includes("notallowed") || text.includes("permission") || text.includes("denied") || text.includes("service-not-allowed") || text.includes("mic blocked")) return "mic blocked";
    if (text.includes("notfound") || text.includes("unavailable")) return "mic_unavailable";
    if (text.includes("speech_recognition_unavailable") || text.includes("speech_error") || text.includes("no speech detected")) return text;
    return text;
  }

  async function micStart(){
    try{
      MIC.stream = await navigator.mediaDevices.getUserMedia({audio: true});
    }catch(err){
      throw new Error((err && (err.name === "NotAllowedError" || err.name === "NotFoundError")) ? "mic blocked" : "mic_unavailable");
    }
    MIC.ctx = new (window.AudioContext || window.webkitAudioContext)();
    MIC.rate = MIC.ctx.sampleRate;
    MIC.src = MIC.ctx.createMediaStreamSource(MIC.stream);
    MIC.proc = MIC.ctx.createScriptProcessor(4096, 1, 1);
    MIC.chunks = [];
    MIC.proc.onaudioprocess = e => MIC.chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
    const mute = MIC.ctx.createGain();
    mute.gain.value = 0;
    MIC.src.connect(MIC.proc); MIC.proc.connect(mute); mute.connect(MIC.ctx.destination);
    MIC.active = true;
    MIC.timer = setTimeout(() => micBtn.click(), 15000);  // hard stop at 15 s
  }

  function micStop(){
    clearTimeout(MIC.timer);
    try{ MIC.proc.disconnect(); MIC.src.disconnect(); }catch(e){}
    try{ MIC.stream.getTracks().forEach(t => t.stop()); }catch(e){}
    try{ MIC.ctx.close(); }catch(e){}
    MIC.active = false;
    let n = 0;
    for (const c of MIC.chunks) n += c.length;
    const all = new Float32Array(n);
    let off = 0;
    for (const c of MIC.chunks){ all.set(c, off); off += c.length; }
    return encodeWav(downsample(all, MIC.rate, 16000), 16000);
  }

  function downsample(buf, srcRate, dstRate){
    if (dstRate >= srcRate) return buf;
    const ratio = srcRate / dstRate, n = Math.floor(buf.length / ratio);
    const out = new Float32Array(n);
    for (let i = 0; i < n; i++){
      const a = Math.floor(i * ratio), b = Math.min(Math.floor((i + 1) * ratio), buf.length);
      let s = 0;
      for (let j = a; j < b; j++) s += buf[j];
      out[i] = s / Math.max(1, b - a);
    }
    return out;
  }

  function encodeWav(samples, rate){
    const buf = new ArrayBuffer(44 + samples.length * 2);
    const v = new DataView(buf);
    const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
    str(0, "RIFF"); v.setUint32(4, 36 + samples.length * 2, true); str(8, "WAVE");
    str(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true);
    v.setUint16(22, 1, true); v.setUint32(24, rate, true);
    v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
    str(36, "data"); v.setUint32(40, samples.length * 2, true);
    for (let i = 0; i < samples.length; i++){
      const s = Math.max(-1, Math.min(1, samples[i]));
      v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7FFF, true);
    }
    return new Blob([buf], {type: "audio/wav"});
  }

  /* --- button state machine: idle -> listening -> thinking -> idle --- */
  const IDLE_LABEL = "🎤 Ask";
  let busy = false;

  function fail(msg){
    micBtn.textContent = "🎤 " + msg;
    setTimeout(() => { micBtn.textContent = IDLE_LABEL; }, 2500);
  }

  micBtn.onclick = async () => {
    if (busy && !MIC.active) return;
    try{
      if (MIC.active){                       // second tap: stop + send to Sarvam
        micBtn.textContent = "… thinking";
        busy = true;
        const d = await askWithAudio(micStop());
        if (d.ok) showQA(d);
        else if (d.error === "stt_unavailable"){
          const text = await browserSTT(currentLang());
          const d2 = await askWithText(text);
          if (d2.ok) showQA(d2); else fail("no answer");
        } else fail("no answer");
        micBtn.textContent = IDLE_LABEL;
        busy = false;
        return;
      }
      if (SARVAM_ON){                        // first tap: start recording
        busy = true;
        micBtn.textContent = "⏺ starting mic…";
        await micStart();
        busy = false;
        micBtn.textContent = "⏺ listening — tap to stop";
        return;
      }
      // no Sarvam key: browser speech recognition end-to-end
      busy = true;
      micBtn.textContent = "⏺ listening…";
      const text = await browserSTT(currentLang());
      micBtn.textContent = "… thinking";
      const d = await askWithText(text);
      if (d.ok) showQA(d); else fail("no answer");
      micBtn.textContent = IDLE_LABEL;
      busy = false;
    }catch(err){
      console.warn("[dhwani voicebot]", err);
      busy = false;
      if (MIC.active){ try{ micStop(); }catch(e){} }
      const msg = normalizeVoiceError(err);
      const permissionIssue = msg === "mic blocked" || msg === "mic_unavailable" || msg === "not-allowed" || msg === "service-not-allowed" || msg.includes("permission") || msg.includes("denied") || msg.includes("notallowed");
      if (permissionIssue){
        showVoiceNotice("Microphone access is blocked. Please allow mic access in the browser and tap Ask again.", "VOICEBOT · permission required");
      } else {
        showVoiceNotice("I couldn’t hear you clearly. Please try again.", "VOICEBOT · retry");
      }
      fail(permissionIssue ? "mic blocked" : "couldn't hear you");
    }
  };
})();
