"use strict";
const $ = id => document.getElementById(id);
const state = {token: "", status: null, history: [], current: null, context: null,
  lastAudio: null, recorder: null, selectedTrash: new Set(), purgePlan: null, urls: new Set()};
let noticeTimer;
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
    throw new Error(data.error || `Request failed (${response.status})`);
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
  $("record").textContent = "Record a message";
  $("record").setAttribute("aria-pressed", "false");
  $("record-status").textContent = "";
}
function cancelRun(run, reason = "cancelled") {
  if (!run || state.current !== run) return false;
  run.cancelled = true;
  run.controller.abort(reason);
  for (const node of run.nodes) { try { node.stop(); } catch (_) {} }
  run.nodes.clear();
  markInterrupted(run);
  if (!run.cancelSent) {
    run.cancelSent = true;
    api("/api/cancel", {generation_id: run.id}).catch(() => {});
  }
  state.current = null;
  $("stop").disabled = !state.recorder;
  setPlayback("Stopped");
  return true;
}
function stopCurrent() {
  cancelRun(state.current);
  if (state.recorder) {
    const capture = state.recorder;
    capture.cancelled = true;
    state.recorder = null;
    if (capture.recorder && capture.recorder.state !== "inactive") capture.recorder.stop();
    capture.stream?.getTracks().forEach(track => track.stop());
    resetRecordingControls();
  }
  $("stop").disabled = true;
  setPlayback("Stopped");
}
function startRun() {
  stopCurrent();
  const run = {id: crypto.randomUUID(), controller: new AbortController(), nodes: new Set(), cancelled: false, finished: false, cancelSent: false};
  state.current = run;
  $("stop").disabled = false;
  return run;
}
function finishRun(run) {
  if (state.current === run) {
    state.current = null;
    $("stop").disabled = !state.recorder;
  }
}
function failedRun(run, error) {
  for (const node of run.nodes) { try { node.stop(); } catch (_) {} }
  run.nodes.clear();
  markInterrupted(run);
  if (error.name !== "AbortError" && !run.cancelled) {
    notify(error.message, true);
    setPlayback("Could not complete audio");
  }
}
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const codePointLength = value => {
  let length = 0;
  for (const _ of value) length++;
  return length;
};

async function processChatTurn(message, run) {
  await context(); guard(run);
  const history = state.history.slice(-20).map(item => ({role: item.role, content: item.content.slice(0, 4000)}));
  addTurn("user", message); state.history.push({role: "user", content: message});
  setPlayback("Thinking about the reply and its delivery…");
  if (state.status.capabilities.streaming_llm_segments) {
    await processStreamingChatTurn(message, history, run);
    return;
  }
  const reply = await api("/api/chat", {message, history, generation_id: run.id}, run.controller.signal);
  guard(run);
  run.spokenText = reply.spoken_text;
  run.turn = addTurn("assistant", reply.spoken_text, reply.delivery);
  run.historyEntry = {role: "assistant", content: reply.spoken_text}; state.history.push(run.historyEntry);
  await speak(run, reply.spoken_text, reply.delivery, state.status.voice);
}

async function processStreamingChatTurn(message, history, run) {
  const response = await checked(await fetch("/api/chat/segments", {method: "POST",
    headers: headers({"Content-Type": "application/json"}),
    body: JSON.stringify({message, history, generation_id: run.id}), signal: run.controller.signal}));
  const reader = response.body.getReader(), decoder = new TextDecoder("utf-8", {fatal: true}), encoder = new TextEncoder();
  const recording = {parts: [], bytes: 0, words: "", direction: "", voice: state.status.voice};
  let pending = "", received = 0, segmentCount = 0, spokenTotal = 0, complete = false;
  const deliveryNotes = [];
  state.lastAudio = null;
  $("save-audio").disabled = true;

  const consume = async line => {
    if (!line) return;
    if (encoder.encode(line).length > 32768) throw new Error("The reply stream exceeded its record limit");
    const record = JSON.parse(line);
    if (!record || typeof record !== "object" || Array.isArray(record)) {
      throw new Error("The reply stream contained an invalid record");
    }
    if (record.type === "error") throw new Error(record.message || "The reply stream failed");
    if (record.type === "done") {
      if (!segmentCount) throw new Error("The reply stream contained no speech segments");
      complete = true;
      return;
    }
    if (record.type !== "segment" || typeof record.spoken_text !== "string" ||
        typeof record.delivery !== "string") {
      throw new Error("The reply stream contained an invalid speech segment");
    }
    const spokenLength = codePointLength(record.spoken_text.trim());
    if (!record.spoken_text.trim() || spokenLength > 4000 ||
        !record.delivery.trim() || codePointLength(record.delivery.trim()) > 1000) {
      throw new Error("The reply stream contained an invalid speech segment");
    }
    segmentCount++;
    spokenTotal += spokenLength;
    if (segmentCount > 32 || spokenTotal > 4000) throw new Error("The reply stream exceeded its segment limit");
    run.spokenText = run.spokenText ? run.spokenText + " " + record.spoken_text : record.spoken_text;
    deliveryNotes.push(record.delivery);
    if (!run.turn) {
      run.turn = addTurn("assistant", run.spokenText, record.delivery);
      run.historyEntry = {role: "assistant", content: run.spokenText};
      state.history.push(run.historyEntry);
    } else {
      run.turn.querySelector("p").textContent = run.spokenText;
      run.turn.querySelector("details p").textContent = deliveryNotes.join(" ");
      run.historyEntry.content = run.spokenText;
    }
    await speak(run, record.spoken_text, record.delivery, state.status.voice, recording);
  };

  try {
    while (!complete) {
      const {value, done} = await reader.read();
      guard(run);
      if (value) {
        received += value.length;
        if (received > 32 * 8193 + 32768) throw new Error("The reply stream exceeded its size limit");
        pending += decoder.decode(value, {stream: true});
      }
      if (done) pending += decoder.decode();
      let newline;
      while ((newline = pending.indexOf("\n")) !== -1 && !complete) {
        const line = pending.slice(0, newline).replace(/\r$/, "");
        pending = pending.slice(newline + 1);
        await consume(line);
        guard(run);
      }
      if (done) {
        if (pending.trim()) await consume(pending);
        if (!complete) throw new Error("The reply stream ended before completion");
      }
    }
    if (pending.trim()) throw new Error("The reply stream contained data after completion");
    run.finished = true;
    state.lastAudio = recording;
    $("save-audio").disabled = false;
    setPlayback("Ready to listen");
  } catch (error) {
    await reader.cancel().catch(() => {});
    throw error;
  } finally {
    reader.releaseLock();
  }
}

async function handleContinuousTurn(blob, signal) {
  if (!state.status?.capabilities.stt_configured) throw new Error("Configure local speech recognition to record.");
  const run = startRun();
  const cancel = () => cancelRun(run, "continuous-turn-aborted");
  signal.addEventListener("abort", cancel, {once: true});
  try {
    const response = await checked(await fetch("/api/transcribe", {method: "POST", signal: run.controller.signal,
      headers: headers({"Content-Type": "audio/wav", "X-Filename": "continuous-turn.wav", "X-Generation-ID": run.id}), body: blob}));
    const result = await response.json(); guard(run);
    if (typeof result.text !== "string" || !result.text.trim()) throw new Error("No speech was recognized. Try again or type your message.");
    await processChatTurn(result.text.trim(), run);
  } catch (error) {
    failedRun(run, error);
    throw error;
  } finally {
    signal.removeEventListener("abort", cancel);
    finishRun(run);
  }
}

async function playPcm(run, audio, response, words, direction, voice, recording, started) {
  guard(run);
  if (response.headers.get("X-Sample-Format") !== "s16le" || response.headers.get("X-Sample-Rate") !== "24000") {
    throw new Error("The server returned an unexpected PCM format");
  }
  const reader = response.body.getReader();
  let nextTime = audio.currentTime + 0.08, pending = new Uint8Array(0), first = true, bytes = 0;
  const parts = [];
  try {
    while (true) {
      guard(run);
      while (nextTime - audio.currentTime > 2) { guard(run); await delay(50); }
      const {value, done} = await reader.read();
      guard(run);
      if (done) break;
      if (!value.length) continue;
      bytes += value.length;
      if (bytes > state.status.max_audio_seconds * 24000 * 2 ||
          (recording && recording.bytes + bytes > state.status.max_audio_seconds * 24000 * 2)) {
        throw new Error("Audio exceeded the configured length limit");
      }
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
    if (recording) {
      for (const part of parts) recording.parts.push(part);
      recording.bytes += bytes;
      recording.words += (recording.words ? " " : "") + words;
      recording.direction += (recording.direction ? " " : "") + direction;
    } else {
      run.finished = true;
      state.lastAudio = {parts, bytes, words, direction, voice};
      $("save-audio").disabled = false;
      setPlayback("Ready to listen");
    }
  } catch (error) {
    await reader.cancel().catch(() => {});
    throw error;
  }
}

async function speak(run, words, direction, voice, recording = null) {
  guard(run);
  if (!recording) state.lastAudio = null;
  $("save-audio").disabled = true;
  const audio = await context();
  guard(run);
  setPlayback("Preparing speech…");
  const started = performance.now();
  const response = await checked(await fetch("/api/speak", {method: "POST", headers: headers({"Content-Type": "application/json"}),
    body: JSON.stringify({generation_id: run.id, spoken_text: words, delivery: direction, voice}), signal: run.controller.signal}));
  await playPcm(run, audio, response, words, direction, voice, recording, started);
}

async function speakClone(words, voice, language) {
  const run = startRun();
  try {
    state.lastAudio = null;
    $("save-audio").disabled = true;
    const audio = await context();
    guard(run);
    setPlayback("Preparing cloned speech…");
    const started = performance.now();
    const response = await checked(await fetch("/api/clone-studio/speak", {method: "POST",
      headers: headers({"Content-Type": "application/json"}),
      body: JSON.stringify({generation_id: run.id, text: words, voice, language}),
      signal: run.controller.signal}));
    await playPcm(run, audio, response, words, "", voice, null, started);
  } catch (error) {
    if (error.name !== "AbortError" && !run.cancelled) setPlayback("Could not complete audio");
    throw error;
  } finally {
    finishRun(run);
  }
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
    $("token").value = ""; $("login").hidden = true; $("workspace").hidden = false;
    $("connection-status").textContent = "Connected to your local workspace";
    $("voice").value = state.status.voice; $("version").textContent = state.status.version;
    $("record").disabled = !state.status.capabilities.stt_configured || !window.isSecureContext;
    $("record-status").textContent = !window.isSecureContext ? "Microphone needs a trusted HTTPS connection." : !state.status.capabilities.stt_configured ? "Configure local speech recognition to record." : "";
    const handsFree = $("hands-free"), reason = $("hands-free-reason");
    handsFree.hidden = false; reason.hidden = false;
    if (!window.isSecureContext) reason.textContent = "Microphone needs a trusted HTTPS connection.";
    else if (!state.status.capabilities.stt_configured) reason.textContent = "Configure local speech recognition to record.";
    else {
      reason.hidden = true;
      window.mountContinuousTurn({root: $("continuous-turn"), onTurn: handleContinuousTurn,
        onState: (next, detail) => { $("continuous-status").textContent = detail instanceof Error ? `${next}: ${detail.message}` : typeof detail === "string" ? `${next}: ${detail}` : next; }});
    }
    showCapabilities();
    state.cloneStudio = window.mountCloneStudio($("clone-studio"), {api, notify, speak: speakClone,
      uploadReference: file => uploadAudio(file, file.name, "reference", true)});
    if (!state.status.capabilities.chat_configured) notify("Add your local LLM base URL and model ID to the server configuration. Voice auditions can be tried separately.");
  } catch (error) {state.token = ""; notify(error.message, true);}
});

document.querySelectorAll(".tab").forEach(button => button.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach(item => item.classList.toggle("selected", item === button));
  document.querySelectorAll(".panel").forEach(panel => panel.hidden = panel.id !== button.dataset.panel);
  if (button.dataset.panel === "library") refreshAssets();
  if (button.dataset.panel === "cloning") state.cloneStudio?.refresh();
}));

$("chat-form").addEventListener("submit", async event => {
  event.preventDefault(); const message = $("message").value.trim(); if (!message) return;
  const run = startRun();
  $("message").value = "";
  try {await processChatTurn(message, run);}
  catch (error) {failedRun(run, error);} finally {finishRun(run);}
});

$("audition-form").addEventListener("submit", async event => {
  event.preventDefault(); const run = startRun();
  try {await context(); await speak(run, $("audition-text").value.trim(), $("delivery").value.trim(), $("voice").value.trim());}
  catch (error) {failedRun(run, error);} finally {finishRun(run);}
});
$("stop").addEventListener("click", stopCurrent);
$("new-chat").addEventListener("click", () => {stopCurrent(); state.history = []; $("transcript").replaceChildren(); notify("A new conversation is ready. The previous transcript was kept only in this tab.");});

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

$("record").addEventListener("click", async () => {
  if (state.recorder) {
    if (!state.recorder.recorder) stopCurrent();
    else if (state.recorder.recorder.state !== "inactive") state.recorder.recorder.stop();
    return;
  }
  stopCurrent();
  // Track permission requests too: Stop must invalidate a late permission grant.
  const capture = {recorder: null, stream: null, cancelled: false, chunks: [], bytes: 0};
  state.recorder = capture;
  $("record").textContent = "Cancel microphone request";
  $("record").setAttribute("aria-pressed", "true");
  $("record-status").textContent = "Waiting for microphone permission…";
  $("stop").disabled = false;
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true}});
    if (capture.cancelled || state.recorder !== capture) {stream.getTracks().forEach(track => track.stop()); return;}
    capture.stream = stream;
    const mime = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/webm"].find(type => MediaRecorder.isTypeSupported(type));
    if (!mime) throw new Error("This browser does not provide a supported microphone recording format");
    const recorder = new MediaRecorder(stream, {mimeType: mime});
    capture.recorder = recorder;
    const timeout = setTimeout(() => {if (recorder.state !== "inactive") recorder.stop();}, Math.min(state.status.max_audio_seconds, 300) * 1000);
    recorder.addEventListener("dataavailable", event => {
      if (event.data.size) {capture.chunks.push(event.data); capture.bytes += event.data.size;}
      if (capture.bytes > state.status.max_upload_bytes) {capture.cancelled = true; if (recorder.state !== "inactive") recorder.stop(); notify("Recording exceeded the upload limit.", true);}
    });
    recorder.addEventListener("stop", async () => {
      clearTimeout(timeout); stream.getTracks().forEach(track => track.stop());
      const isCurrent = state.recorder === capture;
      if (isCurrent) {
        state.recorder = null;
        resetRecordingControls();
        $("stop").disabled = !state.current;
      }
      if (capture.cancelled || !isCurrent || !capture.bytes) return;
      const run = startRun(); setPlayback("Transcribing locally…");
      try {
        const body = new Blob(capture.chunks, {type: mime});
        const response = await checked(await fetch("/api/transcribe", {method: "POST", signal: run.controller.signal,
          headers: headers({"Content-Type": "application/octet-stream", "X-Filename": mime.includes("ogg") ? "recording.ogg" : "recording.webm", "X-Generation-ID": run.id}), body}));
        const result = await response.json(); guard(run); $("message").value = result.text;
        setPlayback("Review your transcript, then send"); $("message").focus();
      } catch (error) {failedRun(run, error);} finally {finishRun(run);}
    });
    recorder.start(1000); $("record").textContent = "Finish recording"; $("record").setAttribute("aria-pressed", "true");
    $("record-status").textContent = "Recording locally…"; $("stop").disabled = false; setPlayback("Listening to your recording");
  } catch (error) {
    stream?.getTracks().forEach(track => track.stop());
    if (state.recorder === capture) {state.recorder = null; resetRecordingControls(); $("stop").disabled = !state.current;}
    if (!capture.cancelled) notify(error.message, true);
  }
});

function humanBytes(number) {return number >= 1024 * 1024 ? (number / 1024 / 1024).toFixed(1) + " MiB" : (number / 1024).toFixed(0) + " KiB";}
function button(label, action, className = "quiet") {const item = document.createElement("button"); item.type = "button"; item.className = className; item.textContent = label; item.addEventListener("click", async () => {try {await action();} catch (error) {notify(error.message, true);}}); return item;}
async function exportAsset(asset, format, playContainer = null) {
  const response = await checked(await fetch(`/api/assets/${asset.id}/export?format=${encodeURIComponent(format)}`, {headers: headers()}));
  const blob = await response.blob(), url = URL.createObjectURL(blob);
  if (playContainer) {
    state.urls.add(url); playContainer.querySelector("audio")?.remove();
    const audio = document.createElement("audio"); audio.controls = true; audio.src = url; playContainer.append(audio); await audio.play();
  } else {
    const anchor = document.createElement("a"); anchor.href = url;
    anchor.download = asset.id + "." + (format === "pack" ? "zip" : format === "native" ? asset.file.split(".").pop() : format);
    anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 2000);
  }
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
    select.addEventListener("change", () => select.checked ? state.selectedTrash.add(asset.id) : state.selectedTrash.delete(asset.id));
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
  card.append(toolbar); return card;
}
async function refreshAssets() {
  try {
    const result = await api("/api/assets");
    for (const url of state.urls) URL.revokeObjectURL(url); state.urls.clear(); state.selectedTrash.clear();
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
function showCapabilities() {
  const names = {chat_configured: "Conversation endpoint configured", tts_configured: "Speech endpoint configured",
    stt_configured: "Recognition endpoint configured", audio_tools: "Audio conversion tools installed",
    streaming_pcm_playback: "Streaming audio playback", streaming_llm_segments: "Incremental LLM speech segments",
    full_duplex: "Continuous full-duplex conversation", voice_cloning: "Voice cloning", automatic_cleanup: "Automatic archive removal"};
  $("capabilities").replaceChildren();
  for (const [key, label] of Object.entries(names)) {
    const row = document.createElement("div"); row.className = "status-row";
    const name = document.createElement("span"), value = document.createElement("span"); name.textContent = label; value.className = "status-value";
    value.textContent = state.status.capabilities[key] ? "Yes" : key.endsWith("configured") ? "Not configured" : key === "automatic_cleanup" ? "Off by design" : "Not in this foundation";
    row.append(name, value); $("capabilities").append(row);
  }
}
