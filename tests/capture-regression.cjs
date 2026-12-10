// Deterministic callback checks. This is not a browser/microphone integration test.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {randomUUID} = require("node:crypto");
const elements = new Map(), permissions = [], stopped = [], recorders = [];
function element(id) {
  if (!elements.has(id)) elements.set(id, {listeners: {}, disabled: false, textContent: "",
    classList: {toggle() {}, add() {}}, setAttribute() {},
    addEventListener(name, callback) {this.listeners[name] = callback;}});
  return elements.get(id);
}
class Recorder {
  static isTypeSupported() {return true;}
  constructor() {this.state = "inactive"; this.listeners = {}; recorders.push(this);}
  addEventListener(name, callback) {this.listeners[name] = callback;}
  start() {this.state = "recording";}
  stop() {this.state = "inactive"; stopped.push(this.listeners.stop);}
}
const sandbox = {document: {getElementById: element, querySelectorAll: () => []},
  navigator: {mediaDevices: {getUserMedia: () => new Promise((resolve, reject) => permissions.push({resolve, reject}))}},
  window: {isSecureContext: true}, MediaRecorder: Recorder, AbortController, DOMException,
  crypto: {randomUUID}, setTimeout: () => 1, clearTimeout() {}, setInterval: () => 1, clearInterval() {},
  fetch: async () => ({ok: true, json: async () => ({})}), console};
vm.createContext(sandbox);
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
