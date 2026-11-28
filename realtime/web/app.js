// Jarvis sur la tablette : WebRTC direct vers OpenAI Realtime, outils exécutés par le Pi.
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const orb = $("#orb"), statusEl = $("#status"), logEl = $("#log"), banner = $("#banner"), audioEl = $("#remote");
  const IDLE_MS = 15000;      // silence avant retour en veille
  const MAX_MS = 300000;      // durée maximale d'une conversation
  const CONNECT_MS = 20000;   // connexion trop longue (compté une fois le micro autorisé)
  const SPEAK_HOLD_MS = 700;  // Jarvis « parle » encore pendant ce délai après le dernier son
  const BUFFER_HOLD_MS = 5000; // idem tant qu'OpenAI annonce de l'audio en cours (pauses dans une phrase)
  const TAP_MS = 600;         // deux appuis plus rapprochés = un seul (double appui involontaire)
  const LABELS = {
    idle: "Appuyez pour parler", connecting: "Connexion…", listening: "Je vous écoute",
    thinking: "Un instant…", speaking: "Jarvis parle",
  };

  let S = null;               // conversation en cours
  let idleTimer = 0;
  let lastTap = -1e9;

  const now = () => performance.now();

  function setState(state, label) {
    document.body.dataset.state = state;
    statusEl.textContent = label || LABELS[state];
  }

  function addLine(kind, text) {
    if (!text || !text.trim()) return;
    const d = document.createElement("div");
    d.className = "msg " + kind;
    d.textContent = text.trim();
    logEl.appendChild(d);
    while (logEl.children.length > 8) logEl.firstChild.remove();
    logEl.scrollTop = logEl.scrollHeight;
  }

  function showError(msg) {
    banner.textContent = msg;
    banner.hidden = false;
    clearTimeout(showError.t);
    showError.t = setTimeout(() => { banner.hidden = true; }, 20000);
  }

  const isAbort = (e) => !!e && e.name === "AbortError";

  async function api(path, body, signal) {
    let r;
    try {
      r = await fetch(path, {
        method: "POST",
        headers: { "content-type": "application/json", "x-jarvis": "1" },
        body: JSON.stringify(body || {}),
        signal,
      });
    } catch (e) {
      if (isAbort(e)) throw e;
      console.error("Pi injoignable", e);
      throw new Error("Impossible de joindre le Raspberry Pi. Vérifiez que Tailscale est connecté sur cet appareil et que le Pi est allumé.");
    }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || "Le service Jarvis du Pi ne répond pas (erreur " + r.status + ").");
    return data;
  }

  function toolLabel(name, args) {
    const ent = [].concat(args.entity_id || []).map((e) => String(e).split(".").pop()).join(", ");
    switch (name) {
      case "commander": return "Commande : " + (args.service || "") + " " + ent;
      case "lister_appareils": return "Recherche d'appareils";
      case "etat": return "Lecture : " + String(args.entity_id || "").split(".").pop();
      case "meteo": return "Météo";
      case "agenda": return "Agenda";
      case "ajouter_evenement": return "Ajout à l'agenda : " + (args.titre || "");
      case "dernier_mail": return "Dernier e-mail";
      case "annoncer": return "Annonce";
      case "minuteur": return "Minuteur";
      case "annuler_minuteur": return "Minuteur annulé";
      case "demander_a_claude": return "Question à Claude";
      default: return name;
    }
  }

  function makeMeter(ctx, stream) {
    const src = ctx.createMediaStreamSource(stream);
    const an = ctx.createAnalyser();
    an.fftSize = 512;
    src.connect(an);
    const buf = new Uint8Array(an.fftSize);
    return () => {
      an.getByteTimeDomainData(buf);
      let sum = 0;
      for (const v of buf) { const d = (v - 128) / 128; sum += d * d; }
      return Math.sqrt(sum / buf.length);
    };
  }

  function beep(ctx) {
    try {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = 880;
      g.gain.setValueAtTime(0.0001, ctx.currentTime);
      g.gain.exponentialRampToValueAtTime(0.12, ctx.currentTime + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.18);
      o.connect(g).connect(ctx.destination);
      o.start();
      o.stop(ctx.currentTime + 0.2);
    } catch (_) { /* pas de bip, pas grave */ }
  }

  function send(s, obj) {
    if (s.dc && s.dc.readyState === "open") s.dc.send(JSON.stringify(obj));
  }

  function markReady(s) {
    if (s.ready || s.closed) return;
    s.ready = true;
    clearTimeout(s.readyTimer);
    clearTimeout(s.connTimer);
    s.stream.getAudioTracks().forEach((t) => { t.enabled = true; });
    s.last = now();
    beep(s.ctx);
  }

  // Demande à Jarvis de reprendre la parole après un outil, jamais pendant qu'une réponse est déjà en cours
  function followup(s) {
    if (s.closed || s.endRequested) return;
    if (s.responding) { s.pending = true; return; }   // on attendra le response.done de la réponse en cours
    s.pending = false;
    send(s, { type: "response.create" });
  }

  function failureMessage(resp) {
    const err = (resp.status_details && resp.status_details.error) || {};
    const code = String(err.code || "") + " " + String(err.type || "");
    if (/insufficient_quota|billing/.test(code)) return "Crédit OpenAI épuisé : rechargez le compte OpenAI (Billing).";
    if (/rate_limit/.test(code)) return "OpenAI est momentanément saturé. Réessayez dans une minute.";
    return "OpenAI n'a pas pu répondre : " + (err.message || code.trim() || "erreur inconnue");
  }

  async function handleResponse(s, resp) {
    if (resp.status === "failed") {
      console.error("Réponse OpenAI en échec", resp.status_details);
      showError(failureMessage(resp));
    }
    // Un appel d'outil coupé en cours de route (interruption) n'est jamais exécuté
    const calls = (resp.output || []).filter((o) => o.type === "function_call" && o.status !== "incomplete");
    if (!calls.length) { if (s.pending) followup(s); return; }
    let need = false;
    for (const c of calls) {
      if (s.userStop) break;   // l'utilisateur a appuyé pour arrêter : on ne lance pas les commandes suivantes
      let args = null;
      try { args = JSON.parse(c.arguments || "{}"); } catch (_) { /* arguments illisibles */ }
      const valid = args !== null && typeof args === "object" && !Array.isArray(args);
      let result;
      if (c.name === "fin_conversation") {
        s.endRequested = true;
        s.endAt = now();
        result = { ok: true };
      } else if (!valid) {
        result = { erreur: "arguments illisibles, recommence l'appel" };
        need = true;
      } else {
        s.busy++;
        addLine("tool", toolLabel(c.name, args));
        try { result = await api("/api/tool", { name: c.name, args }); }
        catch (e) { result = { erreur: String(e.message || e) }; }
        s.busy--;
        s.last = now();   // le délai de silence repart quand l'outil a répondu (outil long : question à Claude)
        need = true;
      }
      send(s, { type: "conversation.item.create", item: {
        type: "function_call_output", call_id: c.call_id, output: JSON.stringify(result) } });
    }
    if (need || s.pending) followup(s);
  }

  function onEvent(s, ev) {
    if (s.closed) return;
    switch (ev.type) {
      case "session.updated": markReady(s); break;
      case "input_audio_buffer.speech_started":
      case "input_audio_buffer.speech_stopped": s.last = now(); break;
      case "conversation.item.input_audio_transcription.completed": addLine("user", ev.transcript); break;
      case "response.output_audio_transcript.done":
      case "response.audio_transcript.done": addLine("bot", ev.transcript); break;
      case "response.created": s.responding = true; s.last = now(); break;
      case "response.done":
        s.responding = false;
        s.last = now();
        handleResponse(s, ev.response || {}).catch((e) => console.error(e));
        break;
      // Propres au WebRTC : OpenAI indique quand il envoie du son et quand tout a été joué
      case "output_audio_buffer.started": s.outBuf = true; s.lastOut = s.last = now(); break;
      case "output_audio_buffer.stopped":
      case "output_audio_buffer.cleared": s.outBuf = false; s.last = now(); break;
      case "error": {
        console.error("Erreur OpenAI", ev);
        const msg = (ev.error && ev.error.message) || "erreur inconnue";
        if (!s.ready) {
          // Configuration refusée : on n'ouvre surtout pas le micro sur une session sans consignes ni outils
          showError("OpenAI a refusé la configuration de Jarvis : " + msg);
          stop(s, "");
        } else if (ev.error && ev.error.code === "conversation_already_has_active_response") {
          // Notre response.create a croisé une réponse qu'OpenAI venait de lancer (l'utilisateur a reparlé) :
          // pas de message, on redemandera la suite à la fin de cette réponse
          if (s.responding) s.pending = true;
        } else {
          showError("OpenAI : " + msg);
        }
        break;
      }
      default: break;
    }
  }

  async function exchangeSdp(cfg, sdp, signal) {
    const base = "https://api.openai.com/v1/realtime/calls";
    let last = "";
    for (const url of [base, base + "?model=" + encodeURIComponent(cfg.model)]) {
      let r;
      try {
        r = await fetch(url, {
          method: "POST", body: sdp, signal,
          headers: { Authorization: "Bearer " + cfg.key, "Content-Type": "application/sdp" },
        });
      } catch (e) {
        if (isAbort(e)) throw e;
        console.error("OpenAI injoignable", e);
        throw new Error("Impossible de joindre OpenAI. Vérifiez la connexion Internet de cet appareil.");
      }
      if (r.ok) return r.text();
      last = "OpenAI " + r.status + " : " + (await r.text()).slice(0, 200);
    }
    throw new Error(last);
  }

  async function start() {
    if (S) return;
    if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showError("Le micro n'est autorisé que sur une adresse HTTPS (https://…ts.net). Ouvrez la page avec l'adresse sécurisée Tailscale.");
      return;
    }
    banner.hidden = true;
    setState("connecting");

    const s = S = {
      pc: null, dc: null, stream: null, ctx: null, ready: false, closed: false,
      endRequested: false, endAt: 0, responding: false, pending: false, busy: 0,
      begin: now(), last: now(), lastOut: -1e9, outBuf: false, outMeter: null, micMeter: null, lvl: 0, raf: 0, iv: 0,
      readyTimer: 0, connTimer: 0, wake: null,
      abort: typeof AbortController === "function" ? new AbortController() : null,
    };
    const signal = s.abort ? s.abort.signal : undefined;
    // Après chaque attente : si la conversation a été annulée entre-temps (nouvel appui), on libère tout et on s'arrête là
    try {
      s.ctx = new (window.AudioContext || window.webkitAudioContext)();
      s.ctx.resume();
      const sessionReq = api("/api/session", {}, signal);
      sessionReq.catch(() => {});
      try {
        s.stream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
      } catch (e) {
        throw new Error("Micro refusé : autorisez le micro pour ce site (cadenas dans la barre d'adresse).");
      }
      if (s.closed) return release(s);
      s.stream.getAudioTracks().forEach((t) => { t.enabled = false; });   // muet jusqu'à la configuration
      s.begin = s.last = now();   // le temps passé sur la demande d'autorisation du micro ne compte pas
      s.connTimer = setTimeout(() => {
        if (!s.ready && !s.closed) { showError("Connexion trop longue, réessayez."); stop(s, ""); }
      }, CONNECT_MS);
      s.micMeter = makeMeter(s.ctx, s.stream);
      const cfg = await sessionReq;
      if (s.closed) return release(s);

      const pc = s.pc = new RTCPeerConnection();
      pc.ontrack = (e) => {
        if (s.closed) return;
        audioEl.srcObject = e.streams[0];
        s.outMeter = makeMeter(s.ctx, e.streams[0]);
      };
      s.stream.getTracks().forEach((t) => pc.addTrack(t, s.stream));
      const dc = s.dc = pc.createDataChannel("oai-events");
      dc.onopen = () => {
        if (s.closed) return;
        dc.send(JSON.stringify(cfg.update));
        s.readyTimer = setTimeout(() => markReady(s), 4000);
      };
      dc.onmessage = (e) => { try { onEvent(s, JSON.parse(e.data)); } catch (err) { console.error(err); } };
      dc.onclose = () => stop(s, "Connexion perdue");
      pc.onconnectionstatechange = () => {
        if (pc.connectionState === "failed" || pc.connectionState === "closed") stop(s, "Connexion perdue");
      };

      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      if (s.closed) return release(s);
      const answer = await exchangeSdp(cfg, offer.sdp, signal);
      if (s.closed) return release(s);
      await pc.setRemoteDescription({ type: "answer", sdp: answer });
      if (s.closed) return release(s);

      if (navigator.wakeLock) {
        navigator.wakeLock.request("screen")
          .then((w) => { if (s.closed) w.release(); else s.wake = w; }).catch(() => {});
      }
      s.iv = setInterval(() => watch(s), 250);
      const paint = () => {
        if (s.closed) return;
        const out = s.outMeter ? s.outMeter() : 0;
        if (out > 0.02) s.lastOut = s.last = now();   // mesuré à chaque image : pas de « trou » au milieu d'une phrase
        const level = Math.max(s.micMeter ? s.micMeter() : 0, out);
        s.lvl += (Math.min(level * 3, 1) - s.lvl) * 0.35;
        document.documentElement.style.setProperty("--lvl", s.lvl.toFixed(3));
        s.raf = requestAnimationFrame(paint);
      };
      paint();
    } catch (e) {
      if (s.closed) return release(s);   // annulée par l'utilisateur : pas de message d'erreur
      console.error(e);
      showError(String(e.message || e));
      stop(s, "");
    }
  }

  function watch(s) {
    if (s.closed) return;
    const t = now();
    const out = s.outMeter ? s.outMeter() : 0;
    const mic = s.micMeter && s.ready ? s.micMeter() : 0;
    if (out > 0.02) { s.lastOut = t; s.last = t; }
    if (mic > 0.06) s.last = t;
    const quiet = t - s.lastOut;
    const speaking = quiet < SPEAK_HOLD_MS || (s.outBuf && quiet < BUFFER_HOLD_MS);
    if (speaking) s.last = t;

    if (!s.ready) { setState("connecting"); return; }
    setState(speaking ? "speaking" : (s.responding || s.busy > 0) ? "thinking" : "listening");

    if (s.endRequested && !speaking && t - s.endAt > 800 && quiet > 1200) return stop(s, "À bientôt");
    if (!speaking && !s.responding && s.busy === 0 && t - s.last > IDLE_MS) return stop(s, "Retour en veille");
    if (t - s.begin > MAX_MS) return stop(s, "Durée maximale atteinte");
  }

  // Libère ce que possède CETTE conversation (micro, connexion, minuteries). Peut être appelé plusieurs fois.
  function release(s) {
    clearInterval(s.iv);
    cancelAnimationFrame(s.raf);
    clearTimeout(s.readyTimer);
    clearTimeout(s.connTimer);
    try { if (s.abort) s.abort.abort(); } catch (_) { /* rien à annuler */ }
    try { if (s.dc) s.dc.close(); } catch (_) { /* déjà fermé */ }
    try { if (s.pc) s.pc.close(); } catch (_) { /* déjà fermé */ }
    if (s.stream) s.stream.getTracks().forEach((t) => t.stop());
    try {
      if (s.ctx && s.ctx.state !== "closed") { const p = s.ctx.close(); if (p && p.catch) p.catch(() => {}); }
    } catch (_) { /* déjà fermé */ }
    try { if (s.wake) { s.wake.release(); s.wake = null; } } catch (_) { /* déjà relâché */ }
  }

  function stop(s, msg) {
    if (!s || s.closed) return;
    s.closed = true;
    release(s);
    if (S !== s) return;   // une ancienne tentative ne touche jamais à la conversation en cours
    S = null;
    audioEl.srcObject = null;
    document.documentElement.style.setProperty("--lvl", "0");
    setState("idle", msg || LABELS.idle);
    clearTimeout(idleTimer);
    if (msg) idleTimer = setTimeout(() => { if (!S) setState("idle"); }, 3500);
  }

  orb.addEventListener("click", () => {
    const t = now();
    if (t - lastTap < TAP_MS) return;
    lastTap = t;
    if (S) { S.userStop = true; stop(S, ""); } else start();
  });
  document.addEventListener("visibilitychange", () => { if (document.hidden && S) stop(S, "En pause"); });

  // Pour les tests automatiques
  window.__jarvis = { get state() { return document.body.dataset.state; } };
})();
