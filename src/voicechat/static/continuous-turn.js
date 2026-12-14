"use strict";

window.mountContinuousTurn = function (options) {
  const {root, onTurn, onInterrupt, onStop, onState, getConstraints, getEndSilenceMs} = options;
  if (!root || typeof onTurn !== "function") throw new TypeError("Continuous Turn needs root and onTurn");
  const node = (tag, text = "") => { const el = document.createElement(tag); el.textContent = text; return el; };
  const disclosure = node("p", "Continuous microphone capture stays on during replies. Use headphones or enable echo control to prevent speaker audio from being sent as a turn.");
  const consent = node("input"); consent.type = "checkbox";
  const consentLabel = node("label", " I understand the headphone/echo-control requirement and consent to continuous microphone capture."); consentLabel.prepend(consent);
  const start = node("button", "Start hands-free"); start.type = "button";
  start.disabled = true;
  const stopButton = node("button", "Stop listening"); stopButton.type = "button"; stopButton.disabled = true;
  const status = node("p", "Off"); status.setAttribute("role", "status");
  root.replaceChildren(disclosure, consentLabel, start, stopButton, status);

  const threshold = 0.018, speechMs = 240, preRollMs = 450;
  const silenceLimit = () => typeof getEndSilenceMs === "function" ? getEndSilenceMs() : 650;
  const maxTurnBytes = 2 * 1024 * 1024, idleMs = 10 * 60 * 1000;
  let state = "off", stream = null, context = null, source = null, processor = null, mute = null;
  let ring = null, ringWrite = 0, segment = null, candidateMs = 0, silenceMs = 0, active = null, idleTimer = 0, closed = false, run = 0;

  function setState(next, detail) {
    state = next; status.textContent = next;
    onState?.(next, detail);
  }
  function stopResources(reason, notify = true, rearm = false) {
    if (closed) return;
    closed = true; run++;
    clearTimeout(idleTimer); idleTimer = 0;
    if (active && !active.controller.signal.aborted) active.controller.abort(reason);
    active = null; segment = null;
    if (processor) { processor.onaudioprocess = null; try { processor.disconnect(); } catch {} }
    for (const node of [source, mute]) if (node) { try { node.disconnect(); } catch {} }
    processor = source = mute = null;
    if (stream) for (const track of stream.getTracks()) { track.removeEventListener("ended", trackEnded); track.stop(); }
    stream = null;
    if (context) { const old = context; context = null; old.close().catch(() => {}); }
    start.disabled = true; stopButton.disabled = true;
    consent.checked = false; consent.disabled = !rearm;
    closed = !rearm;
    setState("stopped", reason);
    if (notify) onStop?.(reason);
  }
  function trackEnded() { stopResources("microphone-ended", true, true); }
  function resetIdle() {
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => stopResources("idle-timeout", true, true), idleMs);
  }
  function abortActive(reason) {
    const old = active;
    if (!old) return;
    active = null;
    if (!old.controller.signal.aborted) old.controller.abort(reason);
    onInterrupt?.(reason, old.controller.signal);
  }
  function encodeWav(samples) {
    const buffer = new ArrayBuffer(44 + samples.length * 2), view = new DataView(buffer);
    const text = (offset, value) => { for (let i = 0; i < value.length; i++) view.setUint8(offset + i, value.charCodeAt(i)); };
    text(0, "RIFF"); view.setUint32(4, buffer.byteLength - 8, true); text(8, "WAVE"); text(12, "fmt ");
    view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, context.sampleRate, true); view.setUint32(28, context.sampleRate * 2, true);
    view.setUint16(32, 2, true); view.setUint16(34, 16, true); text(36, "data"); view.setUint32(40, samples.length * 2, true);
    for (let i = 0; i < samples.length; i++) {
      const value = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(44 + i * 2, value < 0 ? value * 0x8000 : value * 0x7fff, true);
    }
    return new Blob([buffer], {type: "audio/wav"});
  }
  function beginSegment() {
    const capacity = Math.floor(context.sampleRate * preRollMs / 1000);
    const samples = new Float32Array(capacity);
    for (let i = 0; i < capacity; i++) samples[i] = ring[(ringWrite + i) % capacity];
    segment = {parts: [samples], length: samples.length};
    abortActive("barge-in");
    setState("capturing"); resetIdle();
  }
  function finishSegment() {
    const current = segment; segment = null;
    if (!current || current.length <= Math.floor(context.sampleRate * speechMs / 1000)) return;
    const samples = new Float32Array(current.length);
    let offset = 0;
    for (const part of current.parts) { samples.set(part, offset); offset += part.length; }
    const blob = encodeWav(samples);
    if (blob.size > maxTurnBytes) { setState("listening", "turn-too-large"); return; }
    const controller = new AbortController(), turn = {controller, id: ++run}; active = turn;
    setState("processing", {bytes: blob.size, type: blob.type}); resetIdle();
    Promise.resolve().then(() => {
      if (controller.signal.aborted) return;
      return onTurn(blob, controller.signal);
    }).then(
      () => { if (active === turn && !controller.signal.aborted) { active = null; setState("listening"); } },
      error => { if (active === turn && !controller.signal.aborted) { active = null; setState("listening", error); } }
    );
  }
  function processAudio(event) {
    if (closed) return;
    const input = event.inputBuffer.getChannelData(0), capacity = ring.length;
    let energy = 0;
    for (let i = 0; i < input.length; i++) {
      const sample = input[i]; energy += sample * sample; ring[ringWrite] = sample; ringWrite = (ringWrite + 1) % capacity;
    }
    const rms = Math.sqrt(energy / input.length), blockMs = input.length * 1000 / context.sampleRate;
    if (segment?.discarded) {
      silenceMs = rms < threshold ? silenceMs + blockMs : 0;
      if (silenceMs >= silenceLimit()) { segment = null; silenceMs = 0; }
    } else if (!segment) {
      candidateMs = rms >= threshold ? candidateMs + blockMs : 0;
      if (candidateMs >= speechMs) { beginSegment(); candidateMs = 0; }
    } else {
      const block = new Float32Array(input);
      const maxSamples = Math.floor((maxTurnBytes - 44) / 2);
      if (segment.length + block.length > maxSamples) {
        segment = {discarded: true}; silenceMs = 0;
        setState("listening", "turn-too-large"); return;
      }
      segment.parts.push(block); segment.length += block.length;
      silenceMs = rms < threshold ? silenceMs + blockMs : 0;
      if (rms >= threshold) resetIdle();
      if (silenceMs >= silenceLimit()) { silenceMs = 0; finishSegment(); }
    }
  }
  async function startCapture() {
    if (closed || !["off", "stopped"].includes(state) || !consent.checked) return;
    setState("requesting"); start.disabled = true; stopButton.disabled = false;
    const thisRun = ++run;
    ringWrite = candidateMs = silenceMs = 0; segment = null;
    let acquired, audioContext;
    try {
      const constraints = getConstraints ? getConstraints() : {audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true}};
      acquired = await navigator.mediaDevices.getUserMedia(constraints);
      if (closed || thisRun !== run || !consent.checked) { acquired.getTracks().forEach(track => track.stop()); return; }
      audioContext = new AudioContext(); await audioContext.resume();
      if (closed || thisRun !== run || !consent.checked) {
        acquired.getTracks().forEach(track => track.stop());
        await audioContext.close();
        return;
      }
      stream = acquired;
      for (const track of stream.getTracks()) track.addEventListener("ended", trackEnded, {once: true});
      context = audioContext;
      source = context.createMediaStreamSource(stream); processor = context.createScriptProcessor(2048, 1, 1);
      mute = context.createGain(); mute.gain.value = 0;
      ring = new Float32Array(Math.max(1, Math.floor(context.sampleRate * preRollMs / 1000)));
      processor.onaudioprocess = processAudio; source.connect(processor); processor.connect(mute); mute.connect(context.destination);
      setState("listening"); resetIdle();
    } catch (error) {
      if (stream !== acquired) acquired?.getTracks().forEach(track => track.stop());
      if (context !== audioContext) audioContext?.close().catch(() => {});
      if (!closed && thisRun === run) { setState("error", error); stopResources("capture-error", true, true); }
    }
  }
  start.addEventListener("click", startCapture);
  stopButton.addEventListener("click", () => stopResources("user-stop", true, true));
  consent.addEventListener("change", () => {
    start.disabled = !consent.checked || closed;
    if (!consent.checked && !["off", "stopped"].includes(state)) stopResources("consent-revoked", true, true);
  });
  const offline = () => {
    if (!closed && !["off", "stopped"].includes(state)) stopResources("offline", true, true);
  };
  const pageHide = () => {
    stopResources("pagehide");
    window.removeEventListener("offline", offline);
  };
  window.addEventListener("offline", offline);
  window.addEventListener("pagehide", pageHide, {once: true});
  return {stop: reason => stopResources(reason || "user-stop", true, true), getState: () => state};
};
