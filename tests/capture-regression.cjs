// Deterministic callback checks. This is not a browser/microphone integration test.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {randomUUID} = require("node:crypto");
const elements = new Map(), permissions = [], stopped = [], recorders = [];
const devices = [
  {kind: "audioinput", deviceId: "mic-a", label: "Microphone A"},
  {kind: "audioinput", deviceId: "mic-b", label: "Microphone B"},
];
function element(id) {
  if (!elements.has(id)) {
    const node = {listeners: {}, disabled: false, textContent: "", value: "", children: [],
      classList: {toggle() {}, add() {}}, setAttribute() {}, prepend(child) {this.children.unshift(child);},
      replaceChildren(...children) {this.children = children;},
      addEventListener(name, callback) {this.listeners[name] = callback;}};
    if (id === "microphone") {
      node.replaceChildren = (...children) => {node.children = children;};
      node.append = child => node.children.push(child);
    }
    elements.set(id, node);
  }
  return elements.get(id);
}
class Recorder {
  static isTypeSupported() {return true;}
  constructor() {this.state = "inactive"; this.listeners = {}; recorders.push(this);}
  addEventListener(name, callback) {this.listeners[name] = callback;}
  start() {this.state = "recording";}
  stop() {this.state = "inactive"; stopped.push(this.listeners.stop);}
}
let failEnumeration = false;
const mediaDevices = {listeners: {},
  enumerateDevices: async () => {
    if (failEnumeration) throw new Error("fixture enumeration unavailable");
    return devices;
  },
  addEventListener(name, callback) {this.listeners[name] = callback;},
  getUserMedia: constraints => new Promise((resolve, reject) => permissions.push({constraints, resolve, reject}))};
const sandbox = {document: {getElementById: element, createElement: () => element(Symbol()),
  querySelectorAll: () => [], listeners: {}, addEventListener(name, listener) {this.listeners[name] = listener;}},
  navigator: {mediaDevices},
  window: {isSecureContext: true, listeners: {}, addEventListener(name, listener) {this.listeners[name] = listener;}},
  MediaRecorder: Recorder, AbortController, DOMException,
  crypto: {randomUUID}, setTimeout: () => 1, clearTimeout() {}, setInterval: () => 1, clearInterval() {},
  fetch: async () => ({ok: true, json: async () => ({})}), console};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(__dirname, "../src/voicechat/static/device-choice.js"), "utf8"), sandbox);
vm.runInContext(fs.readFileSync(path.join(__dirname, "../src/voicechat/static/reference-inspection.js"), "utf8"), sandbox);
vm.runInContext(fs.readFileSync(path.join(__dirname, "../src/voicechat/static/continuous-turn.js"), "utf8"), sandbox);
vm.runInContext(fs.readFileSync(path.join(__dirname, "../src/voicechat/static/app.js"), "utf8"), sandbox);
vm.runInContext("state.status = {max_audio_seconds: 300, max_upload_bytes: 1000000}", sandbox);
const evaluate = source => vm.runInContext(source, sandbox);
function stream() {const track = {stopped: 0, stop() {this.stopped++;}}; return {track, getTracks: () => [track]};}
async function flushStops() {for (const callback of stopped.splice(0)) await callback();}

(async () => {
  // A delayed permission grant after Stop must close the new track immediately.
  const first = element("record").listeners.click();
  evaluate("stopCurrent()");
  const late = stream(); permissions.shift().resolve(late); await first;
  assert.equal(recorders.length, 0);
  assert.ok(late.track.stopped > 0);
  assert.equal(evaluate("state.recorder"), null);

  for (const interrupt of [
    () => sandbox.window.listeners.offline(),
    () => sandbox.window.listeners.pagehide(),
    () => {sandbox.document.hidden = true; sandbox.document.listeners.visibilitychange();},
  ]) {
    const waiting = element("record").listeners.click();
    interrupt();
    const obsolete = stream();
    permissions.shift().resolve(obsolete);
    await waiting;
    sandbox.document.hidden = false; sandbox.document.listeners.visibilitychange();
    assert.ok(obsolete.track.stopped > 0);
    assert.equal(recorders.length, 0, "returning to a tab must not restart an interrupted microphone request");
    assert.equal(permissions.length, 0);
    assert.equal(evaluate("state.recorder"), null);
  }

  // A recording's queued stop callback must not disable a newer run's Stop.
  const second = element("record").listeners.click();
  const active = stream(); permissions.shift().resolve(active); await second;
  assert.equal(evaluate("state.recorder.automatic"), false, "push-to-talk keeps explicit manual completion");
  const run = evaluate("startRun()");
  assert.equal(element("stop").disabled, false);
  await flushStops();
  assert.equal(element("stop").disabled, false);
  assert.equal(evaluate("state.current"), run);
  evaluate("stopCurrent()");

  // Clicking Record twice during a permission prompt cancels the first request.
  const third = element("record").listeners.click();
  await element("record").listeners.click();
  assert.equal(permissions.length, 1);
  const double = stream(); permissions.shift().resolve(double); await third;
  assert.ok(double.track.stopped > 0);
  assert.equal(evaluate("state.recorder"), null);

  // An older rejected prompt must not clear a newer capture's state.
  const oldRequest = element("record").listeners.click();
  evaluate("stopCurrent()");
  const newRequest = element("record").listeners.click();
  const current = evaluate("state.recorder");
  permissions.shift().reject(new Error("old permission denied")); await oldRequest;
  assert.equal(evaluate("state.recorder"), current);
  const newest = stream(); permissions.shift().resolve(newest); await newRequest;
  evaluate("stopCurrent()"); await flushStops();
  assert.ok(newest.track.stopped > 0);
  await evaluate("deviceChoice.refresh()");
  const microphone = element("microphone");
  assert.deepEqual(microphone.children.map(option => option.value), ["", "mic-a", "mic-b"]);
  microphone.value = "mic-a"; microphone.listeners.change();
  assert.match(element("microphone-status").textContent, /Microphone selected: Microphone A/);
  assert.equal(JSON.parse(JSON.stringify(evaluate("deviceChoice.constraints()"))).audio.deviceId.exact, "mic-a");
  failEnumeration = true;
  mediaDevices.listeners.devicechange();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(microphone.value, "mic-a");
  assert.match(element("microphone-status").textContent, /Current selection is unchanged/);
  failEnumeration = false;

  // Switching microphones cancels and releases the active capture before stale chunks can be retained.
  const switching = element("record").listeners.click();
  const switchRequest = permissions.shift();
  assert.equal(switchRequest.constraints.audio.deviceId.exact, "mic-a");
  const switchedStream = stream(); switchRequest.resolve(switchedStream); await switching;
  const switchedCapture = evaluate("state.recorder"), switchedRecorder = recorders.at(-1);
  assert.equal(permissions.length, 0);
  assert.equal(JSON.parse(JSON.stringify(evaluate("deviceChoice.constraints()"))).audio.deviceId.exact, "mic-a");
  microphone.value = "mic-b"; microphone.listeners.change();
  assert.equal(evaluate("state.recorder"), null);
  assert.ok(switchedStream.track.stopped > 0);
  switchedRecorder.listeners.dataavailable({data: {size: 7}});
  assert.equal(switchedCapture.bytes, 0, "device change discards queued recorder data");
  await flushStops();

  // Removing the chosen input explains the fallback and restores the system default for a manual turn.
  devices.splice(0, devices.length, {kind: "audioinput", deviceId: "mic-a", label: "Microphone A"});
  await evaluate("deviceChoice.refresh()");
  assert.equal(microphone.value, "");
  assert.match(element("microphone-status").textContent, /Selected microphone was removed/);
  assert.equal(JSON.parse(JSON.stringify(evaluate("deviceChoice.constraints()"))).audio.deviceId, undefined);
  const fallbackTurn = element("record").listeners.click();
  const fallbackRequest = permissions.shift();
  assert.equal(fallbackRequest.constraints.audio.deviceId, undefined);
  const fallbackStream = stream(); fallbackRequest.resolve(fallbackStream); await fallbackTurn;
  assert.equal(permissions.length, 0);
  assert.equal(JSON.parse(JSON.stringify(evaluate("deviceChoice.constraints()"))).audio.deviceId, undefined);
  evaluate("stopCurrent()"); await flushStops();
  assert.ok(fallbackStream.track.stopped > 0);
  const vad = evaluate("state.vadFixture = {heardSpeech: false, lastVoiceAt: 0, pauseMs: 1600}");
  assert.equal(evaluate("updateVoiceActivity(state.vadFixture, 0, 0)"), false, "leading silence must not end a turn");
  assert.equal(evaluate("updateVoiceActivity(state.vadFixture, 0.04, 1000)"), false);
  assert.equal(evaluate("updateVoiceActivity(state.vadFixture, 0, 2500)"), false, "short pause stays within tolerance");
  assert.equal(evaluate("updateVoiceActivity(state.vadFixture, 0.04, 2700)"), false, "new speech resets the silence clock");
  assert.equal(evaluate("updateVoiceActivity(state.vadFixture, 0, 4299)"), false);
  assert.equal(evaluate("updateVoiceActivity(state.vadFixture, 0, 4300)"), true, "configured silence completes the turn");
  assert.equal(vad.automatic, undefined);
  const paragraph = {textContent: "First sentence."}, role = {textContent: "Assistant · playback incomplete"};
  const interrupted = {classList: {remove(name) {if (name === "interrupted") this.wasRemoved = true;}},
    querySelector(selector) {return selector === "p" ? paragraph : role;}};
  sandbox.streamFixtureRun = {turn: interrupted, historyEntry: {role: "assistant", content: "First sentence."},
    audioParts: [new Uint8Array([1, 2])], audioBytes: 2, finished: false};
  evaluate("state.history = []; state.lastAudio = null; state.status.voice = 'voice-1'");
  element("save-audio").disabled = true;
  assert.equal(evaluate("state.history.length"), 0, "provisional turn is not committed to history");
  assert.equal(evaluate("state.lastAudio"), null, "provisional PCM is not saveable");
  evaluate("finishStreamedTurn(streamFixtureRun, {spoken_text: 'First sentence.', delivery: {instruction: 'calm'}})");
  assert.equal(evaluate("state.history[0].content"), "First sentence.");
  assert.equal(evaluate("state.lastAudio.bytes"), 2);
  assert.equal(evaluate("state.lastAudio.parts.length"), 1);
  assert.equal(element("save-audio").disabled, false);
  assert.equal(evaluate("streamFixtureRun.finished"), true);
  assert.equal(interrupted.classList.wasRemoved, true);
  assert.equal(role.textContent, "Assistant");
  console.log("Microphone callback and voice-activity regressions passed (no real microphone used).");

})().catch(error => {console.error(error); process.exitCode = 1;});
