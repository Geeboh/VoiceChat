"""Real-browser M2 checks for generation, cancellation, PCM playback, and fallback."""
from __future__ import annotations

import argparse
import copy
import json
import math
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from voicechat.config import DEFAULTS
from voicechat.server import Application, Server
from playwright.sync_api import sync_playwright

ACCESS_TOKEN = "browser-test-token-" + "x" * 32
BACKEND_SECRET = "fixture-backend-secret-never-log"


class FixtureBackend(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), BackendHandler)
        self.events = {name: threading.Event() for name in
                       ("normal_generation_started", "release_generation", "normal_first_tts", "release_normal",
                        "stop_first_tts", "release_stop")}
        self.requests = []
        self.lock = threading.Lock()

    def record(self, item):
        with self.lock:
            self.requests.append(item)

    def seen(self, message, streaming, strict=None):
        with self.lock:
            return any(row.get("kind") == "llm" and row.get("message") == message and
                       row.get("stream") is streaming and (strict is None or row.get("strict") is strict)
                       for row in self.requests)


class BackendHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def read_json(self):
        return json.loads(self.rfile.read(int(self.headers["Content-Length"])))

    def send_json(self, value, status=200):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        backend = self.server
        request = self.read_json()
        if self.path == "/chat/completions":
            message = request["messages"][-1]["content"]
            strict = request.get("response_format", {}).get("json_schema", {}).get("strict") is True
            backend.record({"kind": "llm", "message": message, "stream": request["stream"], "strict": strict})
            if message == "redaction scenario":
                body = BACKEND_SECRET.encode()
                self.send_response(502)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
                return
            if request["stream"]:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Connection", "close")
                self.end_headers()
                if message == "normal scenario":
                    backend.events["normal_generation_started"].set()
                    backend.events["release_generation"].wait(5)
                schema = request["response_format"]["json_schema"]["schema"]
                if "segments" in schema["properties"]:
                    first, second, direction = (
                        ("A cancellable reply begins here.", "It should not finish before Stop is pressed.", "Measured and calm.")
                        if message == "stop scenario" else
                        ("First rendered sentence.", "Second rendered sentence.", "Calm and steady."))
                    self._sse('{"segments":[' + json.dumps({"spoken_text": first, "delivery": direction}) + ',')
                    started = backend.events["stop_first_tts" if message == "stop scenario" else "normal_first_tts"]
                    if not started.wait(5):
                        self._sse_done()
                        return
                    self._sse(json.dumps({"spoken_text": second, "delivery": direction}) + ']}')
                else:
                    if message == "stop scenario":
                        content = '{"spoken_text":"A cancellable reply begins here. It should not finish before Stop is pressed.","delivery":"Measured and calm."}'
                    else:
                        content = '{"spoken_text":"First rendered sentence. Second rendered sentence.","delivery":"Calm and steady."}'
                    self._sse(content)
                self._sse_done()
            else:
                content = json.dumps({"spoken_text": "Fallback reply is rendered.", "delivery": "Clear and warm."})
                self.send_json({"choices": [{"message": {"content": content}}]})
            return

        if self.path == "/v1/audio/speech":
            text = request["input"]
            backend.record({"kind": "tts", "text": text})
            if text.startswith("A cancellable reply"):
                backend.events["stop_first_tts"].set()
            if text.startswith("First rendered sentence"):
                backend.events["normal_first_tts"].set()
            pcm = b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * 440 * index / 24000)))
                            for index in range(4800))
            self.send_response(200)
            self.send_header("Content-Type", "audio/pcm")
            self.send_header("Content-Length", str(len(pcm)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(pcm[:2048])
            self.wfile.flush()
            if text.startswith("A cancellable reply"):
                backend.events["release_stop"].wait(5)
            elif text.startswith("First rendered sentence"):
                backend.events["release_normal"].wait(5)
            else:
                time.sleep(0.04)
            self.wfile.write(pcm[2048:])
            return
        self.send_json({"error": "not found"}, 404)

    def _sse(self, content):
        data = f"data: {json.dumps({'choices': [{'delta': {'content': content}}]})}\n\n".encode()
        self._write_chunk(data)

    def _sse_done(self):
        self._write_chunk(b"data: [DONE]\n\n")
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    def _write_chunk(self, data):
        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
        self.wfile.flush()

    def do_GET(self):
        if self.path == "/v1/audio/voices":
            self.send_json({"voices": [{"name": voice, "kind": "speaker"} for voice in ("fixture", "reader")]})
        elif self.path == "/models":
            self.send_json({"data": [{"id": "fixture-model"}, {"id": "other"}]})
        else:
            self.send_json({"error": "not found"}, 404)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def app_server(backend_port, strict, root, framed=False, *, clone_studio=None):
    config = copy.deepcopy(DEFAULTS)
    config.update({"listen_host": "127.0.0.1", "listen_port": free_port(),
                   "access_token": ACCESS_TOKEN, "state_dir": str(root / "state"),
                   "audio_dir": str(root / "audio")})
    config["llm"].update({"base_url": f"http://127.0.0.1:{backend_port}", "model": "fixture-model",
                         "timeout_seconds": 15, "json_response_format": strict,
                         "strict_json_schema": strict, "framed_segments": framed})
    config["tts"].update({"base_url": f"http://127.0.0.1:{backend_port}", "voice": "fixture",
                         "runtime_id": "fixture:1", "model_revision": "fixture-preset@1",
                         "timeout_seconds": 15})
    config["stt"]["base_url"] = f"http://127.0.0.1:{backend_port}"
    if clone_studio is not None:
        config["clone_studio"].update(clone_studio)
    app = Server((config["listen_host"], config["listen_port"]), Application(config))
    thread = threading.Thread(target=app.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return app, thread, f"http://127.0.0.1:{config['listen_port']}"


def login(page, url):
    page.goto(url, wait_until="domcontentloaded")
    page.get_by_label("Access token").fill(ACCESS_TOKEN)
    page.get_by_role("button", name="Open VoiceChat").click()
    page.locator("#workspace").wait_for(state="visible")


def submit_message(page, message):
    page.get_by_label("Your message").fill(message)
    page.get_by_role("button", name="Send & listen").click()


def assert_audio_rendered(page):
    page.get_by_text("Ready to listen", exact=True).wait_for(timeout=8000)
    evidence = page.evaluate("({audioState: state.context.state, audioTime: state.context.currentTime, bytes: state.lastAudio?.bytes || 0})")
    assert evidence["audioState"] == "running", evidence
    assert evidence["audioTime"] > 0, evidence
    assert evidence["bytes"] >= 9600, evidence
    return evidence


def wait_for_scheduled_audio(page, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if page.evaluate("Boolean(state.current && state.current.nodes.size > 0)"):
            return
        time.sleep(0.025)
    raise AssertionError("browser did not schedule fixture PCM")


def redact(text):
    return text.replace(ACCESS_TOKEN, "[ACCESS_TOKEN]").replace(BACKEND_SECRET, "[BACKEND_SECRET]")


def attach_error_capture(page, errors):
    page.on("pageerror", lambda error: errors.append({"kind": "pageerror", "name": type(error).__name__,
                                                       "message": redact(str(error))}))
    page.on("console", lambda message: errors.append({"kind": "console", "type": message.type,
                                                       "message": redact(message.text)})
            if message.type == "error" else None)
    page.on("requestfailed", lambda request: errors.append({"kind": "requestfailed", "method": request.method,
                                                            "error": redact(request.failure or "unknown")}))


def launch_browser(browser_type):
    options = {"headless": True, "timeout": 120000}
    if browser_type.name == "chromium":
        options["chromium_sandbox"] = True
    return browser_type.launch(**options)


def assert_redacted_errors(errors):
    assert all("[ACCESS_TOKEN]" not in json.dumps(error) and "[BACKEND_SECRET]" not in json.dumps(error)
               for error in errors), "browser diagnostics exposed a fixture secret"
    unexpected = [error for error in errors if error["kind"] != "requestfailed" or
                  "ABORT" not in error.get("error", "").upper()]
    assert not unexpected, unexpected


def run_browser(browser_type, backend, diagnostics, framed=False):
    errors = []
    report = {"browser_type": browser_type.name, "rendered": [], "heard_confirmed": False,
              "browser_errors": errors, "framed_segments": framed}
    for name in ("normal_generation_started", "release_generation", "normal_first_tts", "release_normal",
                 "stop_first_tts", "release_stop"):
        backend.events[name].clear()
    app = app_thread = None
    with tempfile.TemporaryDirectory(prefix="voicechat-browser-") as temporary:
        root = Path(temporary)
        app, app_thread, url = app_server(backend.server_port, True, root, framed)
        try:
            browser = launch_browser(browser_type)
            report["browser_version"] = browser.version
            page = browser.new_page()
            attach_error_capture(page, errors)
            page.add_init_script("""(() => {
              window.captureRequests = 0;
              navigator.mediaDevices.getUserMedia = () => {
                window.captureRequests++;
                return new Promise((resolve, reject) => {
                  window.denyLateCapture = () => reject(new DOMException('Permission denied', 'NotAllowedError'));
                });
              };
            })();""")
            login(page, url)
            page.get_by_role("button", name="Push to talk").click()
            page.get_by_text("Waiting for microphone permission…", exact=True).wait_for()
            page.context.set_offline(True)
            try:
                page.get_by_text("Connection lost. The turn stopped.", exact=False).wait_for(timeout=5000)
            finally:
                page.context.set_offline(False)
            page.evaluate("denyLateCapture()")
            assert page.locator("#record").get_attribute("aria-pressed") == "false"
            assert page.locator("#stop").is_disabled()
            assert page.evaluate("captureRequests") == 1
            report["reconnect"] = "pending simulated permission discarded; fresh user action required"

            submit_message(page, "normal scenario")
            if not backend.events["normal_generation_started"].wait(5):
                state = page.evaluate("() => ({playback: document.querySelector('#playback-state').textContent, notification: document.querySelector('#notification').textContent, current: Boolean(state.current), audioState: state.context?.state})")
                raise AssertionError(f"generation request did not reach fixture; UI={state}; errors={errors}")
            assert page.get_by_text("Thinking about the reply and its delivery…", exact=True).count() == 1
            assert page.locator("#transcript .turn.assistant").count() == 0, "reply rendered before delayed generation completed"
            backend.events["release_generation"].set()
            assert backend.events["normal_first_tts"].wait(5), "fixture did not receive streamed speech request"
            first_turn = page.locator("#transcript .turn.assistant").last
            first_turn.get_by_text("First rendered sentence.", exact=False).wait_for(timeout=5000)
            page.get_by_text("Speaking", exact=True).wait_for(timeout=5000)
            wait_for_scheduled_audio(page)
            assert not first_turn.get_by_text("Second rendered sentence.", exact=False).count(), \
                "second segment arrived before first PCM completed"
            backend.events["release_normal"].set()
            normal_audio = assert_audio_rendered(page)
            first_turn.get_by_text("Second rendered sentence.", exact=False).wait_for(timeout=5000)
            report["rendered"].append({"scenario": "streamed", "transcript": first_turn.inner_text(),
                                       "pcm_bytes": normal_audio["bytes"], "audio_context": normal_audio["audioState"],
                                       "audio_time_seconds": round(normal_audio["audioTime"], 3),
                                       "heard_confirmed": False})
            assert backend.seen("normal scenario", True, True), "streaming request omitted strict JSON schema"

            backend.events["normal_first_tts"].clear()
            backend.events["release_normal"].clear()
            submit_message(page, "stop scenario")
            assert backend.events["stop_first_tts"].wait(5), "fixture did not start cancellable speech"
            wait_for_scheduled_audio(page)
            interrupted = page.locator("#transcript .turn.assistant").filter(has_text="A cancellable reply begins here.")
            interrupted.get_by_text("A cancellable reply begins here.", exact=False).wait_for(timeout=3000)
            stop_at = time.monotonic()
            page.get_by_role("button", name="Stop audio & generation").click()
            backend.events["release_stop"].set()
            page.get_by_text("Stopped", exact=True).wait_for(timeout=3000)
            interrupted.get_by_text("Assistant · playback incomplete", exact=True).wait_for(timeout=3000)
            submit_message(page, "normal scenario")
            next_turn = page.locator("#transcript .turn.assistant").last
            next_turn.get_by_text("First rendered sentence.", exact=False).wait_for(timeout=5000)
            assert backend.events["normal_first_tts"].wait(5), "next request did not reach speech backend"
            backend.events["release_normal"].set()
            next_audio = assert_audio_rendered(page)
            interrupted.get_by_text("Assistant · playback incomplete", exact=True).wait_for(timeout=3000)
            report["rendered"].append({"scenario": "stop-and-next", "interrupted_transcript": interrupted.inner_text(),
                                       "next_transcript": next_turn.inner_text(),
                                       "next_request_seconds": round(time.monotonic() - stop_at, 3),
                                       "pcm_bytes": next_audio["bytes"], "heard_confirmed": False})

            submit_message(page, "redaction scenario")
            notification = page.locator("#notification")
            notification.filter(has_text="502").wait_for(state="visible", timeout=5000)
            assert "502" in notification.inner_text(), notification.inner_text()
            assert BACKEND_SECRET not in notification.inner_text()
            assert backend.seen("redaction scenario", True)
            report["redaction"] = {"notification": redact(notification.inner_text()), "fixture_secret_absent": True}
            assert_redacted_errors(errors)
            page.get_by_role("button", name="Voice Laboratory").click()
            page.get_by_role("button", name="Save completed audio").click()
            page.get_by_text("Saved the completed audio with its text and delivery notes.", exact=True).wait_for()
            page.get_by_role("button", name="Audio Library").click()
            asset = page.locator("#assets article")
            asset.get_by_role("combobox").select_option("pack")
            with page.expect_download() as download:
                asset.get_by_role("button", name="Download").click()
            pack = root / "exported.zip"
            download.value.save_as(pack)
            saved_title = asset.get_by_role("heading").inner_text()
            page.close()
        finally:
            if app:
                app.shutdown()
                app.server_close()
            if app_thread:
                app_thread.join(timeout=3)

        app, app_thread, fallback_url = app_server(backend.server_port, False, root / "fallback")
        try:
            print("phase=explicit-turn-fallback", flush=True)
            page = browser.new_page()
            attach_error_capture(page, errors)
            login(page, fallback_url)
            submit_message(page, "fallback scenario")
            fallback_turn = page.locator("#transcript .turn.assistant").last
            fallback_turn.get_by_text("Fallback reply is rendered.", exact=False).wait_for(timeout=5000)
            fallback_audio = assert_audio_rendered(page)
            assert backend.seen("fallback scenario", False), "fallback did not use explicit-turn chat"
            assert fallback_turn.get_by_text("Delivery note", exact=False).count() == 1
            report["rendered"].append({"scenario": "explicit-turn-fallback", "transcript": fallback_turn.inner_text(),
                                       "pcm_bytes": fallback_audio["bytes"], "heard_confirmed": False})
            page.get_by_role("button", name="Audio Library").click()
            page.get_by_label("Repository audio pack").set_input_files(pack)
            page.get_by_role("button", name="Import audio pack").click()
            page.get_by_text("Audio pack imported and verified.", exact=True).wait_for()
            page.locator("#assets").get_by_role("heading", name=saved_title, exact=True).wait_for()
            report["pack"] = "saved generated fixture audio, exported, imported into a separate library"
            with zipfile.ZipFile(pack) as archive:
                media = next(name for name in archive.namelist() if name.startswith("audio."))
                page.get_by_label("Audio file", exact=True).set_input_files({
                    "name": "reference-" + media, "mimeType": "application/octet-stream", "buffer": archive.read(media)})
            page.get_by_label("I have permission to use this voice", exact=False).check()
            page.get_by_role("button", name="Upload audio", exact=True).click()
            reference = page.locator("#assets article").filter(has=page.get_by_role("button", name="Inspect reference locally"))
            reference.get_by_role("button", name="Inspect reference locally").click()
            reference.get_by_text("24000 Hz", exact=False).wait_for()
            assert reference.get_by_role("button", name="Allow model inspection", exact=False).count() == 0
            report["reference"] = "local inspection measured fixture audio with model tools disabled"
            assert_redacted_errors(errors)
            browser.close()
        finally:
            if app:
                app.shutdown()
                app.server_close()
            if app_thread:
                app_thread.join(timeout=3)

    report["browser_errors"] = errors
    diagnostics.mkdir(parents=True, exist_ok=True)
    (diagnostics / f"{browser_type.name}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", choices=("chromium", "firefox", "both"), default="both")
    parser.add_argument("--diagnostics-dir", type=Path, required=True)
    parser.add_argument("--framed", action="store_true",
                        help="Withhold the rest of the model reply until synthesis of its first frame starts")
    args = parser.parse_args()
    args.diagnostics_dir.mkdir(parents=True, exist_ok=True)
    backend = FixtureBackend()
    thread = threading.Thread(target=backend.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    results = []
    try:
        with sync_playwright() as playwright:
            selected = (playwright.chromium, playwright.firefox) if args.browser == "both" \
                else (getattr(playwright, args.browser),)
            for browser_type in selected:
                results.append(run_browser(browser_type, backend, args.diagnostics_dir, args.framed))
    finally:
        backend.shutdown()
        backend.server_close()
        thread.join(timeout=3)
    print(json.dumps({"status": "passed", "results": results}, indent=2))


if __name__ == "__main__":
    main()
