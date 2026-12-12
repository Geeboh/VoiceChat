"""Firefox integration coverage for the real continuous VoiceChat UI."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import unittest

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src/voicechat/static"
TOKEN = "browser-fixture-token-" + "x" * 32


class AppHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, status, body, content_type="application/json", headers=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def record(self, method, body):
        request = {"method": method, "path": self.path,
                   "headers": {name.lower(): value for name, value in self.headers.items()}, "body": body}
        with self.server.request_condition:
            self.server.requests.append(request)
            self.server.request_condition.notify_all()
        return request

    def do_GET(self):
        if self.path == "/api/status":
            self.record("GET", None)
            status = {"voice": "fixture-voice", "version": "browser-fixture",
                "llm": {"configured_model": "fixture-llm", "roles": ["conversation", "delivery"],
                        "qualification": "fixture only"},
                "max_audio_seconds": 60, "max_upload_bytes": 2 * 1024 * 1024,
                "capabilities": {"stt_configured": True, "chat_configured": True,
                    "tts_configured": True, "audio_tools": False, "streaming_pcm_playback": True,
                    "streaming_llm_segments": getattr(self.server, "streaming_segments", False), "full_duplex": False,
                    "voice_cloning": False, "automatic_cleanup": False}}
            self.respond(200, json.dumps(status).encode())
            return
        if self.path == "/api/clone-studio/status":
            self.record("GET", None)
            self.respond(200, json.dumps({"enabled": False, "ready": False,
                "reason": "disabled", "max_reference_seconds": 30}).encode())
            return
        if self.path == "/api/clone-studio/voices":
            self.record("GET", None)
            self.respond(200, b'{"voices":[]}')
            return
        if self.path == "/api/assets":
            self.record("GET", None)
            self.respond(200, b'{"active":[],"trash":[],"unknown_entries":0}')
            return
        paths = {"/": "index.html", "/static/style.css": "style.css",
                 "/static/device-choice.js": "device-choice.js",
                 "/static/reference-inspection.js": "reference-inspection.js",
                 "/static/offload.js": "offload.js",
                 "/static/profiles.js": "profiles.js",
                 "/static/personas.js": "personas.js",
                 "/static/pronunciation.js": "pronunciation.js",
                 "/static/blind-auditions.js": "blind-auditions.js",
                 "/static/generation-studio.js": "generation-studio.js",
                 "/static/scene-mixer.js": "scene-mixer.js",
                 "/static/vocal-palette.js": "vocal-palette.js",
                 "/static/conversations.js": "conversations.js",
                 "/static/clone-studio.js": "clone-studio.js",
                 "/static/continuous-turn.js": "continuous-turn.js",
                 "/static/app.js": "app.js",
                 "/static/offload-worker.js": "offload-worker.js"}
        if self.path in paths:
            body = (STATIC / paths[self.path]).read_bytes()
            if self.path == "/":
                mock = b'''<script>
window.mediaRequests = 0;
window.mockDestination = null;
window.mockStream = null;
window.sourceContext = new AudioContext();
window.navigator.mediaDevices.getUserMedia = async () => {
  window.mediaRequests++;
  window.mockDestination = sourceContext.createMediaStreamDestination();
  window.mockStream = mockDestination.stream;
  return mockStream;
};
window.emitTone = milliseconds => {
  const oscillator = sourceContext.createOscillator();
  const gain = sourceContext.createGain();
  gain.gain.value = 0.2;
  oscillator.connect(gain); gain.connect(mockDestination);
  oscillator.start(); oscillator.stop(sourceContext.currentTime + milliseconds / 1000);
};
window.emitPausyUtterance = () => {
  const start = sourceContext.currentTime + 0.05;
  for (const [offset, duration] of [[0, 450], [1.3, 450]]) {
    const oscillator = sourceContext.createOscillator();
    const gain = sourceContext.createGain(); gain.gain.value = 0.2;
    oscillator.connect(gain); gain.connect(mockDestination);
    oscillator.start(start + offset); oscillator.stop(start + offset + duration / 1000);
  }
};
</script>'''
                body = body.replace(b"</head>", mock + b"</head>", 1)
            self.respond(200, body, "text/html; charset=utf-8" if self.path == "/" else
                         "text/css; charset=utf-8" if self.path.endswith(".css") else
                         "text/javascript; charset=utf-8")
            return
        self.respond(404, b"not found", "text/plain; charset=utf-8")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        body = raw if self.path == "/api/transcribe" else json.loads(raw or b"{}")
        self.record("POST", body)
        if self.path == "/api/session-voice":
            self.respond(201, b'{"session_id":"fixture-session","voice":"fixture-voice"}')
        elif self.path == "/api/transcribe":
            gate = getattr(self.server, "transcribe_gate", None)
            if gate:
                started, release = gate
                started.set()
                if not release.wait(15):
                    self.respond(504, b'{"error":"fixture timed out"}')
                    return
            with self.server.request_condition:
                number = sum(item["path"] == "/api/transcribe" for item in self.server.requests)
            phrase = "Fixture phrase one, pause, phrase two." if number == 1 else "Second fixture utterance."
            self.respond(200, json.dumps({"text": phrase}).encode())
        elif self.path == "/api/chat":
            gate = getattr(self.server, "chat_gate", None)
            if gate:
                release, finished = gate
                if not release.wait(15):
                    self.respond(504, b'{"error":"fixture timed out"}')
                    finished.set()
                    return
            number = sum(item["path"] == "/api/chat" for item in self.server.requests)
            reply = {"spoken_text": "First fixture reply, still speaking." if number == 1 else
                     "Second fixture reply completed.", "delivery": "Measured and clear."}
            self.respond(200, json.dumps(reply).encode())
            if gate:
                finished.set()
        elif self.path == "/api/generations":
            gate = getattr(self.server, "segment_gate", None)
            generation_id = body["generation_id"]
            segments = getattr(self.server, "segment_records", None) or [
                {"spoken_text": "First streamed phrase.", "delivery": "Warm."},
                {"spoken_text": "Second streamed phrase.", "delivery": "Measured."}]
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.end_headers()

            def send(record):
                self.wfile.write(json.dumps(record, ensure_ascii=False).encode() + b"\n")
                self.wfile.flush()

            try:
                for segment_id, segment in enumerate(segments):
                    send({"version": 1, "type": "segment", "generation_id": generation_id,
                          "segment_id": segment_id, "spoken_text": segment["spoken_text"],
                          "delivery": {"instruction": segment["delivery"]}})
                    if segment_id == 0 and gate:
                        started, release, finished = gate
                        started.set()
                        if not release.wait(15):
                            return
                send({"version": 1, "type": "complete", "generation_id": generation_id,
                      "segment_count": len(segments),
                      "spoken_text": " ".join(segment["spoken_text"] for segment in segments),
                      "delivery": {"instruction": segments[-1]["delivery"]}})
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                if gate:
                    finished.set()
        elif self.path == "/api/speak":
            with self.server.request_condition:
                number = sum(item["path"] == "/api/speak" for item in self.server.requests)
            pcm = b"\x00\x00" * (120000 if number == 1 else 4800)
            self.respond(200, pcm, "audio/pcm", (("X-Sample-Format", "s16le"), ("X-Sample-Rate", "24000")))
        elif self.path == "/api/cancel":
            self.respond(200, b'{"active_request_found":true}')
        else:
            self.respond(404, b'{"error":"not found"}')


@unittest.skipUnless(sync_playwright, "Playwright is required for Firefox browser coverage")
class ContinuousAppBrowserTests(unittest.TestCase):
    def test_clone_studio_mounts_after_login_and_reports_disabled_backend(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        server.daemon_threads = True
        server.requests = []
        server.request_condition = threading.Condition()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.firefox.launch(headless=True)
                page = browser.new_page()
                static_requests = []
                page.on("request", lambda request: static_requests.append(request.url))
                page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
                page.locator("#token").fill(TOKEN)
                page.locator("#login-form button[type=submit]").click()
                page.wait_for_function("!document.querySelector('#workspace').hidden")
                page.get_by_role("button", name="Voice Laboratory").click()
                page.wait_for_function("!document.querySelector('#laboratory').hidden")
                page.get_by_role("heading", name="Voice cloning").wait_for()
                page.get_by_text("Voice cloning is disabled by the administrator.", exact=True).wait_for()
                self.assertTrue(any(url.endswith("/static/clone-studio.js") for url in static_requests))
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_streaming_speaks_before_llm_finishes_and_aggregates_audio(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        server.daemon_threads = True
        server.requests = []
        server.request_condition = threading.Condition()
        server.streaming_segments = True
        started, release, finished = threading.Event(), threading.Event(), threading.Event()
        server.segment_gate = (started, release, finished)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.firefox.launch(headless=True)
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
                page.locator("#token").fill(TOKEN)
                page.locator("#login-form button[type=submit]").click()
                page.wait_for_function("!document.querySelector('#workspace').hidden")
                page.locator("#message").fill("Start speaking before completion.")
                page.locator("#send").click()
                self.assertTrue(started.wait(5), "stream fixture did not send its first segment")
                self.assertTrue(self._wait_for_count(server, "/api/speak", 1),
                                "browser waited for the full LLM stream before requesting speech")
                self.assertFalse(finished.is_set(), "LLM stream finished before first speech request")
                release.set()
                self.assertTrue(self._wait_for_count(server, "/api/speak", 2),
                                "browser did not request speech for the next segment")
                page.wait_for_function("document.querySelector('#playback-state').textContent === 'Ready to listen'")
                self.assertEqual(page.locator("#transcript .assistant > p").inner_text(),
                                 "First streamed phrase. Second streamed phrase.")
                self.assertFalse(page.locator("#save-audio").is_disabled(),
                                 "combined stream audio was not available")
                requests = self._requests(server)
                stream = next(item for item in requests if item["path"] == "/api/generations")
                speaks = [item for item in requests if item["path"] == "/api/speak"]
                self.assertEqual([item["body"]["spoken_text"] for item in speaks],
                                 ["First streamed phrase.", "Second streamed phrase."])
                self.assertEqual({item["body"]["generation_id"] for item in speaks},
                                 {stream["body"]["generation_id"]})
                self.assertTrue(finished.wait(2), "stream fixture did not finish")
                browser.close()
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_streaming_counts_astral_text_like_server(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        server.daemon_threads = True
        server.requests = []
        server.request_condition = threading.Condition()
        server.streaming_segments = True
        speech = chr(0x1F600) * 1500
        server.segment_records = [
            {"spoken_text": speech, "delivery": "Warm."},
            {"spoken_text": "Second streamed phrase.", "delivery": "Measured."},
        ]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.firefox.launch(headless=True)
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
                page.locator("#token").fill(TOKEN)
                page.locator("#login-form button[type=submit]").click()
                page.wait_for_function("!document.querySelector('#workspace').hidden")
                page.locator("#message").fill("Check Unicode streaming limits.")
                page.locator("#send").click()
                self.assertTrue(self._wait_for_count(server, "/api/speak", 2),
                                "valid astral Unicode text was rejected by the browser")
                page.wait_for_function("document.querySelector('#playback-state').textContent === 'Ready to listen'")
                self.assertEqual(page.locator("#transcript .assistant > p").inner_text(),
                                 speech + " Second streamed phrase.")
                speaks = [item for item in self._requests(server) if item["path"] == "/api/speak"]
                self.assertEqual([item["body"]["spoken_text"] for item in speaks],
                                 [speech, "Second streamed phrase."])
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_stop_cancels_stream_and_active_segment_speech(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        server.daemon_threads = True
        server.requests = []
        server.request_condition = threading.Condition()
        server.streaming_segments = True
        started, release, finished = threading.Event(), threading.Event(), threading.Event()
        server.segment_gate = (started, release, finished)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.firefox.launch(headless=True)
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
                page.locator("#token").fill(TOKEN)
                page.locator("#login-form button[type=submit]").click()
                page.wait_for_function("!document.querySelector('#workspace').hidden")
                page.locator("#message").fill("Stop an active stream.")
                page.locator("#send").click()
                self.assertTrue(started.wait(5), "stream fixture did not send its first segment")
                self.assertTrue(self._wait_for_count(server, "/api/speak", 1))
                page.locator("#stop").click()
                self.assertTrue(self._wait_for_count(server, "/api/cancel", 1),
                                "Stop did not cancel the stream generation")
                cancel = next(item for item in self._requests(server) if item["path"] == "/api/cancel")
                stream = next(item for item in self._requests(server) if item["path"] == "/api/generations")
                self.assertEqual(cancel["body"], {"generation_id": stream["body"]["generation_id"],
                                                  "session_id": "fixture-session"})
                release.set()
                self.assertTrue(finished.wait(5), "cancelled stream fixture did not terminate")
                self.assertEqual(self._count(server, "/api/speak"), 1,
                                 "a later segment dispatched speech after Stop")
                self.assertEqual(page.locator("#playback-state").text_content(), "Stopped")
                browser.close()
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_consented_pausy_turn_interruption_and_stop(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        server.daemon_threads = True
        server.requests = []
        server.request_condition = threading.Condition()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.firefox.launch(headless=True)
                context = browser.new_context()
                page = context.new_page()
                pcm_headers = []
                page.on("response", lambda response: pcm_headers.append(response.headers)
                        if response.url.endswith("/api/speak") else None)
                page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
                self.assertEqual(page.evaluate("window.mediaRequests"), 0)
                page.locator("#token").fill(TOKEN)
                page.locator("#login-form button[type=submit]").click()
                page.wait_for_function("!document.querySelector('#workspace').hidden")
                self.assertEqual(page.evaluate("window.mediaRequests"), 0)
                self.assertTrue(page.locator("#record").is_visible())
                self.assertIn("Push to talk and single-turn hands-free remain available.", page.locator("#chat-form").inner_text())

                consent = page.get_by_role("checkbox", name="I understand the headphone/echo-control requirement and consent to continuous microphone capture.")
                consent.check()
                self.assertEqual(page.evaluate("window.mediaRequests"), 0)
                pause = page.locator("#pause-tolerance")
                self.assertEqual(pause.input_value(), "1600")
                pause.focus()
                for _ in range(2):
                    pause.press("ArrowLeft")
                self.assertEqual(pause.input_value(), "1200")
                self.assertEqual(page.locator("#pause-value").inner_text(), "1.2 seconds")
                page.locator("#continuous-turn").get_by_role("button", name="Start hands-free").click()
                page.wait_for_function("document.querySelector('#continuous-turn [role=status]').textContent === 'listening'")
                self.assertEqual(page.evaluate("window.mediaRequests"), 1)
                page.evaluate("sourceContext.resume(); window.emitPausyUtterance()")
                self.assertTrue(self._wait_for_count(server, "/api/transcribe", 1), "first transcription was not requested")
                page.wait_for_function("document.querySelector('#playback-state').textContent === 'Speaking'")
                self.assertEqual(self._count(server, "/api/transcribe"), 1,
                                 "pause shorter than the selected tolerance split the utterance")
                self.assertEqual(page.locator("#transcript .user p").all_text_contents(),
                                 ["Fixture phrase one, pause, phrase two."])

                self.assertTrue(self._wait_for_count(server, "/api/speak", 1), "first speech response was not requested")
                page.evaluate("window.emitTone(500)")
                self.assertTrue(self._wait_for_count(server, "/api/cancel", 1), "interrupted generation was not cancelled")
                self.assertTrue(self._wait_for_count(server, "/api/speak", 2), "second speech response was not requested")
                page.wait_for_function("document.querySelector('#playback-state').textContent === 'Ready to listen'")

                requests = self._requests(server)
                transcriptions = [item for item in requests if item["path"] == "/api/transcribe"]
                chats = [item for item in requests if item["path"] == "/api/chat"]
                speaks = [item for item in requests if item["path"] == "/api/speak"]
                cancels = [item for item in requests if item["path"] == "/api/cancel"]
                self.assertEqual(len(transcriptions), 2)
                self.assertEqual(len(chats), 2)
                self.assertEqual(len(speaks), 2)
                self.assertEqual(len(cancels), 1)
                transcription_ids = [item["headers"]["x-generation-id"] for item in transcriptions]
                chat_generations = [item["body"]["generation_id"] for item in chats]
                self.assertTrue(all(transcription_ids + chat_generations))
                self.assertEqual(len(set(transcription_ids)), 2)
                self.assertEqual(len(set(chat_generations)), 2)
                self.assertTrue(set(transcription_ids).isdisjoint(chat_generations))
                self.assertEqual([item["body"]["generation_id"] for item in speaks], chat_generations)
                self.assertEqual([item["body"]["message"] for item in chats],
                                 ["Fixture phrase one, pause, phrase two.", "Second fixture utterance."])
                self.assertEqual([item["body"]["spoken_text"] for item in speaks],
                                 ["First fixture reply, still speaking.", "Second fixture reply completed."])
                self.assertEqual(cancels[0]["body"],
                                 {"generation_id": chat_generations[0], "session_id": "fixture-session"})
                self.assertEqual(transcriptions[0]["headers"]["content-type"], "audio/wav")
                for request in transcriptions:
                    wav = request["body"]
                    self.assertLessEqual(len(wav), 2 * 1024 * 1024)
                    self.assertEqual(wav[:4], b"RIFF")
                    self.assertEqual(wav[8:12], b"WAVE")
                    self.assertEqual(int.from_bytes(wav[4:8], "little") + 8, len(wav))
                    self.assertEqual(wav[36:40], b"data")
                    self.assertEqual(int.from_bytes(wav[40:44], "little"), len(wav) - 44)
                    self.assertEqual(request["headers"]["x-filename"], "continuous-turn.wav")
                self.assertEqual(len(pcm_headers), 2)
                self.assertTrue(all(headers.get("x-sample-format") == "s16le" and
                                    headers.get("x-sample-rate") == "24000" for headers in pcm_headers))
                self.assertEqual(page.locator("#transcript .user p").all_text_contents(),
                                 ["Fixture phrase one, pause, phrase two.", "Second fixture utterance."])

                page.get_by_role("button", name="Stop listening").click()
                page.wait_for_function("document.querySelector('#continuous-turn [role=status]').textContent === 'stopped'")
                self.assertEqual(page.evaluate("window.mockStream.getAudioTracks()[0].readyState"), "ended")
                self.assertEqual(page.evaluate("window.mediaRequests"), 1)
                self.assertFalse(consent.is_checked(), "Stop must clear prior consent")
                self.assertTrue(consent.is_enabled(), "Stop must allow a deliberate new consent")
                start = page.locator("#continuous-turn").get_by_role("button", name="Start hands-free")
                self.assertTrue(start.is_disabled(), "Capture must wait for fresh consent")
                consent.check()
                self.assertFalse(start.is_disabled(), "Fresh consent must enable capture")
                start.click()
                page.wait_for_function("document.querySelector('#continuous-turn [role=status]').textContent === 'listening'")
                self.assertEqual(page.evaluate("window.mediaRequests"), 2)
                page.evaluate("window.silenceWaitStart = performance.now()")
                page.wait_for_function("performance.now() - window.silenceWaitStart > 900", timeout=2000)
                self.assertEqual(self._count(server, "/api/transcribe"), 2)
                page.evaluate("window.sourceContext.resume(); window.emitTone(500)")
                self.assertTrue(self._wait_for_count(server, "/api/transcribe", 3), "restarted capture did not send a turn")
                page.wait_for_function("document.querySelector('#playback-state').textContent === 'Ready to listen'")
                requests = self._requests(server)
                restarted = next(item for item in requests if item["path"] == "/api/transcribe" and
                                 item["headers"]["x-generation-id"] not in transcription_ids)
                self.assertEqual(self._count(server, "/api/chat"), 3)
                self.assertEqual(self._count(server, "/api/speak"), 3)
                self.assertEqual(restarted["body"][:4], b"RIFF")
                page.get_by_role("button", name="Stop listening").click()
                page.wait_for_function("document.querySelector('#continuous-turn [role=status]').textContent === 'stopped'")
                self.assertEqual(page.evaluate("window.mockStream.getAudioTracks()[0].readyState"), "ended")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_stop_cancels_pending_transcription_without_dispatching_chat(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        server.daemon_threads = True
        server.requests = []
        server.request_condition = threading.Condition()
        started, release = threading.Event(), threading.Event()
        server.transcribe_gate = (started, release)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.firefox.launch(headless=True)
                context = browser.new_context()
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
                page.locator("#token").fill(TOKEN)
                page.locator("#login-form button[type=submit]").click()
                page.wait_for_function("!document.querySelector('#workspace').hidden")
                page.get_by_role("checkbox", name="I understand the headphone/echo-control requirement and consent to continuous microphone capture.").check()
                page.locator("#continuous-turn").get_by_role("button", name="Start hands-free").click()
                page.wait_for_function("document.querySelector('#continuous-turn [role=status]').textContent === 'listening'")
                page.evaluate("sourceContext.resume(); window.emitTone(500)")
                self.assertTrue(started.wait(8), "transcription request did not reach the fixture")
                requests = self._requests(server)
                transcribe = next(item for item in requests if item["path"] == "/api/transcribe")
                wav = transcribe["body"]
                self.assertEqual(transcribe["headers"]["content-type"], "audio/wav")
                self.assertLessEqual(len(wav), 2 * 1024 * 1024)
                self.assertEqual(wav[:4], b"RIFF")
                self.assertEqual(wav[8:12], b"WAVE")
                generation = transcribe["headers"]["x-generation-id"]
                self.assertTrue(generation)

                page.locator("#stop").click()
                self.assertTrue(self._wait_for_count(server, "/api/cancel", 1),
                                "stopping the run did not cancel its generation")
                page.wait_for_function("document.querySelector('#playback-state').textContent === 'Stopped'")
                cancel = next(item for item in self._requests(server) if item["path"] == "/api/cancel")
                self.assertEqual(cancel["body"], {"generation_id": generation})
                self.assertEqual(self._count(server, "/api/chat"), 0,
                                 "a cancelled transcription dispatched a chat request")

                page.wait_for_function("document.querySelector('#continuous-turn [role=status]').textContent === 'stopped'")
                self.assertEqual(page.evaluate("window.mockStream.getAudioTracks()[0].readyState"), "ended")
                release.set()
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
    def test_stop_cancels_pending_chat_without_dispatching_speech(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        server.daemon_threads = True
        server.requests = []
        server.request_condition = threading.Condition()
        release, finished = threading.Event(), threading.Event()
        server.chat_gate = (release, finished)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.firefox.launch(headless=True)
                context = browser.new_context()
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
                page.locator("#token").fill(TOKEN)
                page.locator("#login-form button[type=submit]").click()
                page.wait_for_function("!document.querySelector('#workspace').hidden")
                page.get_by_role("checkbox", name="I understand the headphone/echo-control requirement and consent to continuous microphone capture.").check()
                page.locator("#continuous-turn").get_by_role("button", name="Start hands-free").click()
                page.wait_for_function("document.querySelector('#continuous-turn [role=status]').textContent === 'listening'")
                page.evaluate("sourceContext.resume(); window.emitTone(500)")
                self.assertTrue(self._wait_for_count(server, "/api/chat", 1),
                                f"chat request did not reach the fixture: {[item['path'] for item in self._requests(server)]}")
                chat = next(item for item in self._requests(server) if item["path"] == "/api/chat")
                generation = chat["body"]["generation_id"]

                with page.expect_event("requestfailed", predicate=lambda request: request.url.endswith("/api/chat")):
                    page.locator("#stop").click()
                self.assertTrue(self._wait_for_count(server, "/api/cancel", 1),
                                "stopping the run did not cancel its generation")
                cancel = next(item for item in self._requests(server) if item["path"] == "/api/cancel")
                self.assertEqual(cancel["body"],
                                 {"generation_id": generation, "session_id": "fixture-session"})

                release.set()
                self.assertTrue(finished.wait(5), "the held chat response did not finish")
                self.assertEqual(self._count(server, "/api/speak"), 0,
                                 "a cancelled chat dispatched speech")
                self.assertEqual(page.locator("#playback-state").text_content(), "Stopped")
                browser.close()
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


    @staticmethod
    def _requests(server):
        with server.request_condition:
            return list(server.requests)


    def test_typed_chat_preserves_history_generation_and_pcm_playback(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        server.daemon_threads = True
        server.requests = []
        server.request_condition = threading.Condition()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.firefox.launch(headless=True)
                context = browser.new_context()
                page = context.new_page()
                pcm_headers = []
                page.on("response", lambda response: pcm_headers.append(response.headers)
                        if response.url.endswith("/api/speak") else None)
                page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
                page.locator("#token").fill(TOKEN)
                page.locator("#login-form button[type=submit]").click()
                page.wait_for_function("!document.querySelector('#workspace').hidden")

                messages = ["First typed message.", "Second typed message."]
                for index, message in enumerate(messages, 1):
                    page.locator("#message").fill(message)
                    page.locator("#send").click()
                    self.assertTrue(self._wait_for_count(server, "/api/chat", index))
                    self.assertTrue(self._wait_for_count(server, "/api/speak", index))
                    page.wait_for_function(
                        f"document.querySelectorAll('#transcript .assistant').length === {index} && "
                        "document.querySelector('#playback-state').textContent === 'Ready to listen'")
                    self.assertFalse(page.locator("#save-audio").is_disabled())

                requests = self._requests(server)
                chats = [item for item in requests if item["path"] == "/api/chat"]
                speaks = [item for item in requests if item["path"] == "/api/speak"]
                self.assertEqual([item["body"]["message"] for item in chats], messages)
                self.assertEqual(chats[0]["body"]["history"], [])
                self.assertEqual(chats[1]["body"]["history"], [
                    {"role": "user", "content": messages[0]},
                    {"role": "assistant", "content": "First fixture reply, still speaking."}])
                generations = [item["body"]["generation_id"] for item in chats]
                self.assertTrue(all(generations))
                self.assertNotEqual(generations[0], generations[1])
                self.assertEqual([item["body"]["generation_id"] for item in speaks], generations)
                self.assertEqual([item["body"]["spoken_text"] for item in speaks], [
                    "First fixture reply, still speaking.", "Second fixture reply completed."])
                self.assertEqual(len(pcm_headers), 2)
                self.assertTrue(all(headers.get("x-sample-format") == "s16le" and
                                    headers.get("x-sample-rate") == "24000" for headers in pcm_headers))
                self.assertEqual(page.locator("#transcript .user p").all_text_contents(), messages)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


    def test_recorded_transcript_remains_editable_before_submission(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        server.daemon_threads = True
        server.requests = []
        server.request_condition = threading.Condition()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.firefox.launch(headless=True)
                context = browser.new_context()
                page = context.new_page()
                pcm_headers = []
                page.on("response", lambda response: pcm_headers.append(response.headers)
                        if response.url.endswith("/api/speak") else None)
                page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
                page.locator("#token").fill(TOKEN)
                page.locator("#login-form button[type=submit]").click()
                page.wait_for_function("!document.querySelector('#workspace').hidden")
                page.locator("#record").click()
                page.wait_for_function("document.querySelector('#record-status').textContent === 'Recording push-to-talk audio locally…'")
                page.evaluate("""async () => {
                  await sourceContext.resume();
                  await new Promise(resolve => {
                    const oscillator = sourceContext.createOscillator();
                    const gain = sourceContext.createGain();
                    gain.gain.value = 0.2;
                    oscillator.connect(gain); gain.connect(mockDestination);
                    oscillator.addEventListener("ended", resolve, {once: true});
                    oscillator.start(); oscillator.stop(sourceContext.currentTime + 1.4);
                  });
                }""")
                page.locator("#record").click()
                self.assertTrue(self._wait_for_count(server, "/api/transcribe", 1),
                                "recording was not sent for local transcription")
                page.wait_for_function(
                    "document.querySelector('#message').value === 'Fixture phrase one, pause, phrase two.' && "
                    "document.querySelector('#playback-state').textContent === 'Review your transcript, then send'")

                transcription = next(item for item in self._requests(server)
                                     if item["path"] == "/api/transcribe")
                self.assertGreater(len(transcription["body"]), 0)
                self.assertEqual(transcription["headers"]["content-type"], "application/octet-stream")
                self.assertIn(transcription["headers"]["x-filename"],
                              {"recording.ogg", "recording.webm"})
                self.assertTrue(transcription["headers"]["x-generation-id"])
                self.assertTrue(page.locator("#message").is_enabled())
                edited = "Edited transcript to send."
                page.locator("#message").fill(edited)
                page.locator("#send").click()
                self.assertTrue(self._wait_for_count(server, "/api/chat", 1))
                self.assertTrue(self._wait_for_count(server, "/api/speak", 1))
                page.wait_for_function(
                    "document.querySelector('#transcript .assistant p')?.textContent === "
                    "'First fixture reply, still speaking.' && "
                    "document.querySelector('#playback-state').textContent === 'Ready to listen'")

                requests = self._requests(server)
                chat = next(item for item in requests if item["path"] == "/api/chat")
                speech = next(item for item in requests if item["path"] == "/api/speak")
                self.assertEqual(chat["body"]["message"], edited)
                self.assertEqual(chat["body"]["history"], [])
                self.assertTrue(chat["body"]["generation_id"])
                self.assertEqual(speech["body"]["generation_id"], chat["body"]["generation_id"])
                self.assertEqual(speech["body"]["spoken_text"], "First fixture reply, still speaking.")
                self.assertEqual(len(pcm_headers), 1)
                self.assertEqual(pcm_headers[0].get("x-sample-format"), "s16le")
                self.assertEqual(pcm_headers[0].get("x-sample-rate"), "24000")
                self.assertEqual(page.locator("#transcript .user p").all_text_contents(), [edited])
                self.assertFalse(page.locator("#save-audio").is_disabled())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
    @classmethod
    def _count(cls, server, path):
        return sum(item["path"] == path for item in cls._requests(server))

    @classmethod
    def _wait_for_count(cls, server, path, count):
        with server.request_condition:
            return server.request_condition.wait_for(
                lambda: sum(item["path"] == path for item in server.requests) >= count, timeout=8)


if __name__ == "__main__":
    unittest.main()
