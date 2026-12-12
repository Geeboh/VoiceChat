"""Firefox acceptance for the user-controlled local spatial scene mixer."""
from __future__ import annotations

import argparse
import io
import json
import math
import tempfile
import wave
from pathlib import Path

from playwright.sync_api import sync_playwright
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading

STATIC = Path(__file__).resolve().parents[1] / "src" / "voicechat" / "static"
SCRIPT = STATIC / "scene-mixer.js"


class PanelHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/":
            body = b'<!doctype html><html><body><main id="mixer"></main><script src="/scene-mixer.js"></script></body></html>'
            content_type = "text/html; charset=utf-8"
        elif self.path == "/scene-mixer.js":
            body = SCRIPT.read_bytes()
            content_type = "text/javascript; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return

def fixture_wav() -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(48000)
        frames = [int(math.sin(i * 2 * math.pi * 440 / 48000) * 6000) for i in range(4800)]
        stream.writeframes(b"".join(sample.to_bytes(2, "little", signed=True) for sample in frames))
    return output.getvalue()


def run(diagnostics_dir: Path) -> dict:
    diagnostics_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    report = {"browser": "firefox", "checks": {}, "page_errors": []}
    server = ThreadingHTTPServer(("127.0.0.1", 0), PanelHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with sync_playwright() as playwright:
        browser = playwright.firefox.launch(headless=True)
        page = browser.new_page()
        page.on("pageerror", lambda error: report["page_errors"].append(str(error)))
        page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded", timeout=10000)
        page.wait_for_function("window.SceneMixer !== undefined")
        page.evaluate("""() => {
          const originalFactory = AudioContext.prototype.createDynamicsCompressor;
          AudioContext.prototype.createDynamicsCompressor = function() {
            const context = this;
            const compressor = originalFactory.call(context);
            const connect = compressor.connect.bind(compressor);
            compressor.connect = (destination, ...args) => {
              if (destination !== context.destination) return connect(destination, ...args);
              const splitter = context.createChannelSplitter(2);
              connect(splitter);
              const left = context.createAnalyser();
              const right = context.createAnalyser();
              left.fftSize = right.fftSize = 32768;
              left.smoothingTimeConstant = right.smoothingTimeConstant = 0;
              splitter.connect(left, 0);
              splitter.connect(right, 1);
              const merger = context.createChannelMerger(2);
              left.connect(merger, 0, 0);
              right.connect(merger, 0, 1);
              merger.connect(destination);
              window.patternAnalyzers = {left, right, context, sampleRate: context.sampleRate};
              return destination;
            };
            return compressor;
          };
        }""")

        offline = page.evaluate("""async () => {
          const listener = {x: 0, y: 0, z: 0, yaw: 0};
          const left = window.SceneMixer.stereoPan({x: -2, y: 0, z: -1}, listener);
          const right = window.SceneMixer.stereoPan({x: 2, y: 0, z: -1}, listener);
          const nearGain = window.SceneMixer.distanceGain(1);
          const farGain = window.SceneMixer.distanceGain(2);
          async function render(pan, gain) {
            const ctx = new OfflineAudioContext(2, 512, 48000);
            const buffer = ctx.createBuffer(1, 512, 48000);
            buffer.getChannelData(0).fill(0.25);
            const source = ctx.createBufferSource();
            const panner = ctx.createStereoPanner();
            const level = ctx.createGain();
            panner.pan.value = pan;
            level.gain.value = gain;
            source.buffer = buffer;
            source.connect(panner); panner.connect(level); level.connect(ctx.destination);
            source.start();
            const rendered = await ctx.startRendering();
            return [rendered.getChannelData(0)[100], rendered.getChannelData(1)[100]];
          }
          return {left, right, nearGain, farGain,
            leftSamples: await render(left, nearGain), rightSamples: await render(right, nearGain),
            nearSamples: await render(0, nearGain), farSamples: await render(0, farGain)};
        }""")
        assert offline["left"] < 0 < offline["right"], offline
        assert offline["leftSamples"][0] > offline["leftSamples"][1], offline
        assert offline["rightSamples"][1] > offline["rightSamples"][0], offline
        assert max(abs(value) for value in offline["nearSamples"]) > 0, offline
        assert max(abs(value) for value in offline["farSamples"]) < max(abs(value) for value in offline["nearSamples"]), offline
        report["checks"]["offline_stereo_samples"] = offline
        page.evaluate("""() => {
          window.mixer = window.SceneMixer.mount({
            root: document.querySelector('#mixer'), fetchAudio: async () => new ArrayBuffer(0)
          });
        }""")
        limits = page.evaluate("window.SceneMixer.limits")
        assert limits["minPatternHz"] == 80 and limits["maxPatternHz"] == 800, limits
        assert limits["maxBeatHz"] == 20 and limits["maxPatternSeconds"] == 30, limits
        assert limits["maxPatternGain"] == 0.08 and limits["maxSceneSeconds"] == 60, limits
        pattern_ranges = page.evaluate("""() => [...document.querySelector('.scene-mixer fieldset').querySelectorAll('input[type=range]')]
          .map(({min, max, value}) => ({min, max, value}))""")
        assert pattern_ranges == [
            {"min": "80", "max": "800", "value": "220"},
            {"min": "1", "max": "20", "value": "6"},
            {"min": "1", "max": "30", "value": "10"},
            {"min": "0.01", "max": "0.08", "value": "0.04"},
        ], pattern_ranges
        assert page.get_by_label("I choose to play this tone pattern").is_checked() is False
        assert page.get_by_role("button", name="Play tone pattern").is_disabled()
        assert "require headphones" in page.locator(".scene-mixer").inner_text()
        report["checks"]["pattern_bounds_and_opt_in"] = limits

        def capture_pattern(kind: str, expected: dict[str, dict[str, int]]) -> dict[str, dict[str, dict[str, float]]]:
            page.get_by_label("Pattern type").select_option(kind)
            page.get_by_label("I choose to play this tone pattern").check()
            page.get_by_role("button", name="Play tone pattern").click()
            page.get_by_role("button", name=f"Stop {'Binaural beats' if kind == 'binaural' else 'Monaural beats' if kind == 'monaural' else 'Amplitude pulse'}").wait_for(timeout=5000)
            measured = page.evaluate("""async ({expected}) => {
              const clock = window.patternAnalyzers.context;
              const start = clock.currentTime, deadline = performance.now() + 8000;
              while (clock.currentTime - start < 1 && performance.now() < deadline)
                await new Promise(resolve => setTimeout(resolve, 50));
              if (clock.currentTime - start < 1)
                throw new Error(`Audio clock stalled at ${clock.currentTime}, state ${clock.state}`);
              const {left, right, sampleRate} = window.patternAnalyzers;
              function peak(analyser, target) {
                const bins = new Float32Array(analyser.frequencyBinCount);
                analyser.getFloatFrequencyData(bins);
                const bin = Math.round(target * analyser.fftSize / sampleRate);
                return {hz: bin * sampleRate / analyser.fftSize, db: bins[bin]};
              }
              return Object.fromEntries(Object.entries(expected).map(([channel, targets]) =>
                [channel, Object.fromEntries(Object.entries(targets).map(([name, hz]) =>
                  [name, peak(channel === 'left' ? left : right, hz)]))]));
            }""", {"expected": expected})
            page.get_by_role("button", name="Stop All").click()
            assert page.get_by_role("button", name="Stop All").is_disabled()
            page.get_by_label("I choose to play this tone pattern").uncheck()
            assert page.locator(".scene-mixer fieldset").count() == 2
            return measured

        binaural = capture_pattern("binaural", {"left": {"carrier": 220, "other": 226}, "right": {"carrier": 220, "other": 226}})
        assert binaural["left"]["carrier"]["db"] > -60 and binaural["right"]["other"]["db"] > -60, binaural
        assert binaural["left"]["other"]["db"] < -75 and binaural["right"]["carrier"]["db"] < -75, binaural
        report["checks"]["binaural_separate_channel_spectrum_db"] = binaural
        monaural = capture_pattern("monaural", {"left": {"carrier": 220, "other": 226}, "right": {"carrier": 220, "other": 226}})
        assert all(value["db"] > -60 for channel in monaural.values() for value in channel.values()), monaural
        report["checks"]["monaural_summed_channel_spectrum_db"] = monaural
        pulse = capture_pattern("pulse", {"left": {"carrier": 220, "sideband": 214}, "right": {"carrier": 220, "sideband": 214}})
        assert all(value["db"] > -65 for channel in pulse.values() for value in channel.values()), pulse
        report["checks"]["pulse_modulation_spectrum_db"] = pulse
        page.evaluate("""async () => {
          await window.mixer.destroy();
          document.querySelector('#mixer').replaceChildren();
        }""")

        audio = list(fixture_wav())
        catalog = [
            {"item_id": "fixture-tone", "name": "Fixture tone", "kind": "audio", "origin": "generated_audio", "authorized": True, "duration_seconds": 0.1},
            {"item_id": "private-reference", "name": "Private reference", "kind": "audio", "origin": "real_user_reference", "authorized": True, "duration_seconds": 0.1},
            {"item_id": "ungranted-tone", "name": "Unauthorized tone", "kind": "audio", "origin": "generated_audio", "authorized": False, "duration_seconds": 0.1},
            {"item_id": "../untrusted-url", "name": "Bad ID", "kind": "audio", "origin": "generated_audio", "authorized": True, "duration_seconds": 0.1},
        ]
        setup_result = page.evaluate("""({audio, catalog}) => {
          window.fetchCalls = [];
          window.activity = [];
          const bytes = Uint8Array.from(audio).buffer;
          window.mixer = window.SceneMixer.mount({
            root: document.querySelector('#mixer'), catalog,
            fetchAudio: async (id, {signal}) => {
              window.fetchCalls.push({id, aborted: signal.aborted});
              return bytes.slice(0);
            },
            onActivity: active => window.activity.push(active)
          });
        }""", {"audio": audio, "catalog": catalog})
        assert setup_result is None
        assert page.get_by_label("Audio library clip").locator("option").all_text_contents() == [
            "Choose a library clip", "Fixture tone"
        ]
        page.get_by_label("Audio library clip").select_option("fixture-tone")
        page.get_by_role("button", name="Add selected clip").click()
        page.get_by_role("button", name="Stop Fixture tone").wait_for(state="visible", timeout=5000)
        assert page.locator(".scene-mixer fieldset").count() == 3
        assert page.locator(".scene-mixer [role=status]").inner_text() == "Playing Fixture tone."
        assert page.evaluate("window.fetchCalls.map(call => call.id)") == ["fixture-tone"]
        assert page.evaluate("window.activity.includes(true)")
        stopped = page.evaluate("window.mixer.stopAll()")
        assert stopped == {"stopped": True, "pending": 0}, stopped
        assert page.locator(".scene-mixer fieldset").count() == 2
        assert page.evaluate("window.activity.at(-1)") is False
        report["checks"]["mounted_playback_and_stop"] = {"stop_ack": stopped, "fetch_ids": ["fixture-tone"]}
        page.get_by_role("button", name="Add selected clip").click()
        page.get_by_role("button", name="Stop Fixture tone").wait_for(state="visible", timeout=5000)
        page.evaluate("window.dispatchEvent(new Event('pagehide'))")
        assert page.locator(".scene-mixer fieldset").count() == 2
        report["checks"]["page_teardown_stop"] = True

        page.evaluate("""async ({catalog}) => {
          window.mixer.updateCatalog(catalog);
          await window.mixer.destroy();
          document.querySelector('#mixer').replaceChildren();
        }""", {"catalog": []})
        page.evaluate("""({audio, catalog}) => {
          const bytes = Uint8Array.from(audio).buffer;
          window.releaseFetch = null;
          window.fetchResolved = false;
          window.mixer = window.SceneMixer.mount({
            root: document.querySelector('#mixer'), catalog,
            fetchAudio: (id, {signal}) => new Promise(resolve => {
              window.releaseFetch = () => { window.fetchResolved = true; resolve(bytes.slice(0)); };
            })
          });
        }""", {"audio": audio, "catalog": [catalog[0]]})
        page.get_by_label("Audio library clip").select_option("fixture-tone")
        page.get_by_role("button", name="Add selected clip").click()
        page.wait_for_function("window.releaseFetch !== null")
        stopped = page.evaluate("window.mixer.stopAll()")
        assert stopped == {"stopped": True, "pending": 0}, stopped
        page.evaluate("window.releaseFetch()")
        page.wait_for_function("""() => window.fetchResolved &&
          ![...document.querySelectorAll('.scene-mixer button')].find(b => b.textContent === 'Add selected clip').disabled""")
        assert page.locator(".scene-mixer fieldset").count() == 2
        assert page.get_by_role("button", name="Stop All").is_disabled()
        report["checks"]["late_fetch_cancellation"] = stopped

        capabilities = page.evaluate("""async () => {
          const select = document.querySelector('[aria-label="Spatial mode"]');
          const AudioContextClass = window.AudioContext || window.webkitAudioContext;
          const context = new AudioContextClass();
          const panner = context.createPanner();
          let supported = false;
          try { panner.panningModel = 'HRTF'; supported = panner.panningModel === 'HRTF'; }
          catch (_) {}
          await context.close();
          return {supported, disabled: select.querySelector('option[value="HRTF"]').disabled};
        }""")
        assert capabilities["supported"] == (not capabilities["disabled"]), capabilities
        report["checks"]["hrtf_capability"] = capabilities
        page.evaluate("window.mixer.destroy()")
        browser.close()
    server.shutdown()
    server.server_close()

    (diagnostics_dir / "scene-mixer-browser.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--diagnostics-dir", type=Path,
                        default=Path(tempfile.mkdtemp(prefix="scene-mixer-", dir="/dev/shm")))
    args = parser.parse_args()
    try:
        report = run(args.diagnostics_dir)
    except Exception as error:
        args.diagnostics_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        (args.diagnostics_dir / "scene-mixer-browser.json").write_text(
            json.dumps({"status": "failed", "error": repr(error)}, indent=2), encoding="utf-8")
        raise
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
