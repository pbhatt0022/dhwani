/* Shared voicebot + website-translation layer for both dashboard pages.
   Loaded after each page's inline script, so it can rely on #voicebtn, #langsel
   and the voice tile (#voice-tile / #voice-text / #voice-meta) existing.

   1. Google Translate website widget: translates the WHOLE page (tiles, timeline,
      buttons) into the language picked in #langsel. Loads from translate.google.com,
      so it needs internet; offline the page simply stays English while the alert
      phrase table keeps regional text working.
   2. Mic "Ask" button: hold a conversation with the hub. Records the question,
      sends it to /api/voicebot/ask (Sarvam speech-to-text when SARVAM_API_KEY is
      configured, browser speech recognition otherwise), and plays/speaks the
      answer that the hub built from live fleet state. */
(function(){
  "use strict";
  const B47 = {hi:"hi-IN", ta:"ta-IN", te:"te-IN", kn:"kn-IN",
               mr:"mr-IN", bn:"bn-IN", gu:"gu-IN", en:"en-IN"};
  const langsel = document.getElementById("langsel");
  const voicebtn = document.getElementById("voicebtn");
  if (!langsel || !voicebtn) return;

  let SARVAM_ON = false;
  fetch("/api/languages").then(r => r.json())
    .then(d => { SARVAM_ON = !!d.sarvam_configured; }).catch(() => {});

  /* ---------------- Google Translate website translation ---------------- */
  function initGoogleTranslate(){
    const host = document.createElement("div");
    host.id = "google_translate_element";
    host.style.display = "none";
    document.body.appendChild(host);
    const css = document.createElement("style");
    css.textContent =
      ".goog-te-banner-frame,#goog-gt-tt,.goog-te-balloon-frame{display:none!important}" +
      "body{top:0!important}" +
      ".goog-text-highlight{background:none!important;box-shadow:none!important}";
    document.head.appendChild(css);
    window.googleTranslateElementInit = function(){
      new google.translate.TranslateElement(
        {pageLanguage: "en", includedLanguages: Object.keys(B47).join(","),
         autoDisplay: false},
        "google_translate_element");
    };
    const s = document.createElement("script");
    s.src = "https://translate.google.com/translate_a/element.js?cb=googleTranslateElementInit";
    s.onerror = () => console.warn("[dhwani] Google Translate unavailable. Page stays English.");
    document.head.appendChild(s);
  }

  function setPageLanguage(code){
    if (code === "en"){
      // revert to the original page: clear the googtrans cookie and reload
      document.cookie = "googtrans=;path=/;expires=Thu, 01 Jan 1970 00:00:00 GMT";
      if (document.documentElement.className.includes("translated")) location.reload();
      return;
    }
    const combo = document.querySelector(".goog-te-combo");
    if (combo){
      combo.value = code;
      combo.dispatchEvent(new Event("change"));
    } else {
      // widget not ready/blocked: cookie + reload translates on load
      document.cookie = "googtrans=/en/" + code + ";path=/";
      location.reload();
    }
  }

  initGoogleTranslate();
  // runs alongside the page's own onchange (which sets the hub alert language)
  langsel.addEventListener("change", e => setPageLanguage(e.target.value));

  /* ---------------- mic ask button ---------------- */
  const micBtn = document.createElement("button");
  micBtn.id = "askbtn";
  micBtn.className = voicebtn.className.replace(/\bon\b/, "").trim();
  micBtn.title = "ask Dhwani about the fleet, for example: how is pump 3?";
  micBtn.dataset.icon = "mic";
  micBtn.textContent = "Ask Dhwani";
  voicebtn.parentNode.insertBefore(micBtn, voicebtn.nextSibling);

  function currentLang(){ return (window.VOICE && VOICE.lang) || langsel.value || "en"; }

  function sayLocal(text, lang){
    if (!text || !("speechSynthesis" in window)) return;
    const u = new SpeechSynthesisUtterance(text);
    u.lang = B47[lang] || "en-IN";
    speechSynthesis.cancel();
    speechSynthesis.speak(u);
  }

  function showQA(d){
    const tile = document.getElementById("voice-tile");
    if (tile){
      tile.style.display = "block";
      const t = document.getElementById("voice-text");
      t.textContent = d.answer || "";
      t.style.color = "";
      document.getElementById("voice-meta").textContent =
        `Ask: ${d.question} · ${(d.language_name || d.language || "").toUpperCase()} · ${d.provider}${d.brain ? " · " + d.brain : ""}`;
    }
    // sarvam returns real speech; the echo placeholder defers to browser TTS
    if (d.provider && d.provider !== "echo" && d.audio_url){
      try{ new Audio(d.audio_url).play().catch(() => sayLocal(d.answer, d.language)); }
      catch(e){ sayLocal(d.answer, d.language); }
    } else {
      sayLocal(d.answer, d.language);
    }
  }

  async function askWithText(text){
    const r = await fetch("/api/voicebot/ask", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({text, language: currentLang()}),
    });
    return r.json();
  }

  async function askWithAudio(blob){
    const r = await fetch("/api/voicebot/ask?language=" + encodeURIComponent(currentLang()),
      {method: "POST", headers: {"Content-Type": "audio/wav"}, body: blob});
    return r.json();
  }

  /* --- browser speech recognition (fallback when Sarvam STT isn't configured) --- */
  function browserSTT(lang){
    return new Promise((resolve, reject) => {
      const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SR) return reject(new Error("no speech recognition in this browser"));
      const rec = new SR();
      rec.lang = B47[lang] || "en-IN";
      rec.interimResults = false;
      let settled = false;
      rec.onresult = e => { settled = true; resolve(e.results[0][0].transcript); };
      rec.onerror = e => { if (!settled){ settled = true; reject(new Error(e.error)); } };
      rec.onend = () => { if (!settled){ settled = true; reject(new Error("no speech detected")); } };
      rec.start();
    });
  }

  /* --- WAV recorder for the Sarvam server path --- */
  const MIC = {active: false, stream: null, ctx: null, src: null, proc: null,
               chunks: [], rate: 44100, timer: null};

  async function micStart(){
    MIC.stream = await navigator.mediaDevices.getUserMedia({audio: true});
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
  const IDLE_LABEL = "Ask Dhwani";
  let busy = false;

  function fail(msg){
    micBtn.textContent = msg;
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
        await micStart();
        micBtn.textContent = "Listening: tap to stop";
        return;
      }
      // no Sarvam key: browser speech recognition end-to-end
      busy = true;
      micBtn.textContent = "Listening...";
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
      fail(err && err.message === "not-allowed" ? "mic blocked" : "couldn't hear you");
    }
  };
})();
