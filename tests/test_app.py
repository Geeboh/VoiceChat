"""Contract and destructive-boundary checks; these do not certify real GPU/browser quality."""
import copy
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import shutil
import socket
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from voicechat.assets import Assets, AssetError
from voicechat.backends import BackendError, Cancelled, RequestToken, Response, StreamingUnsupported, chat_segments, local_endpoint, parse_performance, speech_payload
from voicechat.config import DEFAULTS, load
from voicechat.server import Application, Server


def wav_bytes():
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(b"".join(struct.pack("<h", (i % 100 - 50) * 200) for i in range(2400)))
    return output.getvalue()


class ConfigurationTests(unittest.TestCase):
    def test_default_self_check_is_valid_without_secret(self):
        config = load(require_token=False)
        self.assertEqual(config["listen_host"], "127.0.0.1")
        self.assertFalse(config["clone_studio"]["enabled"])

    def test_startup_requires_real_secret(self):
        with self.assertRaises(ValueError):
            load()

    def test_reasoning_effort_configuration_is_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps({"access_token": "x" * 32, "llm": {"reasoning_effort": "none"}}))
            self.assertEqual(load(path)["llm"]["reasoning_effort"], "none")
            for invalid in ("disabled", [], 1):
                path.write_text(json.dumps({"access_token": "x" * 32, "llm": {"reasoning_effort": invalid}}))
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    load(path)

    def test_lan_bind_must_use_proxy(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps({"listen_host": "0.0.0.0", "access_token": "x" * 32}))
            with self.assertRaises(ValueError):
                load(path)

    def test_cloud_address_is_not_implicit_backend(self):
        fake = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 80))]
        with patch("socket.getaddrinfo", return_value=fake), self.assertRaises(BackendError):
            local_endpoint("http://example.test", "/inference")


class PerformanceTests(unittest.TestCase):
    def test_open_ended_direction_and_spoken_text_are_separate(self):
        performance = parse_performance(json.dumps({"spoken_text": "Come back to the next breath.",
                                                    "delivery": "Quiet focus, with patient pauses and soft descending phrases."}))
        payload = speech_payload(DEFAULTS, performance["spoken_text"], performance["delivery"])
        self.assertEqual(payload["input"], "Come back to the next breath.")
        self.assertEqual(payload["instructions"], performance["delivery"])
        self.assertEqual(payload["response_format"], "pcm")
        self.assertNotIn("stream", payload)
        self.assertNotIn("speed", payload)

    def test_invalid_json_is_never_spoken_as_fallback(self):
        for content in ("[sad] Sorry.", '{"spoken_text":"Hi", "delivery":', '{"spoken_text":"Hi","delivery":"warm","extra":"x"}'):
            with self.subTest(content=content), self.assertRaises(BackendError):
                parse_performance(content)

    def stream(self, content, *, split=None, content_type="text/event-stream", config=None, done=True):
        contents = content if isinstance(content, list) else [content]
        body = b"".join(b"data: " + json.dumps({"choices": [{"delta": {"content": item}}]}, ensure_ascii=False).encode() + b"\n\n"
                        for item in contents)
        if done:
            body += b"data: [DONE]\n\n"
        chunks = [body] if split is None else [body[:split], body[split:]]

        class FakeResponse:
            response = SimpleNamespace(getheader=lambda _key, default="": content_type)
            closed = False

            def chunks(self, _limit):
                yield from chunks

            def close(self):
                self.closed = True

        fake = FakeResponse()
        active_config = copy.deepcopy(config or DEFAULTS)
        active_config["llm"]["base_url"] = active_config["llm"]["base_url"] or "http://127.0.0.1:8000"
        active_config["llm"]["model"] = active_config["llm"]["model"] or "fixture-model"
        with patch("voicechat.backends.Response", return_value=fake) as patched:
            segments = list(chat_segments(active_config, "hello", [], RequestToken()))
        fake.payload = json.loads(patched.call_args.args[2])
        return segments, fake

    def test_streaming_uses_jsonl_prompt_without_json_object_mode(self):
        config = copy.deepcopy(DEFAULTS)
        config["llm"]["json_response_format"] = True
        _, fake = self.stream(json.dumps({"spoken_text": "Hello.", "delivery": "Warm."}) + "\n",
                              config=config)
        self.assertTrue(fake.payload["stream"])
        self.assertNotIn("response_format", fake.payload)
        prompt = fake.payload["messages"][0]["content"]
        self.assertIn("one complete JSON object per line", prompt)
        self.assertIn("outside the JSONL records", prompt)
        self.assertNotIn("ONE valid JSON object", prompt)

    def test_streaming_requires_provider_done_marker(self):
        record = json.dumps({"spoken_text": "Hi.", "delivery": "Warm."}) + "\n"
        with self.assertRaises(BackendError):
            self.stream(record, done=False)


    def test_streaming_returns_only_complete_records_across_frames(self):
        one = json.dumps({"spoken_text": "Café.", "delivery": "Warm."}) + "\n"
        two = json.dumps({"spoken_text": "Again.", "delivery": "Quiet."}) + "\n"
        segments, fake = self.stream([one, two])
        self.assertEqual(segments, [{"spoken_text": "Café.", "delivery": "Warm."},
                                    {"spoken_text": "Again.", "delivery": "Quiet."}])
        self.assertTrue(fake.closed)


    def test_streaming_handles_sse_lines_split_between_chunks(self):
        record = json.dumps({"spoken_text": "Hello.", "delivery": "Warm."}) + "\n"
        segments, _ = self.stream(record, split=9)
        self.assertEqual(segments, [{"spoken_text": "Hello.", "delivery": "Warm."}])

    def test_streaming_never_returns_an_incomplete_final_record(self):
        with self.assertRaises(BackendError):
            self.stream(json.dumps({"spoken_text": "Hi", "delivery": "warm"}))
    def test_streaming_handles_split_sse_and_utf8_bytes(self):
        record = json.dumps({"spoken_text": "café", "delivery": "warm"}, ensure_ascii=False) + "\n"
        body = b"data: " + json.dumps({"choices": [{"delta": {"content": record}}]}, ensure_ascii=False).encode() + b"\n\ndata: [DONE]\n\n"
        split = body.index("é".encode()) + 1
        segments, _ = self.stream(record, split=split)
        self.assertEqual(segments, [{"spoken_text": "café", "delivery": "warm"}])

    def test_streaming_rejects_invalid_extra_and_oversized_records(self):
        records = ('{"spoken_text":"Hi","delivery":', '{"spoken_text":"Hi","delivery":"warm","extra":1}',
                   " " * 8192 + json.dumps({"spoken_text": "Hi", "delivery": "warm"}))
        for record in records:
            with self.subTest(record=record[:40]), self.assertRaises(BackendError):
                self.stream(record + "\n")

    def test_streaming_enforces_total_text_and_segment_limits(self):
        over_text = "".join(json.dumps({"spoken_text": "x" * 1000, "delivery": "warm"}) + "\n" for _ in range(5))
        over_count = "".join(json.dumps({"spoken_text": "x", "delivery": "warm"}) + "\n" for _ in range(33))
        for content in (over_text, over_count):
            with self.subTest(length=len(content)), self.assertRaises(BackendError):
                self.stream(content)

    def test_non_streaming_response_signals_explicit_fallback(self):
        with self.assertRaises(StreamingUnsupported):
            self.stream("", content_type="application/json")

    def test_capability_mismatch_is_explicit(self):
        config = copy.deepcopy(DEFAULTS)
        config["tts"]["supports_instructions"] = False
        with self.assertRaises(BackendError):
            speech_payload(config, "Hello", "cheerful")

    def test_cancel_closes_bound_transport(self):
        left, right = socket.socketpair()
        try:
            token = RequestToken()
            token.bind(left)
            token.cancel()
            self.assertEqual(right.recv(1), b"")
        finally:
            left.close()
            right.close()


class FakeBackend(BaseHTTPRequestHandler):
    recorded = []
    truncate = False

    streaming_unsupported = False

    def log_message(self, *_):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        data = json.loads(raw) if self.headers.get("Content-Type", "").startswith("application/json") else None
        self.server.recorded.append((self.path, data))
        gate = getattr(self.server, "request_gate", None)
        if gate:
            started, release = gate
            started.set()
            release.wait()
            return
        if self.path == "/v1/chat/completions":
            if data.get("stream") and not self.server.streaming_unsupported:
                content = "".join(json.dumps(segment) + "\n" for segment in (
                    {"spoken_text": "Segment one.", "delivery": "Warm."},
                    {"spoken_text": "Segment two.", "delivery": "Measured."}))
                event = {"choices": [{"delta": {"content": content}}]}
                body = (b"data: " + json.dumps(event).encode() + b"\n\ndata: [DONE]\n\n")
                mime = "text/event-stream"
            else:
                result = {"choices": [{"message": {"content": json.dumps({"spoken_text": "I hear you.", "delivery": "Warm, composed and unhurried."})}}]}
                body, mime = json.dumps(result).encode(), "application/json"
        else:
            body, mime = b"\x00\x00\x10\x00" * 100, "audio/pcm"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body) + (100 if self.server.truncate else 0)))
        self.end_headers()
        self.wfile.write(body)


class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.backend = ThreadingHTTPServer(("127.0.0.1", 0), FakeBackend)
        cls.backend.recorded, cls.backend.truncate, cls.backend.streaming_unsupported = [], False, False
        cls.backend_thread = threading.Thread(target=cls.backend.serve_forever, daemon=True)
        cls.backend_thread.start()
        config = copy.deepcopy(DEFAULTS)
        config["allowed_origins"] = ["https://voice.test:8443"]
        config["access_token"] = "secret-for-test-" + "a" * 32
        config["state_dir"] = str(Path(cls.temporary.name) / "state")
        config["audio_dir"] = str(Path(cls.temporary.name) / "assets")
        base = f"http://127.0.0.1:{cls.backend.server_port}"
        config["llm"].update({"base_url": base + "/v1", "model": "fixture"})
        config["tts"]["base_url"] = base
        cls.application = Application(config)
        cls.server = Server(("127.0.0.1", 0), cls.application)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        for server in (cls.server, cls.backend):
            server.shutdown()
            server.server_close()
        cls.thread.join(2)
        cls.backend_thread.join(2)
        cls.temporary.cleanup()

    def request(self, method, path, body=None, *, authenticated=True, origin=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = dict(headers or {})
        if authenticated:
            headers["Authorization"] = "Bearer " + self.application.config["access_token"]
        if origin is not None:
            headers["Origin"] = origin
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def start_request(self, method, path, body=None, *, headers=None):
        result = {}

        def submit():
            try:
                result["response"] = self.request(method, path, body, headers=headers)
            except http.client.RemoteDisconnected:
                result["response"] = (0, {}, b"")
            except Exception as error:
                result["error"] = error

        worker = threading.Thread(target=submit, daemon=True)
        worker.start()
        return worker, result

    def test_health_distinguishes_web_liveness_from_backend_readiness(self):
        status, _, raw = self.request("GET", "/health", authenticated=False)
        data = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertEqual(data["application"], "voicechat")
        self.assertEqual(data["readiness"]["backends"], "not_probed")

    def test_private_api_requires_bearer_token(self):
        status, _, _ = self.request("GET", "/api/assets", authenticated=False)
        self.assertEqual(status, 401)
    def test_clone_studio_routes_and_static_asset_are_mounted(self):
        status, _, raw = self.request("GET", "/api/clone-studio/status")
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(raw)["enabled"])
        status, _, raw = self.request("GET", "/api/clone-studio/voices")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw), {"voices": []})
        status, _, raw = self.request("GET", "/static/clone-studio.js", authenticated=False)
        self.assertEqual(status, 200)
        self.assertIn(b"window.mountCloneStudio", raw)

    def test_cancel_closes_active_chat_backend(self):
        started, release = threading.Event(), threading.Event()
        self.backend.request_gate = (started, release)
        identifier = uuid.uuid4().hex
        result = {}

        def submit():
            try:
                result["response"] = self.request("POST", "/api/chat", {
                    "message": "Hello", "history": [], "generation_id": identifier})
            except http.client.RemoteDisconnected:
                result["response"] = (0, {}, b"")
            except Exception as error:
                result["error"] = error
        worker = threading.Thread(target=submit, daemon=True)
        worker.start()
        try:
            self.assertTrue(started.wait(5), "backend did not receive chat request")
            status, _, raw = self.request("POST", "/api/cancel", {"generation_id": identifier})
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(raw)["active_request_found"])
            worker.join(2)
            self.assertFalse(worker.is_alive(), "cancel did not release the blocked backend request")
            self.assertNotIn("error", result, f"chat request failed: {result.get('error')!r}")
            self.assertNotEqual(result["response"][0], 200)
        finally:
            release.set()
            worker.join(2)
            self.backend.request_gate = None

    def test_cancel_closes_active_speech_backend(self):
        started, release = threading.Event(), threading.Event()
        self.backend.request_gate = (started, release)
        identifier = uuid.uuid4().hex
        worker, result = self.start_request("POST", "/api/speak", {
            "spoken_text": "Hello", "delivery": "", "generation_id": identifier})
        try:
            self.assertTrue(started.wait(5), "backend did not receive speech request")
            status, _, raw = self.request("POST", "/api/cancel", {"generation_id": identifier})
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(raw)["active_request_found"])
            worker.join(2)
            self.assertFalse(worker.is_alive(), "cancel did not release the blocked speech request")
            self.assertNotIn("error", result, f"speech request failed: {result.get('error')!r}")
            self.assertIn("response", result)
            self.assertNotEqual(result["response"][0], 200)
        finally:
            release.set()
            worker.join(2)
            self.backend.request_gate = None

    def test_cancel_closes_active_transcription_backend(self):
        stt_url = self.application.config["stt"]["base_url"]
        self.application.config["stt"]["base_url"] = f"http://127.0.0.1:{self.backend.server_port}"
        started, release = threading.Event(), threading.Event()
        self.backend.request_gate = (started, release)
        identifier = uuid.uuid4().hex
        worker, result = self.start_request("POST", "/api/transcribe", wav_bytes(), headers={
            "Content-Type": "audio/wav", "X-Filename": "recording.wav", "X-Generation-ID": identifier})
        try:
            self.assertTrue(started.wait(5), "backend did not receive transcription request")
            status, _, raw = self.request("POST", "/api/cancel", {"generation_id": identifier})
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(raw)["active_request_found"])
            worker.join(2)
            self.assertFalse(worker.is_alive(), "cancel did not release the blocked transcription request")
            self.assertNotIn("error", result, f"transcription request failed: {result.get('error')!r}")
            self.assertIn("response", result)
            self.assertNotEqual(result["response"][0], 200)
        finally:
            release.set()
            worker.join(2)
            self.backend.request_gate = None
            self.application.config["stt"]["base_url"] = stt_url
    def test_cancel_before_chat_registration_rejects_same_generation_id(self):
        identifier = uuid.uuid4().hex
        recorded = list(self.backend.recorded)
        status, _, raw = self.request("POST", "/api/cancel", {"generation_id": identifier})
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(raw)["active_request_found"])

        status, _, raw = self.request("POST", "/api/chat", {
            "message": "Hello", "history": [], "generation_id": identifier})
        self.assertEqual(status, 409)
        self.assertEqual(self.backend.recorded, recorded)

    def test_cancelled_active_generation_survives_cache_eviction(self):
        identifier = uuid.uuid4().hex
        self.application.cancelled.clear()
        recorded = len(self.backend.recorded)
        started, release = threading.Event(), threading.Event()
        self.backend.request_gate = (started, release)
        worker, result = self.start_request("POST", "/api/chat", {
            "message": "Hello", "history": [], "generation_id": identifier})
        try:
            self.assertTrue(started.wait(5), "backend did not receive chat request")
            with self.application.lock:
                cancelled = self.application.cancel(identifier)
                self.assertTrue(cancelled["active_request_found"])
                for _ in range(512):
                    self.application.cancel(uuid.uuid4().hex)
            release.set()
            worker.join(2)
            self.assertFalse(worker.is_alive(), "cancel did not release the blocked backend request")
            self.assertNotIn("error", result, f"chat request failed: {result.get('error')!r}")
            self.assertNotEqual(result["response"][0], 200)
            self.backend.request_gate = None
            status, _, _ = self.request("POST", "/api/chat", {
                "message": "Hello again", "history": [], "generation_id": identifier})
            self.assertEqual(status, 409)
            self.assertEqual(len(self.backend.recorded), recorded + 1)
        finally:
            release.set()
            worker.join(2)
            self.backend.request_gate = None


    def test_cancelled_generation_expires_and_registry_stays_bounded(self):
        self.application.cancelled.clear()
        identifier = uuid.uuid4().hex
        with patch("voicechat.server.time", SimpleNamespace(monotonic=lambda: 1000.0)):
            self.application.cancel(identifier)
        with patch("voicechat.server.time", SimpleNamespace(monotonic=lambda: 1599.9)):
            with self.assertRaises(Cancelled):
                with self.application.request(identifier):
                    self.fail("cancelled generation reached the request handler")
        with patch("voicechat.server.time", SimpleNamespace(monotonic=lambda: 1600.0)):
            with self.application.request(identifier):
                pass
        with patch("voicechat.server.time", SimpleNamespace(monotonic=lambda: 2000.0)):
            for _ in range(513):
                self.application.cancel(uuid.uuid4().hex)
        self.assertEqual(len(self.application.cancelled), 512)

    def test_hostile_origin_rejected_even_with_token(self):
        status, _, _ = self.request("GET", "/api/status", origin="https://untrusted.test")
        self.assertEqual(status, 403)

    def test_configured_https_origin_and_no_secret_disclosure(self):
        status, _, raw = self.request("GET", "/api/status", origin="https://voice.test:8443")
        self.assertEqual(status, 200)
        self.assertNotIn(self.application.config["access_token"].encode(), raw)
        self.assertNotIn(b"base_url", raw)

    def test_chat_segments_streams_valid_records_and_falls_back_explicitly(self):
        before = len(self.backend.recorded)
        identifier = uuid.uuid4().hex
        status, headers, raw = self.request("POST", "/api/chat/segments", {
            "message": "Hello", "history": [], "generation_id": identifier})
        self.assertEqual(status, 200)
        self.assertIn("application/x-ndjson", headers["Content-Type"])
        records = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual(records, [
            {"type": "segment", "spoken_text": "Segment one.", "delivery": "Warm."},
            {"type": "segment", "spoken_text": "Segment two.", "delivery": "Measured."},
            {"type": "done"}])
        self.assertTrue(self.backend.recorded[before][1]["stream"])

        self.backend.streaming_unsupported = True
        try:
            status, _, raw = self.request("POST", "/api/chat/segments", {
                "message": "Fallback", "history": [], "generation_id": uuid.uuid4().hex})
        finally:
            self.backend.streaming_unsupported = False
        self.assertEqual(status, 200)
        self.assertEqual([json.loads(line)["type"] for line in raw.splitlines()], ["segment", "done"])
        self.assertFalse(self.backend.recorded[-1][1]["stream"])


    def test_cancel_cancels_parallel_llm_and_speech_tokens(self):
        identifier = uuid.uuid4().hex
        with self.application.request(identifier, self.application.llm_gate) as llm:
            with self.assertRaises(ValueError):
                with self.application.request(identifier, self.application.tts_gate):
                    self.fail("duplicate generation request was accepted")
            with self.application.request(identifier, self.application.tts_gate, allow_parallel=True) as tts:
                status, _, raw = self.request("POST", "/api/cancel", {"generation_id": identifier})
                self.assertEqual(status, 200)
                self.assertTrue(json.loads(raw)["active_request_found"])
                self.assertTrue(llm.event.is_set())
                self.assertTrue(tts.event.is_set())

    def test_turn_contract_and_pcm_adapter(self):
        identifier = uuid.uuid4().hex
        status, _, raw = self.request("POST", "/api/chat", {"message": "Hello", "history": [], "generation_id": identifier})
        self.assertEqual(status, 200)
        result = json.loads(raw)
        self.assertEqual(result["spoken_text"], "I hear you.")
        self.assertNotIn("reasoning_effort", self.backend.recorded[-1][1])
        status, headers, audio = self.request("POST", "/api/speak", {"spoken_text": result["spoken_text"], "delivery": result["delivery"], "generation_id": identifier})
        self.assertEqual(status, 200)
        self.assertEqual(headers["X-Sample-Format"], "s16le")
        self.assertEqual(audio, b"\x00\x00\x10\x00" * 100)
        path, payload = self.backend.recorded[-1]
        self.assertEqual(path, "/v1/audio/speech")
        self.assertEqual(payload["instructions"], "Warm, composed and unhurried.")
        self.assertNotIn("Warm", payload["input"])

    def test_chat_passes_optional_reasoning_effort(self):
        block = self.application.config["llm"]
        previous = block["reasoning_effort"]
        block["reasoning_effort"] = "none"
        try:
            status, _, _ = self.request("POST", "/api/chat", {"message": "Hello", "history": [], "generation_id": uuid.uuid4().hex})
            self.assertEqual(status, 200)
            self.assertEqual(self.backend.recorded[-1][1]["reasoning_effort"], "none")
        finally:
            block["reasoning_effort"] = previous

    def test_truncated_backend_pcm_fails_completion(self):
        self.backend.truncate = True
        try:
            with self.assertRaises(http.client.IncompleteRead):
                self.request("POST", "/api/speak", {"spoken_text": "Hello", "delivery": "", "generation_id": uuid.uuid4().hex})
        finally:
            self.backend.truncate = False

    def test_continuous_turn_script_is_public(self):
        status, _, body = self.request("GET", "/static/continuous-turn.js", authenticated=False)
        self.assertEqual(status, 200)
        self.assertIn(b"window.mountContinuousTurn", body)

    def test_no_arbitrary_file_read(self):
        status, _, _ = self.request("GET", "/static/../../etc/passwd")
        self.assertEqual(status, 404)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required for real asset conversion tests")
class AssetTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.assets = Assets(Path(self.temporary.name) / "assets")

    def tearDown(self):
        self.temporary.cleanup()

    def create(self, kind="generated"):
        return self.assets.import_audio(wav_bytes(), "example.wav", kind)


    def test_streamed_delivery_notes_fit_bounded_asset_annotation(self):
        data = self.create()
        directions = "x" * 32031
        self.assertEqual(self.assets.annotate(data["id"], {"delivery": directions})["annotations"]["delivery"],
                         directions)
        with self.assertRaises(AssetError):
            self.assets.annotate(data["id"], {"delivery": directions + "x"})

    def test_integer_pcm_is_verified_and_stored_without_wav_duplicate(self):
        data = self.create()
        self.assertEqual(data["audio"]["codec"], "flac")
        self.assertEqual(set(p.name for p in self.assets.directory(data["id"]).iterdir()), {"audio.flac", "manifest.json"})
        self.assertIn("verified equal", data["conversion"])

    def test_reference_pin_prevents_accidental_cleanup(self):
        data = self.create("reference")
        self.assertTrue(data["pinned"])
        with self.assertRaises(AssetError):
            self.assets.trash(data["id"])
        self.assets.pin(data["id"], False)
        self.assets.trash(data["id"])
        self.assets.restore(data["id"])
        self.assertEqual(self.assets.read(data["id"])["id"], data["id"])

    def test_changed_metadata_invalidates_purge_preview(self):
        data = self.create()
        self.assets.trash(data["id"])
        plan = self.assets.preview_purge([data["id"]])
        metadata = self.assets.read(data["id"], True)
        metadata["title"] = "changed"
        self.assets.write_metadata(self.assets.directory(data["id"], True), metadata)
        with self.assertRaises(AssetError):
            self.assets.purge(plan["plan_id"], "PURGE")
        self.assertTrue(self.assets.directory(data["id"], True).exists())

    def test_explicit_purge_removes_only_reviewed_files(self):
        data, keep = self.create(), self.create()
        self.assets.trash(data["id"])
        plan = self.assets.preview_purge([data["id"]])
        with self.assertRaises(AssetError):
            self.assets.purge(plan["plan_id"], "yes")
        self.assertEqual(self.assets.purge(plan["plan_id"], "PURGE")["removed"], [data["id"]])
        self.assertEqual(self.assets.read(keep["id"])["id"], keep["id"])

    def test_unknown_or_symlink_entries_are_never_cleanup_targets(self):
        outside = Path(self.temporary.name) / "outside"
        outside.mkdir()
        marker = outside / "keep.txt"
        marker.write_text("keep")
        (self.assets.root / "trash" / ("a" * 32)).symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.assets.inventory()["unknown_entries"], 1)
        with self.assertRaises(AssetError):
            self.assets.preview_purge(["a" * 32])
        self.assertEqual(marker.read_text(), "keep")

    def test_asset_id_cannot_escape_root(self):
        for identifier in ("../outside", "/etc/passwd", "a" * 31, "A" * 32):
            with self.subTest(identifier=identifier), self.assertRaises(AssetError):
                self.assets.read(identifier)

    def test_audio_pack_contains_transcript_direction_and_checksums(self):
        import zipfile
        data = self.create()
        self.assets.annotate(data["id"], {"transcript": "Hello.", "delivery": "Quiet and warm.", "voice": "ryan"})
        with tempfile.TemporaryDirectory() as work:
            output = self.assets.export(data["id"], "pack", work)
            with zipfile.ZipFile(output) as archive:
                self.assertEqual(set(archive.namelist()), {"audio.flac", "manifest.json", "SHA256SUMS"})
                self.assertEqual(json.loads(archive.read("manifest.json"))["annotations"]["transcript"], "Hello.")


class CloneHTTPBackend(BaseHTTPRequestHandler):
    model_id = "qwen-talker-1.7b-base-Q8_0.gguf"

    def log_message(self, *_):
        pass

    def respond(self, status, data, content_type="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/v1/models":
            self.respond(200, {"data": [{"id": self.model_id}]})
        elif self.path == "/v1/audio/voices":
            self.respond(200, {"voices": [{"name": name} for name in self.server.voices]})
        else:
            self.respond(404, {})

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/audio/voices":
            self.server.voices[data["name"]] = data
            self.respond(200, {"name": data["name"], "status": "registered"})
        elif self.path == "/v1/audio/speech":
            self.server.speech_requests.append(data)
            self.respond(200, bytes([0, 0, 16, 0]) * 8, "audio/pcm")
        else:
            self.respond(404, {})

    def do_DELETE(self):
        name = self.path.rsplit("/", 1)[-1]
        self.server.voices.pop(name, None)
        self.respond(200, {"status": "deleted"})


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required for clone HTTP integration")
class CloneHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.backend = ThreadingHTTPServer(("127.0.0.1", 0), CloneHTTPBackend)
        self.backend.daemon_threads = True
        self.backend.voices = {}
        self.backend.speech_requests = []
        self.backend_thread = threading.Thread(target=self.backend.serve_forever, daemon=True)
        self.backend_thread.start()
        config = copy.deepcopy(DEFAULTS)
        config["access_token"] = "clone-http-test-" + "x" * 32
        config["state_dir"] = str(Path(self.temporary.name) / "state")
        config["audio_dir"] = str(Path(self.temporary.name) / "audio")
        config["tts"]["base_url"] = "http://127.0.0.1:1"
        config["clone_studio"] = {
            "enabled": True, "base_url": f"http://127.0.0.1:{self.backend.server_port}",
            "model_id": CloneHTTPBackend.model_id, "timeout_seconds": 5,
            "max_reference_seconds": 30}
        self.application = Application(config)
        self.assertTrue(self.application.clone_studio.start()["ready"])
        self.server = Server(("127.0.0.1", 0), self.application)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        for server in (self.server, self.backend):
            server.shutdown()
            server.server_close()
        self.thread.join(2)
        self.backend_thread.join(2)
        self.temporary.cleanup()

    def request(self, path, data):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            connection.request("POST", path, json.dumps(data).encode(),
                {"Authorization": "Bearer " + self.application.config["access_token"],
                 "Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def test_clone_registration_and_speech_use_mounted_pcm_route(self):
        asset = self.application.assets.import_audio(wav_bytes(), "reference.wav", "reference", consent=True)
        status, _, body = self.request("/api/clone-studio/voices", {
            "asset_id": asset["id"], "ref_text": "A known voice reference.", "consent": True})
        self.assertEqual(status, 201)
        voice = json.loads(body)["name"]
        identifier = uuid.uuid4().hex
        status, headers, body = self.request("/api/clone-studio/speak", {
            "generation_id": identifier, "text": "Hello from the clone.", "voice": voice, "language": "English"})
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "audio/pcm")
        self.assertEqual(headers["X-Sample-Rate"], "24000")
        self.assertEqual(headers["X-Channels"], "1")
        self.assertEqual(headers["X-Sample-Format"], "s16le")
        self.assertEqual(body, bytes([0, 0, 16, 0]) * 8)
        self.assertEqual(self.backend.speech_requests, [{
            "input": "Hello from the clone.", "voice": voice, "language": "English", "response_format": "pcm"}])


if __name__ == "__main__":
    unittest.main()
