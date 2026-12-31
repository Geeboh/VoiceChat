"use strict";
const $ = id => document.getElementById(id);
const state = {token: "", status: null, history: [], current: null, context: null,
  lastAudio: null, recorder: null, continuousTurn: null, continuousListening: false,
  selectedTrash: new Set(), purgePlan: null,
  session: null, sessionVoice: null, voiceRequest: 0, scene: null, palette: null,
  personas: null, auditions: null, auditionBusy: false, auditionRefresh: 0,
  sceneBusy: false, paletteBusy: false, studioBusy: false, studio: null, preview: null};
let noticeTimer;
const deviceChoice = window.DeviceChoice.create({
  select: $("microphone"), status: $("microphone-status"), mediaDevices: navigator.mediaDevices,
  onChange({reason}) {
    const capture = state.recorder;
    if (!capture) return;
    cancelCapture(capture);
    setPlayback("Stopped");
    if (reason !== "removed") $("microphone-status").textContent = "Recording stopped because microphone selection changed. Start a new turn to use it.";
  },
});
function sessionId() { return state.session?.session_id || null; }
function mutationKey() { return crypto.randomUUID().replaceAll("-", ""); }
async function refreshSessionVoice() {
  const session = state.session;
  if (!session) return;
  const request = ++state.voiceRequest;
  let current;
  try {
    current = await api("/api/session-voice/get", {session_id: session.session_id});
  } catch (error) {
    if (request !== state.voiceRequest || session !== state.session) return;
    state.sessionVoice = null;
    $("voice").value = session.voice || state.status.voice;
    $("apply-voice").disabled = $("undo-voice").disabled = true;
    $("model-voice-grant-row").hidden = true;
    $("session-voice-status").textContent = "Runtime catalog unavailable. Manual voice entry remains available for audition.";
    return;
  }
  if (request !== state.voiceRequest || session !== state.session) return;
  state.personas?.syncActive(current.persona || null);
  state.sessionVoice = current;
  const voices = $("runtime-voices");
  voices.replaceChildren();
  for (const voice of current.voices) {
    const option = document.createElement("option");
    option.value = voice; voices.append(option);
  }
  $("voice").value = current.voice;
  $("apply-voice").disabled = !current.voices.includes(current.voice);
  $("undo-voice").disabled = !current.previous_voice || !current.voices.includes(current.previous_voice);
  $("model-voice-grant-row").hidden = !(state.status.capabilities.allow_session_voice_writes &&
    state.status.capabilities.chat_configured);
  $("model-voice-grant").checked = current.model_write_enabled;
  $("session-voice-status").textContent = `Session voice: ${current.voice}. Revision ${current.revision}.`;
}
async function selectSessionVoice(voice, operation = "select", target = undefined) {
  const current = state.sessionVoice;
  if (!current || !sessionId()) throw new Error("Session voice is not ready");
  const body = {session_id: sessionId(), expected_revision: current.revision, idempotency_key: mutationKey()};
  if (operation === "reset") body.target = target;
  else if (operation === "persona-activate" || operation === "persona-deactivate") {
    body.persona_id = voice.persona_id;
    body.revision = voice.revision;
  }
  else if (operation === "profile") {
    body.profile_id = voice.item_id; body.profile_revision = voice.revision;
  } else body.voice = voice;
  try {
    state.sessionVoice = await api("/api/session-voice/" + operation, body);
  } catch (error) {
    await refreshSessionVoice();
    throw error;
  }
  await refreshSessionVoice();
}
function notify(message, error = false) {
  $("notification").textContent = message;
  $("notification").classList.toggle("error", error);
  $("notification").hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => $("notification").hidden = true, error ? 14000 : 6500);
}
function headers(extra = {}) { return {Authorization: "Bearer " + state.token, ...extra}; }
async function checked(response) {
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw Object.assign(new Error(data.error || `Request failed (${response.status})`), {status: response.status});
  }
  return response;
}
async function api(path, body = undefined, signal = undefined) {
  const response = await checked(await fetch(path, {method: body === undefined ? "GET" : "POST",
    headers: headers(body === undefined ? {} : {"Content-Type": "application/json"}),
    body: body === undefined ? undefined : JSON.stringify(body), signal, cache: "no-store"}));
  return response.json();
}
function guard(run) {
  if (run !== state.current || run.cancelled) throw new DOMException("Cancelled", "AbortError");
}
function setPlayback(label) { $("playback-state").textContent = label; }
function updateStop() {
  $("stop").disabled = !(state.current || state.recorder || state.continuousListening ||
    state.preview || state.sceneBusy || state.paletteBusy || state.studioBusy || state.auditionBusy);
}
async function context() {
  if (!state.context) state.context = new AudioContext({latencyHint: "interactive"});
  await state.context.resume();
  return state.context;
}
function markInterrupted(run) {
  if (run.historyEntry && !run.finished) {
    run.historyEntry.content = "[Playback was interrupted or failed; these intended words are not confirmed heard:] " + run.spokenText;
    if (run.turn) {
      run.turn.classList.add("interrupted");
      run.turn.querySelector(".role").textContent = "Assistant · playback incomplete";
    }
  }
}
function resetRecordingControls() {
  $("record").textContent = "Push to talk";
  $("record").setAttribute("aria-pressed", "false");
  $("hands-free").textContent = "Start hands-free";
  $("hands-free").setAttribute("aria-pressed", "false");
  $("record-status").textContent = "";
}
function cancelCapture(capture) {
  if (state.recorder !== capture) return;
  capture.cancelled = true;
  state.recorder = null;
  clearInterval(capture.vadTimer);
  clearTimeout(capture.timeout);
  capture.audioSource?.disconnect();
  if (capture.recorder && capture.recorder.state !== "inactive") capture.recorder.stop();
  capture.stream?.getTracks().forEach(track => track.stop());
  resetRecordingControls();
  updateStop();
}
function cancelRun(run, reason) {
  if (!run || run.cancelled) return;
  run.cancelled = true;
  run.controller.abort(reason);
  for (const node of run.nodes) { try { node.stop(); } catch (_) {} }
  run.nodes.clear();
  markInterrupted(run);
  api("/api/cancel", {generation_id: run.id, session_id: sessionId()}).catch(() => {});
  if (state.current === run) state.current = null;
  updateStop();
}
function stopCurrent(stopContinuous = true) {
  stopLibraryPreview();
  state.scene?.stopAll();
  state.palette?.stop();
  state.auditions?.stop();
  cancelRun(state.current, "stopped");
  if (state.recorder) cancelCapture(state.recorder);
  if (stopContinuous && state.continuousListening) state.continuousTurn?.stop("user-stop");
  updateStop();
  setPlayback("Stopped");
}
function startRun(stopContinuous = true) {
  stopCurrent(stopContinuous);
  const run = {id: crypto.randomUUID().replace(/-/g, ""), controller: new AbortController(), nodes: new Set(), cancelled: false, finished: false};
  state.current = run;
  $("stop").disabled = false;
  return run;
}
function finishRun(run) {
  if (state.current === run) {
    state.current = null;
    updateStop();
  }
}
function failedRun(run, error) {
  run.controller.abort();
  if (!run.cancelled) api("/api/cancel", {generation_id: run.id, session_id: sessionId()}).catch(() => {});
  for (const node of run.nodes) { try { node.stop(); } catch (_) {} }
  run.nodes.clear();
  markInterrupted(run);
  if (error.name !== "AbortError" && !run.cancelled) {
    notify(error.message, true);
    setPlayback("Could not complete audio");
  }
}
state.continuousTurn = window.mountContinuousTurn({
  root: $("continuous-turn"),
  getConstraints: () => deviceChoice.constraints(),
  getEndSilenceMs: () => Number($("pause-tolerance").value),
  onState(next, detail) {
    state.continuousListening = !["off", "stopped", "error"].includes(next);
    if (detail instanceof Error) notify(detail.message, true);
    updateStop();
  },
  onInterrupt() {
    if (state.current?.continuous) cancelRun(state.current, "barge-in");
  },
  onTurn: async (blob, signal) => {
    if (signal.aborted) return;
    const id = crypto.randomUUID().replace(/-/g, "");
    setPlayback("Transcribing locally…");
    const cancelSTT = () => { api("/api/cancel", {generation_id: id}).catch(() => {}); };
    signal.addEventListener("abort", cancelSTT, {once: true});
    let result;
    try {
      const response = await checked(await fetch("/api/transcribe", {method: "POST", signal,
        headers: headers({"Content-Type": "audio/wav", "X-Filename": "continuous-turn.wav", "X-Generation-ID": id}), body: blob}));
      result = await response.json();
    } finally {
      signal.removeEventListener("abort", cancelSTT);
    }
    if (signal.aborted) return;
    if (!result.text.trim()) {setPlayback("Listening for your next turn…"); return;}
    $("message").value = result.text;
    await submitChat(result.text, signal);
  },
});
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
function updateVoiceActivity(capture, rms, now) {
  if (rms >= 0.02) {
    capture.heardSpeech = true;
    capture.lastVoiceAt = now;
  }
  return capture.heardSpeech && now - capture.lastVoiceAt >= capture.pauseMs;
}

async function speak(run, words, direction, voice, segmentId = null, sessionBound = true, cloneLanguage = null) {
  guard(run);
  if (segmentId === null) {
    state.lastAudio = null;
    $("save-audio").disabled = true;
  }
  const audio = await context();
  guard(run);
  setPlayback("Preparing speech…");
  const started = performance.now();
  const body = cloneLanguage === null ? {generation_id: run.id, spoken_text: words, delivery: direction, voice}
    : {generation_id: run.id, text: words, voice, language: cloneLanguage};
  if (sessionBound) body.session_id = sessionId();
  if (segmentId !== null) body.segment_id = segmentId;
  const response = await checked(await fetch(cloneLanguage === null ? "/api/speak" : "/api/clone-studio/speak", {method: "POST", headers: headers({"Content-Type": "application/json"}),
    body: JSON.stringify(body), signal: run.controller.signal}));
  if (response.headers.get("X-Sample-Format") !== "s16le" || response.headers.get("X-Sample-Rate") !== "24000") {
    throw new Error("The server returned an unexpected PCM format");
  }
  const reader = response.body.getReader();
  let nextTime = audio.currentTime + 0.08, pending = new Uint8Array(0), first = true, bytes = 0;
  const parts = [];
  try {
    while (true) {
      guard(run);
      // Bound scheduled browser audio. HTTP and server response sizes are independently bounded.
      while (nextTime - audio.currentTime > 2) { guard(run); await delay(50); }
      const {value, done} = await reader.read();
      guard(run);
      if (done) break;
      if (!value.length) continue;
      bytes += value.length;
      if (bytes > state.status.max_audio_seconds * 24000 * 2) throw new Error("Audio exceeded the configured length limit");
      parts.push(value.slice());
      if (first) {
        $("timing").textContent = `First PCM at browser: ${(performance.now() - started).toFixed(0)} ms · 24 kHz mono`;
        first = false;
      }
      const combined = new Uint8Array(pending.length + value.length);
      combined.set(pending); combined.set(value, pending.length);
      const count = Math.floor(combined.length / 2);
      pending = combined.slice(count * 2);
      if (!count) continue;
      const buffer = audio.createBuffer(1, count, 24000);
      const floats = buffer.getChannelData(0), view = new DataView(combined.buffer);
      for (let i = 0; i < count; i++) floats[i] = view.getInt16(i * 2, true) / 32768;
      const node = audio.createBufferSource(); node.buffer = buffer; node.connect(audio.destination);
      nextTime = Math.max(nextTime, audio.currentTime + 0.03);
      run.nodes.add(node); node.onended = () => {run.nodes.delete(node); node.disconnect();};
      node.start(nextTime); nextTime += buffer.duration;
      setPlayback("Speaking");
    }
    if (pending.length || first) throw new Error("Speech ended with incomplete or missing audio");
    while (audio.currentTime < nextTime) { guard(run); await delay(50); }
    guard(run);
    if (segmentId === null) {
      run.finished = true;
      state.lastAudio = {parts, bytes, words, direction, voice};
      $("save-audio").disabled = false;
      setPlayback("Ready to listen");
    }
    return {parts, bytes};
  } catch (error) {
    await reader.cancel().catch(() => {});
    throw error;
  }
}

function finishStreamedTurn(run, reply) {
  run.turn.querySelector("p").textContent = reply.spoken_text;
  run.historyEntry.content = reply.spoken_text;
  state.history.push(run.historyEntry);
  run.turn.classList.remove("interrupted");
  run.turn.querySelector(".role").textContent = "Assistant";
  run.finished = true;
  state.lastAudio = {parts: run.audioParts, bytes: run.audioBytes, words: reply.spoken_text,
    direction: reply.delivery.instruction, voice: run.voice};
  $("save-audio").disabled = false;
  setPlayback("Ready to listen");
}

function addTurn(role, words, delivery = "") {
  $("transcript").querySelector(".empty")?.remove();
  const section = document.createElement("section"); section.className = "turn " + role;
  const name = document.createElement("span"); name.className = "role"; name.textContent = role === "user" ? "You" : "Assistant";
  const text = document.createElement("p"); text.textContent = words;
  section.append(name, text);
  if (delivery) {
    const details = document.createElement("details"), summary = document.createElement("summary"), note = document.createElement("p");
    summary.textContent = "Delivery note"; note.textContent = delivery; details.append(summary, note); section.append(details);
  }
  $("transcript").append(section); $("transcript").scrollTop = $("transcript").scrollHeight;
  return section;
}

$("login-form").addEventListener("submit", async event => {
  event.preventDefault(); state.token = $("token").value.trim();
  try {
    state.status = await api("/api/status");
    state.session = await api("/api/session-voice", {});
    $("token").value = ""; $("login").hidden = true; $("workspace").hidden = false;
    $("connection-status").textContent = "Connected to your local workspace";
    $("version").textContent = state.status.version;
    $("record").disabled = $("hands-free").disabled = !state.status.capabilities.stt_configured || !window.isSecureContext;
    $("record-status").textContent = !window.isSecureContext ? "Microphone needs a trusted HTTPS connection." : !state.status.capabilities.stt_configured ? "Configure local speech recognition to record." : "";
    $("preview-purge").disabled = state.status.capabilities.permanent_removal === false;
    if ($("preview-purge").disabled) $("preview-purge").title = "Permanent removal is unavailable on Windows; Trash can be restored.";
    showCapabilities();
    await refreshSessionVoice();
    window.mountCloneStudio($("clone-studio"), {api, notify,
      uploadReference: (file, consent) => uploadAudio(file, file.name, "reference", consent),
      speak: async (text, voice, language) => {
        const run = startRun();
        try {await speak(run, text, "", voice, null, false, language);}
        catch (error) {failedRun(run, error);}
        finally {finishRun(run);}
      }});
    state.archive = window.VoiceConversations.mount({root: $("saved-conversations"), api,
      isGenerationActive: () => Boolean(state.current || state.recorder || state.continuousListening),
      getSnapshot() {
        if (state.current || state.recorder) throw new Error("Finish or stop the turn before saving.");
        return {turns: [...$("transcript").querySelectorAll(".turn")].map(section => {
          const turn = {role: section.classList.contains("user") ? "user" : "assistant",
            text: section.querySelector("p").textContent};
          if (section.classList.contains("interrupted")) turn.interrupted = true;
          const note = section.querySelector("details p");
          if (note) turn.delivery = {instruction: note.textContent};
          return turn;
        })};
      },
      restoreSnapshot(record) {
        stopCurrent();
        state.history = [];
        state.lastAudio = null;
        $("message").value = "";
        $("save-audio").disabled = true;
        $("transcript").replaceChildren();
        for (const turn of record.turns) {
          const row = addTurn(turn.role, turn.text, turn.delivery?.instruction);
          if (turn.interrupted) {
            row.classList.add("interrupted");
            row.querySelector(".role").textContent = "Assistant · playback incomplete";
          } else state.history.push({role: turn.role, content: turn.text});
        }
      }});
    const dictionary = "/api/pronunciation";
    window.PronunciationLexicon.mount($("pronunciation"), {
      get: () => api(dictionary),
      preview: (text, source, replacement) => api(`${dictionary}/preview`,
        source || replacement ? {text, source, replacement} : {text}),
      add: (source, replacement, expected_revision) => api(`${dictionary}/add`, {source, replacement, expected_revision}),
      remove: (rule_id, expected_revision) => api(`${dictionary}/remove`, {rule_id, expected_revision}),
      setEnabled: (enabled, expected_revision) => api(`${dictionary}/enable`, {enabled, expected_revision})
    });
    if (state.status.capabilities.tts_pins_configured) {
      state.personas = window.VoicePersonas.create({container: $("voice-personas"), api,
        activatePersona: target => selectSessionVoice(target, "persona-activate"),
        deactivatePersona: target => selectSessionVoice(target, "persona-deactivate")});
      window.VoiceProfiles.create({container: $("voice-profiles"), api, catalog: state.sessionVoice?.voices,
        session: state.sessionVoice, selectSessionVoice: profile => selectSessionVoice(profile, "profile")});
      state.palette = window.VocalPalette.mount($("vocal-palette"), {
        list: () => api("/api/vocal-palette"),
        profiles: async () => ({items: (await api("/api/voice-profiles")).profiles.filter(p =>
          p.runtime_status === "listed" && p.provenance_status === "current")}),
        assets: async () => ({items: (await api("/api/assets")).active.filter(a =>
          ["generated", "recording"].includes(a.kind) && a.audio.duration_seconds <= 15)}),
        add: data => api("/api/vocal-palette", data),
        remove: id => api(`/api/vocal-palette/${encodeURIComponent(id)}/remove`, {}),
        resolve: (id, profile) => api(`/api/vocal-palette/${encodeURIComponent(id)}/resolve`, profile)
      }, {stop: stopCurrent, exportAsset: async (id, {signal} = {}) => (await clipResponse(id, signal)).blob(),
          onActivity: busy => {state.paletteBusy = busy; updateStop();}});
    } else {
      $("voice-profiles").textContent = "Set the speech runtime ID and model revision before saving voice profiles.";
      $("voice-personas").textContent = "Saved personas need a pinned voice profile.";
    }
    state.scene = window.SceneMixer.mount({root: $("scene-mixer"), catalog: [],
      fetchAudio: async (id, {signal}) => (await clipResponse(id, signal)).arrayBuffer(),
      onActivity: busy => {state.sceneBusy = busy; updateStop();}});
    state.auditions = window.BlindAuditions.mount({root: $("blind-auditions"), catalog: [],
      fetchAudio: async (id, {signal}) => (await clipResponse(id, signal)).blob(),
      onActivity: busy => {state.auditionBusy = busy; updateStop();}});
    state.studio = window.GenerationStudio.mount($("generation-studio"), api, exportAsset,
      busy => {state.studioBusy = busy; updateStop();});
    if (!state.status.capabilities.chat_configured) notify("Add your local LLM base URL and model ID to the server configuration. Voice auditions can be tried separately.");
  } catch (error) {state.token = ""; notify(error.message, true);}
});

$("voice").addEventListener("change", () => {
  $("apply-voice").disabled = !state.sessionVoice?.voices.includes($("voice").value) ||
    $("voice").value === state.sessionVoice?.voice;
});
$("apply-voice").addEventListener("click", async () => {
  try { await selectSessionVoice($("voice").value); }
  catch (error) { notify(error.message, true); }
});
$("undo-voice").addEventListener("click", async () => {
  try { await selectSessionVoice(null, "reset", "previous_voice"); }
  catch (error) { notify(error.message, true); }
});
$("model-voice-grant").addEventListener("change", async () => {
  const enabled = $("model-voice-grant").checked;
  try {
    state.sessionVoice = await api("/api/session-voice/model-grant", {session_id: sessionId(), enabled});
    await refreshSessionVoice();
  } catch (error) {
    $("model-voice-grant").checked = !enabled;
    notify(error.message, true);
  }
});
document.querySelectorAll(".tab").forEach(button => button.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach(item => item.classList.toggle("selected", item === button));
  document.querySelectorAll(".panel").forEach(panel => panel.hidden = panel.id !== button.dataset.panel);
  if (button.dataset.panel === "library") refreshAssets();
  if (button.dataset.panel === "laboratory") {
    state.palette?.refresh();
    state.personas?.refreshProfiles();
    refreshAuditions().catch(error => notify(error.message, true));
  }
}));

function codePointLength(value) {
  let length = 0;
  for (const _ of value) length++;
  return length;
}

async function submitChat(message, continuousSignal = null) {
  const run = startRun(false);
  if (continuousSignal || state.continuousListening) run.continuous = true;
  if (continuousSignal) {
    const cancel = () => cancelRun(run, "barge-in");
    continuousSignal.addEventListener("abort", cancel, {once: true});
    run.controller.signal.addEventListener("abort", () => continuousSignal.removeEventListener("abort", cancel), {once: true});
  }
  try {
    run.voice = state.sessionVoice?.voice || state.status.voice;
    await context(); guard(run);
    const history = state.history.slice(-20).map(item => ({role: item.role, content: item.content.slice(0, 4000)}));
    addTurn("user", message); state.history.push({role: "user", content: message}); $("message").value = "";
    setPlayback("Thinking about the reply and its delivery…");
    if (!state.status.capabilities.streaming_llm_segments) {
      const result = await api("/api/chat", {message, history, generation_id: run.id, session_id: sessionId()}, run.controller.signal);
      guard(run);
      if (typeof result.spoken_text !== "string" || !result.spoken_text.trim() || result.spoken_text.length > 4000 ||
          typeof result.delivery !== "string" || !result.delivery.trim() || result.delivery.length > 1000) {
        throw new Error("The server returned an invalid explicit turn");
      }
      run.spokenText = result.spoken_text;
      run.turn = addTurn("assistant", result.spoken_text, result.delivery);
      run.historyEntry = {role: "assistant", content: result.spoken_text};
      await speak(run, result.spoken_text, result.delivery, run.voice);
      guard(run);
      state.history.push(run.historyEntry);
      return;
    }
    const response = await checked(await fetch("/api/generations", {method: "POST", headers: headers({"Content-Type": "application/json"}),
      body: JSON.stringify({message, history, generation_id: run.id, session_id: sessionId()}), signal: run.controller.signal, cache: "no-store"}));
    const reader = response.body.getReader(), decoder = new TextDecoder();
    let pending = "", nextSegment = 0, reply = null;
    const consume = async line => {
      if (!line) return;
      if (line.length > 8192) throw new Error("The server returned an oversized generation event");
      const event = JSON.parse(line); guard(run);
      if (!event || typeof event !== "object" || Array.isArray(event) || reply ||
          event.version !== 1 || event.generation_id !== run.id ||
          !["segment", "complete", "failure"].includes(event.type)) throw new Error("The server returned an invalid generation event");
      const keys = Object.keys(event).sort().join(",");
      const expected = event.type === "segment" ? "delivery,generation_id,segment_id,spoken_text,type,version"
        : event.type === "complete" ? "delivery,generation_id,segment_count,spoken_text,type,version"
          : "error,generation_id,type,version";
      if (keys !== expected) throw new Error("The server returned an invalid generation event");
      if (event.type === "failure") {
        if (typeof event.error !== "string" || codePointLength(event.error) > 1000) throw new Error("The server returned an invalid generation error");
        throw new Error(event.error || "The generation failed");
      }
      if (event.type === "complete") {
        if (!Number.isInteger(event.segment_count) || event.segment_count < 0 || event.segment_count > 1000000 ||
            typeof event.spoken_text !== "string" || codePointLength(event.spoken_text) > 4000 ||
            typeof event.delivery?.instruction !== "string" || codePointLength(event.delivery.instruction) > 1000) {
          throw new Error("The server returned an invalid generation completion");
        }
        if (Object.keys(event.delivery || {}).sort().join(",") !== "instruction") throw new Error("The server returned invalid delivery instructions");
        reply = event; return;
      }
      const instruction = event.delivery?.instruction;
      if (event.segment_id !== nextSegment++ || typeof event.spoken_text !== "string" ||
          !event.spoken_text.trim() || codePointLength(event.spoken_text) > 2000 ||
          typeof instruction !== "string" || codePointLength(instruction) > 1000) throw new Error("The server returned an invalid speech segment");
      if (Object.keys(event.delivery || {}).sort().join(",") !== "instruction") throw new Error("The server returned invalid delivery instructions");
      run.spokenText = (run.spokenText || "") + (run.spokenText ? " " : "") + event.spoken_text;
      if (!run.turn) {
        state.lastAudio = null;
        $("save-audio").disabled = true;
        run.audioParts = [];
        run.audioBytes = 0;
        run.turn = addTurn("assistant", run.spokenText, instruction);
        run.turn.classList.add("interrupted");
        run.turn.querySelector(".role").textContent = "Assistant · playback incomplete";
        run.historyEntry = {role: "assistant", content: run.spokenText};
      } else {
        run.turn.querySelector("p").textContent = run.spokenText;
        run.historyEntry.content = run.spokenText;
      }
      const audio = await speak(run, event.spoken_text, instruction, run.voice, event.segment_id);
      for (const part of audio.parts) run.audioParts.push(part);
      run.audioBytes += audio.bytes;
    };
    while (true) {
      const {value, done} = await reader.read();
      pending += decoder.decode(value || new Uint8Array(), {stream: !done});
      let boundary;
      while ((boundary = pending.indexOf("\n")) >= 0) {
        const line = pending.slice(0, boundary); pending = pending.slice(boundary + 1);
        await consume(line);
      }
      if (pending.length > 8192) throw new Error("The server returned an oversized generation event");
      if (done) break;
    }
    if (pending) await consume(pending);
    guard(run);
    if (!reply || reply.segment_count !== nextSegment || typeof reply.spoken_text !== "string" ||
        reply.spoken_text.replace(/\s+/g, " ").trim() !== run.spokenText.replace(/\s+/g, " ").trim() ||
        typeof reply.delivery?.instruction !== "string") throw new Error("The server ended the turn before all speech segments arrived");
    finishStreamedTurn(run, reply);
  } catch (error) {failedRun(run, error);} finally {finishRun(run);}
}
$("chat-form").addEventListener("submit", event => {
  event.preventDefault();
  const message = $("message").value.trim();
  if (message) void submitChat(message);
});

$("audition-form").addEventListener("submit", async event => {
  event.preventDefault(); const run = startRun();
  try {await context(); await speak(run, $("audition-text").value.trim(), $("delivery").value.trim(), $("voice").value.trim(), null, false);}
  catch (error) {failedRun(run, error);} finally {finishRun(run);}
});
$("stop").addEventListener("click", async () => {
  stopCurrent();
  if (state.studioBusy) {
    try {await state.studio.stopAll();}
    catch (error) {notify(error.message, true);}
  }
});
window.addEventListener("offline", () => {
  if ($("stop").disabled) return;
  stopCurrent();
  notify("Connection lost. The turn stopped. Start a new turn after reconnecting.", true);
});
window.addEventListener("pagehide", () => {
  if (!$("stop").disabled) stopCurrent();
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden && state.recorder) {
    stopCurrent();
    notify("Microphone stopped while the tab was hidden. Start a new turn to record.");
  }
});
$("new-chat").addEventListener("click", () => {
  stopCurrent();
  state.archive.resetSelection();
  state.history = [];
  state.lastAudio = null;
  $("save-audio").disabled = true;
  $("message").value = "";
  $("transcript").replaceChildren();
  notify("New conversation. Saved conversations are unchanged.");
});

function wavBlob(record) {
  const bytes = new ArrayBuffer(44), view = new DataView(bytes);
  const text = (offset, value) => {for (let i = 0; i < value.length; i++) view.setUint8(offset + i, value.charCodeAt(i));};
  text(0, "RIFF"); view.setUint32(4, record.bytes + 36, true); text(8, "WAVE"); text(12, "fmt ");
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true); view.setUint32(24, 24000, true);
  view.setUint32(28, 48000, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true); text(36, "data"); view.setUint32(40, record.bytes, true);
  return new Blob([bytes, ...record.parts], {type: "audio/wav"});
}
async function uploadAudio(body, filename, kind, consent = false) {
  const response = await checked(await fetch("/api/assets", {method: "POST", headers: headers({"Content-Type": "application/octet-stream",
    "X-Filename": encodeURIComponent(filename), "X-Asset-Kind": kind, "X-Consent-Declared": String(consent)}), body}));
  return response.json();
}
$("save-audio").addEventListener("click", async () => {
  const recording = state.lastAudio; if (!recording) return;
  $("save-audio").disabled = true;
  try {
    const asset = await uploadAudio(wavBlob(recording), "generated-speech.wav", "generated");
    await api(`/api/assets/${asset.id}/metadata`, {transcript: recording.words, delivery: recording.direction, voice: recording.voice});
    notify("Saved the completed audio with its text and delivery notes.");
  } catch (error) {notify(error.message, true); $("save-audio").disabled = false;}
});

async function startRecording(automatic = false) {
  if (state.recorder) {
    if (!state.recorder.recorder) stopCurrent();
    else if (state.recorder.recorder.state !== "inactive") state.recorder.recorder.stop();
    return;
  }
  stopCurrent();
  const capture = {recorder: null, stream: null, cancelled: false, chunks: [], bytes: 0,
    automatic, pauseMs: Number($("pause-tolerance").value), heardSpeech: false, lastVoiceAt: 0};
  state.recorder = capture;
  $("record").setAttribute("aria-pressed", String(!automatic));
  $("hands-free").textContent = automatic ? "Stop hands-free turn" : "Start hands-free";
  $("hands-free").setAttribute("aria-pressed", String(automatic));
  $("record-status").textContent = "Waiting for microphone permission…";
  $("stop").disabled = false;
  let stream, audio;
  try {
    if (automatic) audio = await context();
    if (capture.cancelled || state.recorder !== capture) return;
    stream = await navigator.mediaDevices.getUserMedia(deviceChoice.constraints());
    if (capture.cancelled || state.recorder !== capture) {stream.getTracks().forEach(track => track.stop()); return;}
    capture.stream = stream;
    const mime = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/webm"].find(type => MediaRecorder.isTypeSupported(type));
    if (!mime) throw new Error("This browser does not provide a supported microphone recording format");
    const recorder = new MediaRecorder(stream, {mimeType: mime});
    capture.recorder = recorder;
    capture.timeout = setTimeout(() => {if (recorder.state !== "inactive") recorder.stop();}, Math.min(state.status.max_audio_seconds, 300) * 1000);
    recorder.addEventListener("dataavailable", event => {
      if (capture.cancelled || state.recorder !== capture) return;
      if (event.data.size) {capture.chunks.push(event.data); capture.bytes += event.data.size;}
      if (capture.bytes > state.status.max_upload_bytes) {capture.cancelled = true; if (recorder.state !== "inactive") recorder.stop(); notify("Recording exceeded the upload limit.", true);}
    });
    recorder.addEventListener("stop", async () => {
      clearTimeout(capture.timeout); clearInterval(capture.vadTimer); capture.audioSource?.disconnect();
      stream.getTracks().forEach(track => track.stop());
      const isCurrent = state.recorder === capture;
      if (isCurrent) {
        state.recorder = null;
        resetRecordingControls();
        updateStop();
      }
      if (capture.cancelled || !isCurrent || !capture.bytes) return;
      const run = startRun(); setPlayback("Transcribing locally…");
      let autoSend = false;
      try {
        const body = new Blob(capture.chunks, {type: mime});
        const response = await checked(await fetch("/api/transcribe", {method: "POST", signal: run.controller.signal,
          headers: headers({"Content-Type": "application/octet-stream", "X-Filename": mime.includes("ogg") ? "recording.ogg" : "recording.webm", "X-Generation-ID": run.id}), body}));
        const result = await response.json(); guard(run); $("message").value = result.text;
        if (capture.automatic) {
          autoSend = Boolean(result.text.trim());
          if (!autoSend) notify("No speech was recognized. Start another hands-free turn.");
        } else {
          setPlayback("Review your transcript, then send"); $("message").focus();
        }
      } catch (error) {failedRun(run, error);} finally {
        finishRun(run);
        if (autoSend) $("chat-form").requestSubmit();
      }
    });
    if (automatic) {
      const source = audio.createMediaStreamSource(stream), analyser = audio.createAnalyser();
      analyser.fftSize = 1024; source.connect(analyser); capture.audioSource = source;
      const samples = new Float32Array(analyser.fftSize);
      capture.vadTimer = setInterval(() => {
        analyser.getFloatTimeDomainData(samples);
        let energy = 0;
        for (const sample of samples) energy += sample * sample;
        if (updateVoiceActivity(capture, Math.sqrt(energy / samples.length), performance.now())) {
          clearInterval(capture.vadTimer);
          if (recorder.state !== "inactive") recorder.stop();
        }
      }, 100);
    }
    recorder.start(1000);
    $("record").textContent = automatic ? "Push to talk" : "Finish push-to-talk";
    $("record-status").textContent = automatic
      ? `Capturing speech locally; ${capture.pauseMs / 1000} s silence ends turn…`
      : "Recording push-to-talk audio locally…";
    $("stop").disabled = false; setPlayback(automatic ? "Capturing hands-free audio…" : "Recording push-to-talk audio");
  } catch (error) {
    stream?.getTracks().forEach(track => track.stop());
    if (state.recorder === capture) {state.recorder = null; resetRecordingControls(); updateStop();}
    if (!capture.cancelled) notify(error.message, true);
  }
}
$("record").addEventListener("click", () => startRecording(false));
$("hands-free").addEventListener("click", () => startRecording(true));
$("pause-tolerance").addEventListener("input", () => {
  $("pause-value").textContent = (Number($("pause-tolerance").value) / 1000).toFixed(1) + " seconds";
});

function humanBytes(number) {return number >= 1024 * 1024 ? (number / 1024 / 1024).toFixed(1) + " MiB" : (number / 1024).toFixed(0) + " KiB";}
function button(label, action, className = "quiet") {const item = document.createElement("button"); item.type = "button"; item.className = className; item.textContent = label; item.addEventListener("click", async () => {try {await action();} catch (error) {notify(error.message, true);}}); return item;}
async function clipResponse(id, signal) {
  if (!/^[a-f0-9]{32}$/.test(id)) throw new Error("Invalid library asset ID");
  const response = await checked(await fetch(`/api/assets/${id}/export?format=native`, {headers: headers(), signal}));
  const size = Number(response.headers.get("Content-Length"));
  if (!Number.isSafeInteger(size) || size <= 0 || size > 20 * 1024 * 1024) {
    await response.body?.cancel();
    throw new Error("This preview requires a clip no larger than 20 MiB");
  }
  return response;
}
function stopLibraryPreview() {
  const preview = state.preview;
  if (!preview) return;
  state.preview = null;
  preview.controller.abort();
  if (preview.audio) {
    preview.audio.pause();
    preview.audio.removeAttribute("src");
    preview.audio.load();
    preview.audio.remove();
  }
  if (preview.url) URL.revokeObjectURL(preview.url);
  updateStop();
}
async function exportAsset(asset, format, playContainer = null) {
  if (playContainer) {
    stopCurrent();
    const preview = {controller: new AbortController()};
    state.preview = preview;
    updateStop();
    try {
      const response = await checked(await fetch(`/api/assets/${asset.id}/export?format=native`,
        {headers: headers(), signal: preview.controller.signal}));
      const blob = await response.blob();
      if (state.preview !== preview) return;
      const audio = document.createElement("audio");
      preview.audio = audio;
      preview.url = URL.createObjectURL(blob);
      audio.controls = true;
      audio.src = preview.url;
      audio.addEventListener("ended", () => {if (state.preview === preview) stopLibraryPreview();}, {once: true});
      playContainer.append(audio);
      await audio.play();
    } catch (error) {
      if (state.preview !== preview) return;
      stopLibraryPreview();
      throw error;
    }
    return;
  }
  const response = await checked(await fetch(`/api/assets/${asset.id}/export?format=${encodeURIComponent(format)}`, {headers: headers()}));
  const blob = await response.blob(), url = URL.createObjectURL(blob);
  const anchor = document.createElement("a"); anchor.href = url;
  anchor.download = asset.id + "." + (format === "pack" ? "zip" : format === "native" ? asset.file.split(".").pop() : format);
  anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 2000);
}
function assetCard(asset, isTrash) {
  const card = document.createElement("article"); card.className = "asset";
  const title = document.createElement("h3"); title.textContent = asset.title;
  if (asset.pinned) {const badge = document.createElement("span"); badge.className = "badge"; badge.textContent = "PINNED"; title.append(badge);}
  const meta = document.createElement("p"); meta.className = "hint";
  meta.textContent = `${asset.kind} · ${asset.audio.duration_seconds.toFixed(1)} s · ${asset.audio.codec} · ${humanBytes(asset.size_bytes)}`;
  card.append(title, meta);
  const toolbar = document.createElement("div"); toolbar.className = "toolbar";
  if (isTrash) {
    const label = document.createElement("label"); label.className = "checkbox";
    const select = document.createElement("input"); select.type = "checkbox"; select.setAttribute("aria-label", "Select " + asset.title + " for removal");
    label.append(select, document.createTextNode("Select")); toolbar.append(label);
    toolbar.append(button("Restore", async () => {await api(`/api/assets/${asset.id}/restore`, {}); await refreshAssets();}));
  } else {
    toolbar.append(button("Play", () => exportAsset(asset, "native", card)));
    const formats = document.createElement("select"); formats.setAttribute("aria-label", "Download format for " + asset.title);
    const options = [["native", "Native audio"], ["opus", "Opus"], ["wav", "WAV"], ["pack", "Audio pack ZIP"]];
    if (asset.can_flac) options.splice(1, 0, ["flac", "FLAC"]);
    for (const [value, label] of options) {const option = document.createElement("option"); option.value = value; option.textContent = label; formats.append(option);}
    toolbar.append(formats, button("Download", () => exportAsset(asset, formats.value)));
    toolbar.append(button(asset.pinned ? "Unpin" : "Pin", async () => {await api(`/api/assets/${asset.id}/pin`, {pinned: !asset.pinned}); await refreshAssets();}));
    const trash = button("Move to Trash", async () => {await api(`/api/assets/${asset.id}/trash`, {}); await refreshAssets();});
    trash.disabled = asset.pinned || asset.in_use; toolbar.append(trash);
  }
  card.append(toolbar);
  if (!isTrash && asset.kind === "reference") {
    const inspection = document.createElement("div");
    inspection.className = "toolbar";
    ReferenceInspection.mount(inspection, asset, api, sessionId, state.status.capabilities.read_only_voice_tools);
    card.append(inspection);
  }
  return card;
}
async function refreshAuditions() {
  if (!state.auditions) return;
  const request = ++state.auditionRefresh;
  const [library, studio] = await Promise.all([api("/api/assets"), api("/api/studio")]);
  if (request !== state.auditionRefresh) return;
  const finished = new Map(studio.filter(j => j.status === "complete" && j.asset?.output_sha256)
    .map(j => [j.asset.id, j.asset.output_sha256]));
  state.auditions.updateCatalog(library.active.filter(a => finished.get(a.id) === a.sha256 && a.consent_declared === true &&
    a.kind === "generated" && a.size_bytes <= 20 * 1024 * 1024).map(a => ({
    item_id: a.id, name: a.title.slice(0, 120), kind: "audio", origin: "generated_audio", dry: true,
    authorized: true, revision: a.sha256, checksum: a.sha256, duration_seconds: a.audio.duration_seconds})));
}
let retentionPlan = null;
let retentionRevision = 0;
function clearRetentionPreview() {
  retentionRevision++;
  retentionPlan = null;
  $("retention-review").hidden = true;
  $("retention-trash").disabled = true;
  $("retention-confirm").value = "";
  $("retention-items").replaceChildren();
  $("retention-status").textContent = "";
}
$("retention-days").addEventListener("input", clearRetentionPreview);
$("retention-form").addEventListener("submit", async event => {
  event.preventDefault();
  clearRetentionPreview();
  const revision = retentionRevision;
  try {
    const plan = await api("/api/retention/preview", {age_days: $("retention-days").valueAsNumber});
    if (revision !== retentionRevision) return;
    $("retention-status").textContent = `${plan.candidate_count} eligible, ${humanBytes(plan.total_bytes)}. This review expires in ${plan.expires_in_seconds} seconds.`;
    for (const item of plan.candidates) {
      const li = document.createElement("li");
      li.textContent = `${item.id} · ${new Date(item.created_at * 1000).toLocaleDateString()} · ${humanBytes(item.size_bytes)}`;
      $("retention-items").append(li);
    }
    retentionPlan = plan.plan_id;
    $("retention-review").hidden = plan.candidate_count === 0;
  } catch (error) { if (revision === retentionRevision) notify(error.message, true); }
});
$("retention-confirm").addEventListener("input", () => {
  $("retention-trash").disabled = !retentionPlan || $("retention-confirm").value !== "MOVE TO TRASH";
});
$("retention-trash").addEventListener("click", async () => {
  if (!retentionPlan) return;
  const payload = {plan_id: retentionPlan, confirmation: $("retention-confirm").value};
  clearRetentionPreview();
  try {
    const result = await api("/api/retention/trash", payload);
    notify(`Moved ${result.moved_count} to Trash; ${result.not_moved_count} not moved.`, result.status === "partial");
    await refreshAssets();
  } catch (error) {notify(error.message, true);}
});
async function refreshAssets() {
  clearRetentionPreview();
  try {
    const result = await api("/api/assets");
    stopLibraryPreview();
    state.scene?.updateCatalog(result.active.filter(a => a.consent_declared === true &&
      ["generated", "recording"].includes(a.kind) &&
      a.size_bytes <= 20 * 1024 * 1024).map(a => ({item_id: a.id, name: a.title.slice(0, 120),
      origin: a.kind === "generated" ? "generated_audio" : "user_uploaded", authorized: true,
      kind: "audio", duration_seconds: a.audio.duration_seconds, revision: a.sha256})));
    state.selectedTrash.clear();
    state.purgePlan = null; $("purge-preview").hidden = true;
    for (const [id, items, isTrash] of [["assets", result.active, false], ["trash", result.trash, true]]) {
      $(id).replaceChildren(...items.map(asset => assetCard(asset, isTrash)));
      if (!items.length) {const empty = document.createElement("p"); empty.className = "hint"; empty.textContent = isTrash ? "Trash is empty." : "No saved audio yet."; $(id).append(empty);}
    }
    $("asset-warning").hidden = result.unknown_entries === 0;
    $("asset-warning").textContent = `${result.unknown_entries} unknown or damaged entries need inspection. They have been left untouched.`;
  } catch (error) {notify(error.message, true);}
}
$("refresh-assets").addEventListener("click", refreshAssets);
$("upload-form").addEventListener("submit", async event => {
  event.preventDefault(); const file = $("upload").files[0]; if (!file) return;
  if (file.size > state.status.max_upload_bytes) {notify("This file exceeds the configured upload limit.", true); return;}
  try {await uploadAudio(file, file.name, $("asset-kind").value, $("consent").checked); $("upload-form").reset(); notify("Audio uploaded and validated."); await refreshAssets();}
  catch (error) {notify(error.message, true);}
});
$("pack-import-form").addEventListener("submit", async event => {
  event.preventDefault(); const file = $("pack-import").files[0]; if (!file) return;
  const limit = state.status.max_upload_bytes + 64 * 1024 + 1024;
  if (file.size > limit) {notify("This audio pack exceeds the configured upload limit.", true); return;}
  try {
    const response = await checked(await fetch("/api/assets/import-pack", {method: "POST",
      headers: headers({"Content-Type": "application/octet-stream",
        "X-Consent-Declared": String($("pack-consent").checked)}), body: file}));
    await response.json(); $("pack-import-form").reset();
    notify("Audio pack imported and verified."); await refreshAssets();
  } catch (error) {notify(error.message, true);}
});
$("preview-purge").addEventListener("click", async () => {
  try {
    const plan = await api("/api/archive/preview", {ids: [...state.selectedTrash]}); state.purgePlan = plan;
    $("purge-entries").replaceChildren();
    for (const entry of plan.entries) {const line = document.createElement("p"); line.textContent = `${entry.title} · ${humanBytes(entry.bytes)}`; $("purge-entries").append(line);}
    const summary = document.createElement("p"); summary.textContent = `${plan.entries.length} item(s), ${humanBytes(plan.total_bytes)}. This preview expires in five minutes.`;
    $("purge-entries").append(summary); $("purge-confirm").value = ""; $("purge").disabled = true; $("purge-preview").hidden = false;
  } catch (error) {notify(error.message, true);}
});
$("purge-confirm").addEventListener("input", () => $("purge").disabled = $("purge-confirm").value !== "PURGE");
$("purge").addEventListener("click", async () => {
  if (!state.purgePlan) return;
  try {await api("/api/archive/purge", {plan_id: state.purgePlan.plan_id, confirmation: $("purge-confirm").value}); notify("The reviewed Trash items were permanently removed."); await refreshAssets();}
  catch (error) {notify(error.message, true);}
});
$("list-models").addEventListener("click", async () => {
  $("list-models").disabled = true;
  const result = $("model-inventory");
  result.textContent = "Checking the configured endpoint…";
  try {
    const {model_ids, configured_model_listed} = await api("/api/llm/models");
    result.textContent = `${configured_model_listed ? "Configured model listed." : "Configured model not listed."} ` +
      `Reported models: ${model_ids.join(", ") || "none"}. Listing is not qualification. No model was changed.`;
  } catch (error) { result.textContent = error.message; }
  finally { $("list-models").disabled = false; }
});
function showCapabilities() {
  const llm = state.status.llm;
  $("llm-identity").textContent = `${llm.configured_model || "No model configured"} · ${llm.roles.join(", ")}. Production qualification: ${llm.qualification}. No automatic fallback.`;
  const names = {chat_configured: "Conversation endpoint configured", tts_configured: "Speech endpoint configured",
    stt_configured: "Recognition endpoint configured", audio_tools: "Audio conversion tools installed",
    streaming_pcm_playback: "Streaming audio playback", streaming_llm_segments: "Incremental speech (strict-schema LLM configured)",
    automatic_turn_detection: "Hands-free voice activity detection",
    full_duplex: "Continuous full-duplex conversation", voice_cloning: "Voice cloning", automatic_cleanup: "Automatic archive removal", permanent_removal: "Reviewed permanent removal"};
  $("capabilities").replaceChildren();
  for (const [key, label] of Object.entries(names)) {
    const row = document.createElement("div"); row.className = "status-row";
    const name = document.createElement("span"), value = document.createElement("span"); name.textContent = label; value.className = "status-value";
    value.textContent = state.status.capabilities[key] ? "Yes" : key === "streaming_llm_segments" ? "Requires strict JSON Schema" : key.endsWith("configured") ? "Not configured" : key === "automatic_cleanup" ? "Off by design" : "Not in this foundation";
    row.append(name, value); $("capabilities").append(row);
  }
}
