"""Contract and destructive-boundary checks; these do not certify real GPU/browser quality."""
import copy
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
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
from voicechat.backends import BackendError, RequestToken, Response, _PerformanceJSONStream, local_endpoint, parse_performance, runtime_voices, speech_payload
from voicechat.config import DEFAULTS, load
from voicechat.server import APIError, Application, CANCELLED_ID_LIMIT, Generation, Handler, Server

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
        self.assertEqual(load(require_token=False)["listen_host"], "127.0.0.1")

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

    def test_framed_segments_require_strict_schema_and_explicit_booleans(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "config.json"
            for settings in ({"llm": {"framed_segments": True}},
                             {"llm": {"strict_json_schema": True, "framed_segments": 1}},
                             {"tts": {"normalize_pronunciation": "false"}}):
                path.write_text(json.dumps(settings))
                with self.subTest(settings=settings), self.assertRaises(ValueError):
                    load(path, require_token=False)
            path.write_text('{"llm":{"framed_segments":true,"strict_json_schema":true}}')
            self.assertIs(load(path, require_token=False)["llm"]["framed_segments"], True)

    def test_serving_identity_must_pin_configured_checkpoint(self):
        pins = {"checkpoint": "local", "checkpoint_sha256": "1" * 64, "quantization": "Q4_K_M",
                "tokenizer": "tok@v1", "template_sha256": "2" * 64, "runtime": "runtime@v1",
                "middleware_sha256": "3" * 64}
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "config.json"
            for candidate in ({"checkpoint": "local"}, {**pins, "checkpoint": "different"},
                              {**pins, "role": "delivery"}, {**pins, "middleware_sha256": "unknown"}):
                path.write_text(json.dumps({"llm": {"model": "local", "serving_identity": candidate}}))
                with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                    load(path, require_token=False)
            path.write_text(json.dumps({"llm": {"model": "local", "serving_identity": pins}}))
            self.assertEqual(pins, load(path, require_token=False)["llm"]["serving_identity"])

    def test_durable_voice_pins_are_optional_but_paired(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            for runtime, model in (("runtime:commit", ""), ("", "model@revision"), ("bad\nname", "model"),
                                   ("runtime@commit", "model"), ("r" * 129, "model"),
                                   (["runtime"], "model"), ("runtime", "m" * 161)):
                path.write_text(json.dumps({"tts": {"runtime_id": runtime, "model_revision": model}}))
                with self.subTest(runtime=runtime, model=model), self.assertRaises(ValueError):
                    load(path, require_token=False)
            path.write_text('{"tts":{"runtime_id":"runtime:commit","model_revision":"model@revision"}}')
            self.assertEqual(load(path, require_token=False)["tts"]["runtime_id"], "runtime:commit")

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

    def test_stream_parser_ignores_escaped_key_text_and_split_escapes(self):
        content = (r'{"deliv\u0065ry":"quoted \"spoken_text\":\"spoof.\"","spoken_text":'
                   r'"Actual\u002e first. Second. \ud83d\ude00"}')
        parser = _PerformanceJSONStream()
        for character in content:
            self.assertEqual(parser.feed(character), [])
        performance = parser.finish()
        self.assertEqual(performance["delivery"], 'quoted "spoken_text":"spoof."')
        self.assertEqual([event["spoken_text"] for event in parser.events],
                         ["Actual.", "first.", "Second.", "😀"])

    def test_stream_parser_rejects_extra_root_key_without_emission(self):
        parser = _PerformanceJSONStream()
        self.assertEqual(parser.feed('{"delivery":"calm","spoken_text":"Valid prefix. '), [])
        self.assertEqual(parser.feed('continued."'), [])
        with self.assertRaises(BackendError):
            parser.feed(',"extra":true}')
        self.assertEqual(parser.events, [])
        # A strict-schema adapter violation can follow a valid prefix; the generation failure path must cancel children.
        run, child = Generation("run"), RequestToken()
        run.children.add(child)
        run.fail()
        self.assertEqual(run.state, "failed")
        self.assertTrue(run.producer.event.is_set())
        self.assertTrue(child.event.is_set())

    def test_stream_parser_rejects_lone_surrogates_and_trailing_data(self):
        for escaped in (r"\ud800", r"\udc00"):
            with self.subTest(escaped=escaped), self.assertRaises(BackendError):
                parse_performance(r'{"spoken_text":"' + escaped + r'","delivery":"calm"}')
        parser = _PerformanceJSONStream()
        self.assertEqual(parser.feed('{"spoken_text":"Say this.","delivery":"Calm"}'), [])
        with self.assertRaises(BackendError):
            parser.feed("x")
        self.assertEqual(parser.events, [])

    def test_stream_parser_enforces_segment_and_field_limits(self):
        valid = {"spoken_text": "x" * 2000, "delivery": "y" * 1000}
        parser = _PerformanceJSONStream()
        parser.feed(json.dumps(valid))
        self.assertEqual(parser.finish(), valid)
        self.assertEqual(len(parser.events), 1)

        too_many_segments = "a" * 1997 + ". " + "b" * 1997 + ". " + "c" * 10
        invalid = (
            {"spoken_text": "x" * 2001, "delivery": "calm"},
            {"spoken_text": "valid.", "delivery": "y" * 1001},
            {"spoken_text": too_many_segments, "delivery": "calm"},
        )
        for fields in invalid:
            with self.subTest(spoken=len(fields["spoken_text"]), delivery=len(fields["delivery"])):
                parser = _PerformanceJSONStream()
                with self.assertRaises(BackendError):
                    parser.feed(json.dumps(fields))
                self.assertEqual(parser.events, [])

    def test_invalid_json_is_never_spoken_as_fallback(self):
        for content in ("[sad] Sorry.", '{"spoken_text":"Hi", "delivery":', '{"spoken_text":"Hi","delivery":"warm","extra":"x"}'):
            with self.subTest(content=content), self.assertRaises(BackendError):
                parse_performance(content)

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
    stream_failure = None

    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == "/v1/models":
            body = json.dumps({"data": getattr(self.server, "model_rows", [{"id": "fixture", "owned_by": "private"}])}).encode()
        elif self.path == "/v1/audio/voices":
            body = json.dumps({"voices": [{"name": "Ryan", "kind": "speaker"},
                                          {"name": "private-reference", "kind": "clone"}]}).encode()
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        data = json.loads(raw)
        self.server.recorded.append((self.path, data))
        if self.path == "/v1/chat/completions":
            if data.get("stream"):
                first = '{"delivery":"Warm, composed and unhurried.","spoken_text":"First sentence. '
                rest = 'Then the final sentence."}'
                if self.server.stream_failure == "malformed":
                    rest = 'Then the final sentence.","unexpected":true}'
                elif self.server.stream_failure == "oversized_content":
                    first, rest = " " * 16_001, ""
                elif self.server.stream_failure == "oversized_sse":
                    first, rest = "x" * (256 * 1024 + 1), ""
                elif self.server.stream_failure == "missing_done":
                    first = '{"segments":[{"spoken_text":"First sentence.","delivery":"Warm."}'
                    rest = "]}"
                def sse(content):
                    return b"data: " + json.dumps({"choices": [{"delta": {"content": content}}]}).encode() + b"\n\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                def chunk(content):
                    self.wfile.write(f"{len(content):x}\r\n".encode() + content + b"\r\n")
                    self.wfile.flush()
                try:
                    chunk(sse(first))
                    self.server.stream_first.set()
                    self.server.stream_release.wait(10)
                    chunk(sse(rest))
                    if self.server.stream_failure != "missing_done":
                        chunk(b"data: [DONE]\n\n")
                    chunk(b"")
                except OSError:
                    pass
                return
            result = {"choices": [{"message": {"content": json.dumps({"spoken_text": "I hear you.", "delivery": "Warm, composed and unhurried."})}}]}
            body, mime = json.dumps(result).encode(), "application/json"
        else:
            if self.server.tts_block.is_set():
                self.server.tts_started.set()
                self.server.tts_release.wait(10)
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
        cls.backend.recorded, cls.backend.truncate, cls.backend.stream_failure = [], False, None
        cls.backend.stream_first = threading.Event()
        cls.backend.stream_release = threading.Event(); cls.backend.stream_release.set()
        cls.backend.tts_block = threading.Event()
        cls.backend.tts_started = threading.Event()
        cls.backend.tts_release = threading.Event(); cls.backend.tts_release.set()
        cls.backend_thread = threading.Thread(target=cls.backend.serve_forever, daemon=True)
        cls.backend_thread.start()
        config = copy.deepcopy(DEFAULTS)
        config["access_token"] = "secret-for-test-" + "a" * 32
        config["audio_dir"] = str(Path(cls.temporary.name) / "assets")
        config["state_dir"] = str(Path(cls.temporary.name) / "state")
        config["allowed_origins"] = ["https://voice.test:8443"]
        base = f"http://127.0.0.1:{cls.backend.server_port}"
        config["llm"].update({"base_url": base + "/v1", "model": "fixture", "strict_json_schema": True})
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

    def request(self, method, path, body=None, *, authenticated=True, origin=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=30)
        headers = {}
        if authenticated:
            headers["Authorization"] = "Bearer " + self.application.config["access_token"]
        if origin is not None:
            headers["Origin"] = origin
        if body is not None:
            body = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()
    def open_generation(self, identifier):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        connection.request("POST", "/api/generations", json.dumps(
            {"message": "Hello", "history": [], "generation_id": identifier}).encode(),
            {"Authorization": "Bearer " + self.application.config["access_token"],
             "Content-Type": "application/json"})
        return connection, connection.getresponse()

    def read_generation_event(self, response):
        return json.loads(response.readline())


    def test_private_archive_and_clone_routes_require_bearer_and_trusted_origin(self):
        for method, endpoint, payload in (
                ("GET", "/api/conversations", None),
                ("POST", "/api/conversations", {"turns": [{"role": "user", "text": "private"}]}),
                ("POST", "/api/conversations/search", {"query": "private"}),
                ("POST", "/api/references/trim", {"consent": True}),
                ("POST", "/api/retention/preview", {"age_days": 30}),
                ("POST", "/api/retention/trash", {"plan_id": "unknown", "confirmation": "MOVE TO TRASH"}),
                ("GET", "/api/clone-studio/status", None),
                ("POST", "/api/clone-studio/voices", {"consent": True})):
            with self.subTest(endpoint=endpoint, method=method):
                self.assertEqual(self.request(method, endpoint, payload, authenticated=False)[0], 401)
                self.assertEqual(self.request(method, endpoint, payload, origin="https://untrusted.test")[0], 403)

    def test_model_inventory_uses_only_configured_endpoint_and_never_selects_a_fallback(self):
        route = "/api/llm/models"
        self.assertEqual(self.request("GET", route, authenticated=False)[0], 401)
        self.assertEqual(self.request("GET", route + "?endpoint=elsewhere")[0], 400)
        status, _, raw = self.request("GET", route)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw), {"model_ids": ["fixture"], "configured_model_listed": True})
        with patch.object(self.backend, "model_rows", [{"id": "other"}], create=True):
            self.assertFalse(json.loads(self.request("GET", route)[2])["configured_model_listed"])
            self.assertEqual(self.application.config["llm"]["model"], "fixture")
        for rows in ([{"id": "same"}] * 2, [{"id": "bad\nid"}], [None], [{"id": str(i)} for i in range(257)]):
            with self.subTest(rows=len(rows)), patch.object(self.backend, "model_rows", rows, create=True):
                self.assertEqual(self.request("GET", route)[0], 502)

    def test_saved_conversation_exposes_text_only_on_explicit_load(self):
        root = "/api/conversations"
        turns = [{"role": "user", "text": "Private tidepool observation."}]
        status, _, raw = self.request("POST", root, {"turns": turns, "title": "Coast notes"})
        self.assertEqual(status, 201)
        saved = json.loads(raw)
        identifier = {"conversation_id": saved["conversation_id"]}
        status, _, inventory = self.request("GET", root)
        self.assertEqual(status, 200)
        self.assertNotIn(b"Coast notes", inventory)
        self.assertNotIn(b"tidepool", inventory)
        status, _, result = self.request("POST", root + "/search", {"query": "tidepool"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(result)["conversations"][0]["title"], "Coast notes")
        self.assertNotIn(b"Private tidepool observation.", result)
        update = {**identifier, "expected_revision": saved["revision"], "turns": turns, "title": "Field notes"}
        self.assertEqual(self.request("POST", root + "/update", update)[0], 200)
        self.assertEqual(self.request("POST", root + "/update", update)[0], 409)
        status, _, raw = self.request("POST", root + "/load", identifier)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["title"], "Field notes")
        self.assertEqual(json.loads(raw)["turns"], turns)

    def test_cancel_keeps_terminal_wakeup_after_producer_exit(self):
        identifier = uuid.uuid4().hex
        run = self.application.start_generation(identifier)
        run.events.put(("event", {"type": "complete"}))

        run.cancel()
        run.cancel()

        self.assertEqual(run.events.get_nowait(), ("cancel", None))
        self.application.finish_generation(run, "cancelled")
        self.assertTrue(self.application.llm_gate.acquire(blocking=False))
        self.application.llm_gate.release()


    def test_generation_ids_share_admission_and_cancel_state(self):
        identifier = uuid.uuid4().hex
        run = self.application.start_generation(identifier)
        with self.assertRaises(APIError):
            with self.application.request(identifier):
                self.fail("duplicate ID entered request")
        self.application.cancel(identifier)
        self.application.finish_generation(run, "cancelled")
        with self.assertRaises(APIError):
            self.application.start_generation(identifier)

        cancelled_first = uuid.uuid4().hex
        result = self.application.cancel(cancelled_first)
        self.assertFalse(result["active_request_found"])
        with self.assertRaises(APIError):
            self.application.start_generation(cancelled_first)
        self.assertTrue(self.application.llm_gate.acquire(blocking=False))
        self.application.llm_gate.release()

        for cancelled_id in self.application.cancelled_ids:
            self.application.cancelled_ids[cancelled_id] = 0
        run = self.application.start_generation(cancelled_first)
        self.application.finish_generation(run, "cancelled")

        for _ in range(CANCELLED_ID_LIMIT + 1):
            self.application.cancel(uuid.uuid4().hex)
        self.assertLessEqual(len(self.application.cancelled_ids), CANCELLED_ID_LIMIT)

    def test_studio_and_palette_require_authentication_and_actual_pins(self):
        for endpoint in ("/api/voice-profiles", "/api/studio", "/api/vocal-palette"):
            with self.subTest(endpoint=endpoint):
                self.assertEqual(self.request("GET", endpoint, authenticated=False)[0], 401)
                self.assertEqual(self.request("POST", endpoint, {}, origin="https://not-allowed.test")[0], 403)
        self.assertEqual(self.request("POST", "/api/studio", {"voice": "ryan", "text": "Hello.", "delivery": ""})[0], 503)
        self.assertEqual(self.request("POST", "/api/voice-profiles", {"name": "Saved", "voice": "ryan"})[0], 503)
        self.assertEqual(self.request("POST", "/api/vocal-palette", {"runtime_id": "invented"})[0], 400)

    def test_health_distinguishes_web_liveness_from_backend_readiness(self):
        status, _, raw = self.request("GET", "/health", authenticated=False)
        data = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertEqual(data["application"], "voicechat")
        self.assertEqual(data["readiness"]["backends"], "not_probed")

    def test_private_api_requires_bearer_token(self):
        status, _, _ = self.request("GET", "/api/assets", authenticated=False)
        self.assertEqual(status, 401)

    def test_hostile_origin_rejected_even_with_token(self):
        status, _, _ = self.request("GET", "/api/status", origin="https://untrusted.test")
        self.assertEqual(status, 403)

    def test_configured_https_origin_and_no_secret_disclosure(self):
        status, _, raw = self.request("GET", "/api/status", origin="https://voice.test:8443")
        self.assertEqual(status, 200)
        self.assertNotIn(self.application.config["access_token"].encode(), raw)
        self.assertNotIn(b"base_url", raw)
        llm = json.loads(raw)["llm"]
        self.assertEqual(llm["configured_model"], "fixture")
        self.assertEqual(llm["roles"], ["conversation", "delivery"])
        self.assertEqual(llm["qualification"], "not assessed")
        self.assertIs(llm["automatic_fallback"], False)
        for role in llm["roles"]:
            self.assertFalse(llm["qualification_by_role"][role]["matched"])
            self.assertIsNone(llm["qualification_by_role"][role]["owner_judgment"])

    def test_profile_history_restore_and_studio_authentication(self):
        root = "/api/voice-profiles"
        for route in (root, "/api/studio"):
            self.assertEqual(self.request("GET", route, authenticated=False)[0], 401)
            self.assertEqual(self.request("POST", route, {}, origin="https://untrusted.test")[0], 403)
        self.assertEqual(self.request("GET", root)[0], 503)
        self.assertEqual(self.request("GET", "/api/studio/" + "0" * 32)[0], 404)
        with patch.dict(self.application.config["tts"], runtime_id="fixture:1", model_revision="preset@2"):
            status, _, raw = self.request("POST", root, {"name": "Saved preset", "voice": "Ryan"})
            self.assertEqual(status, 201, raw)
            profile = json.loads(raw)
            item = root + "/" + profile["item_id"].replace(":", "%3A")
            try:
                self.assertEqual(json.loads(self.request("GET", item)[2])["voice"], "Ryan")
                update = {"name": "Edited", "expected_revision": profile["revision"]}
                self.assertEqual(self.request("POST", item, update)[0], 200)
                self.assertEqual(self.request("POST", item, update)[0], 409)
                status, _, raw = self.request("POST", item + "/restore", {"expected_revision": "r2", "revision": "r1"})
                self.assertEqual(status, 200, raw)
                self.assertEqual(json.loads(raw)["name"], "Saved preset")
                history = json.loads(self.request("GET", item + "/history")[2])["revisions"]
                self.assertEqual([r["revision"] for r in history], ["r1", "r2", "r3"])
                self.assertEqual(self.request("POST", root, {"name": "Private", "voice": "private-reference"})[0], 404)
            finally:
                self.application._profiles = None

    def test_voice_inventory_only_exposes_runtime_presets(self):
        self.assertEqual(runtime_voices(self.application.config, RequestToken()), ("Ryan",))

    def test_voice_tool_scope_is_server_owned(self):
        body = {"name": "voice_tools_list", "arguments": {}}
        route = "/api/voice-tools"
        self.assertEqual(self.request("POST", route, body)[0], 409)
        with patch.dict(self.application.config["llm"], read_only_voice_tools=True):
            self.assertEqual(self.request("POST", route, body, authenticated=False)[0], 401)
            self.assertEqual(self.request("POST", route, body, origin="https://foreign.test")[0], 403)
            self.assertEqual(self.request("POST", route, {**body, "grants": ["voice.write"]})[0], 400)
            status, _, raw = self.request("POST", route, body)
            self.assertEqual(status, 200)
            self.assertIn(b"voice_tools_describe", raw)

    def test_cancel_does_not_interrupt_other_generation(self):
        first, second = uuid.uuid4().hex, uuid.uuid4().hex
        a, ra = self.open_generation(first)
        b, rb = self.open_generation(second)
        try:
            self.assertEqual(self.read_generation_event(ra)["generation_id"], first)
            segment = self.read_generation_event(rb)
            self.assertTrue(json.loads(self.request("POST", "/api/cancel", {"generation_id": first})[2])["active_request_found"])
            for index in (0, 1):
                if index:
                    segment = self.read_generation_event(rb)
                self.assertEqual((segment["generation_id"], segment["segment_id"]), (second, index))
                status, _, pcm = self.request("POST", "/api/speak", {"generation_id": second, "segment_id": index,
                    "spoken_text": segment["spoken_text"], "delivery": segment["delivery"]["instruction"]})
                self.assertEqual(status, 200)
                self.assertTrue(pcm)
            self.assertEqual(self.read_generation_event(rb)["type"], "complete")
        finally:
            a.close()
            b.close()

    def test_success_response_admits_next_stage_for_same_id(self):
        identifier = uuid.uuid4().hex
        release = threading.Event()
        respond = Handler.json_response

        def delayed_return(handler, data, status=200):
            respond(handler, data, status)
            if status == 200 and handler.path in ("/api/transcribe", "/api/chat"):
                release.wait(5)

        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            with patch.object(Handler, "json_response", delayed_return), \
                 patch.object(self.application.assets, "stt_wav", return_value=b"fixture"), \
                 patch("voicechat.server.transcribe", return_value="Hello"):
                connection.request("POST", "/api/transcribe", b"fixture", {
                    "Authorization": "Bearer " + self.application.config["access_token"],
                    "X-Generation-ID": identifier, "X-Filename": "clip.wav"})
                transcript = connection.getresponse()
                self.assertEqual(transcript.status, 200)
                text = json.loads(transcript.read())["text"]
                status, _, response = self.request("POST", "/api/chat", {"generation_id": identifier, "message": text})
                self.assertEqual(status, 200)
                status, _, audio = self.request("POST", "/api/speak", json.loads(response))
                self.assertEqual(status, 200)
                self.assertEqual(audio, b"\x00\x00\x10\x00" * 100)
        finally:
            release.set()
            connection.close()

    def test_turn_contract_and_pcm_adapter(self):
        identifier = uuid.uuid4().hex
        status, _, raw = self.request("POST", "/api/chat", {"message": "Hello", "history": [], "generation_id": identifier})
        self.assertEqual(status, 200)
        result = json.loads(raw)
        self.assertEqual(result["spoken_text"], "I hear you.")
        self.assertNotIn("reasoning_effort", self.backend.recorded[-1][1])
        self.assertTrue(self.backend.recorded[-1][1]["response_format"]["json_schema"]["strict"])
        status, headers, audio = self.request("POST", "/api/speak", {"spoken_text": result["spoken_text"], "delivery": result["delivery"], "generation_id": identifier})
        self.assertEqual(status, 200)
        self.assertEqual(headers["X-Sample-Format"], "s16le")
        self.assertEqual(audio, b"\x00\x00\x10\x00" * 100)
        path, payload = self.backend.recorded[-1]
        self.assertEqual(path, "/v1/audio/speech")
        self.assertEqual(payload["instructions"], "Warm, composed and unhurried.")
        self.assertNotIn("Warm", payload["input"])

    def test_chat_routes_accept_large_utf8_history_without_widening_json_limit(self):
        history = [{"role": "user", "content": "🙂" * 2000} for _ in range(20)]
        body = json.dumps({"generation_id": uuid.uuid4().hex, "message": "Hello",
                           "history": history}, ensure_ascii=False).encode()
        self.assertGreater(len(body), 128 * 1024)
        auth = {"Authorization": "Bearer " + self.application.config["access_token"],
                "Content-Type": "application/json"}

        def post(path, payload):
            connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=30)
            try:
                connection.request("POST", path, payload, auth)
                response = connection.getresponse()
                return response.status, response.read()
            finally:
                connection.close()

        with patch("voicechat.server.chat", return_value={"spoken_text": "ok", "delivery": "Warm."}):
            status, _ = post("/api/chat", body)
        self.assertEqual(status, 200)

        block = self.application.config["llm"]
        previous = block["strict_json_schema"]
        block["strict_json_schema"] = False
        try:
            status, raw = post("/api/generations", body)
            self.assertEqual(status, 409)
            self.assertIn(b"strict JSON-schema LLM", raw)
        finally:
            block["strict_json_schema"] = previous

        status, _ = post("/api/retention/preview", body)
        self.assertEqual(status, 413)

    def test_generation_rejects_without_strict_schema(self):
        block = self.application.config["llm"]
        previous = block["strict_json_schema"]
        block["strict_json_schema"] = False
        previous_requests = len(self.backend.recorded)
        try:
            status, _, raw = self.request("POST", "/api/generations", {
                "message": "Hello", "history": [], "generation_id": str(uuid.uuid4())})
            self.assertEqual(status, 409)
            self.assertIn(b"strict JSON-schema LLM", raw)
            self.assertEqual(len(self.backend.recorded), previous_requests)
            self.assertTrue(self.application.llm_gate.acquire(blocking=False))
            self.application.llm_gate.release()
        finally:
            block["strict_json_schema"] = previous

    def test_stream_failures_cancel_token_and_close_response(self):
        for failure in ("malformed", "oversized_content", "oversized_sse"):
            with self.subTest(failure=failure):
                self.backend.stream_failure = failure
                self.backend.stream_first.clear()
                self.backend.stream_release.clear()
                identifier = str(uuid.uuid4())
                expected_id = identifier.replace("-", "")
                connection, response = self.open_generation(identifier)
                run = self.application.generations[expected_id]
                try:
                    self.assertTrue(self.backend.stream_first.wait(1))
                    self.backend.stream_release.set()
                    event = self.read_generation_event(response)
                    self.assertEqual(event["type"], "failure")
                    self.assertTrue(run.producer.event.is_set())
                    self.assertIsNone(run.producer.socket)
                    with run.condition:
                        self.assertTrue(run.condition.wait_for(lambda: run.producer_done, timeout=1))
                    self.assertTrue(run.llm_released)
                    self.assertNotIn(expected_id, self.application.generations)
                finally:
                    self.backend.stream_release.set()
                    self.backend.stream_failure = None
                    connection.close()


    def test_stream_without_done_fails_after_incremental_speech(self):
        block = self.application.config["llm"]
        previous = block["framed_segments"]
        block["framed_segments"] = True
        self.backend.stream_failure = "missing_done"
        self.backend.stream_first.clear()
        self.backend.stream_release.clear()
        identifier = str(uuid.uuid4())
        expected_id = identifier.replace("-", "")
        connection, response = self.open_generation(identifier)
        run = self.application.generations[expected_id]
        try:
            self.assertTrue(self.backend.stream_first.wait(1))
            segment = self.read_generation_event(response)
            self.assertEqual((segment["type"], segment["spoken_text"]), ("segment", "First sentence."))
            status, _, audio = self.request("POST", "/api/speak", {
                "generation_id": identifier, "segment_id": 0, "spoken_text": segment["spoken_text"],
                "delivery": segment["delivery"]["instruction"]})
            self.assertEqual(status, 200, audio.decode(errors="replace"))
            self.assertTrue(audio)
            self.backend.stream_release.set()
            terminal = self.read_generation_event(response)
            self.assertEqual(terminal["type"], "failure")
            self.assertIn("[DONE]", terminal["error"])
            self.assertEqual(response.read(), b"")
            self.assertTrue(run.producer.event.is_set())
            self.assertIsNone(run.producer.socket)
            with run.condition:
                self.assertTrue(run.condition.wait_for(lambda: run.producer_done, timeout=1))
            self.assertNotIn(expected_id, self.application.generations)
        finally:
            block["framed_segments"] = previous
            self.backend.stream_release.set()
            self.backend.stream_failure = None
            connection.close()

    def test_unclaimed_segments_expire_and_release_generation(self):
        config = self.application.config
        identifier = uuid.uuid4().hex
        with patch.dict(config["tts"], timeout_seconds=0.1), patch.dict(config, max_audio_seconds=0.2):
            connection, response = self.open_generation(identifier)
            run = self.application.generations[identifier]
            try:
                for index in (0, 1):
                    self.assertEqual(self.read_generation_event(response)["segment_id"], index)
                failure = self.read_generation_event(response)
                self.assertEqual((failure["type"], failure["generation_id"]), ("failure", identifier))
                self.assertIn("deadline", failure["error"])
                self.assertEqual(response.read(), b"")
            finally:
                connection.close()
        with run.condition:
            self.assertTrue(run.condition.wait_for(lambda: run.producer_done, timeout=1))
        self.assertNotIn(identifier, self.application.generations)
    def test_generation_waits_for_llm_schema_validation_before_segments(self):
        self.backend.stream_first.clear()
        self.backend.stream_release.clear()
        identifier = str(uuid.uuid4())
        expected_id = identifier.replace("-", "")
        connection, response = self.open_generation(identifier)
        run = self.application.generations[expected_id]
        try:
            self.assertTrue(self.backend.stream_first.wait(1))
            self.assertFalse(self.backend.stream_release.wait(0.35), "simulate LLM time to first speech")
            self.assertTrue(run.events.empty())
            self.backend.stream_release.set()
            first = self.read_generation_event(response)
            self.assertEqual((first["version"], first["type"], first["generation_id"], first["segment_id"]),
                             (1, "segment", expected_id, 0))
            self.assertEqual(first["spoken_text"], "First sentence.")
            payload = next(payload for path, payload in reversed(self.backend.recorded)
                           if path == "/v1/chat/completions" and payload.get("stream"))
            schema = payload["response_format"]["json_schema"]
            self.assertTrue(schema["strict"])
            self.assertFalse(schema["schema"]["additionalProperties"])
            self.assertEqual(set(schema["schema"]["required"]), {"delivery", "spoken_text"})
            self.assertTrue(self.backend.stream_release.is_set())
            status, _, audio = self.request("POST", "/api/speak", {
                "generation_id": identifier, "segment_id": 1, "spoken_text": "wrong order",
                "delivery": first["delivery"]["instruction"]})
            self.assertEqual(status, 409)
            status, _, _ = self.request("POST", "/api/speak", {
                "generation_id": identifier, "segment_id": 0, "spoken_text": "altered",
                "delivery": first["delivery"]["instruction"]})
            self.assertEqual(status, 409, "segment payload must match the generation event")
            status, _, audio = self.request("POST", "/api/speak", {
                "generation_id": identifier, "segment_id": 0, "spoken_text": first["spoken_text"],
                "delivery": first["delivery"]["instruction"]})
            self.assertEqual(status, 200)
            self.assertTrue(audio)
            self.assertTrue(self.backend.stream_release.is_set(), "LLM schema must validate before speech")
            status, _, _ = self.request("POST", "/api/speak", {
                "generation_id": identifier, "segment_id": 0, "spoken_text": first["spoken_text"],
                "delivery": first["delivery"]["instruction"]})
            self.assertEqual(status, 409, "replayed segment must be rejected")
            second = self.read_generation_event(response)
            self.assertEqual((second["type"], second["segment_id"], second["spoken_text"]),
                             ("segment", 1, "Then the final sentence."))
            status, _, audio = self.request("POST", "/api/speak", {
                "generation_id": identifier, "segment_id": 1, "spoken_text": second["spoken_text"],
                "delivery": second["delivery"]["instruction"]})
            self.assertEqual(status, 200)
            self.assertTrue(audio)
            terminal = self.read_generation_event(response)
            self.assertEqual((terminal["version"], terminal["type"], terminal["segment_count"]),
                             (1, "complete", 2))
            self.assertEqual(terminal["spoken_text"], "First sentence. Then the final sentence.")
            self.assertEqual(response.read(), b"")
            with run.condition:
                self.assertTrue(run.condition.wait_for(lambda: run.state == "complete", timeout=1))
            self.assertNotIn(expected_id, self.application.generations)
            status, _, stale = self.request("POST", "/api/speak", {
                "generation_id": identifier, "segment_id": 2, "spoken_text": "late",
                "delivery": terminal["delivery"]["instruction"]})
            self.assertEqual(status, 409, "completed generation must reject stale TTS children")
        finally:
            self.backend.stream_release.set()
            connection.close()

    def test_cancel_stops_streaming_producer_and_active_child_tts(self):
        self.backend.stream_first.clear()
        self.backend.stream_release.clear()
        self.backend.tts_started.clear()
        self.backend.tts_release.clear()
        self.backend.tts_block.set()
        identifier = uuid.uuid4().hex
        connection, response = self.open_generation(identifier)
        speech_result = []
        try:
            self.assertTrue(self.backend.stream_first.wait(1))
            self.backend.stream_release.set()
            segment = self.read_generation_event(response)
            next_segment = self.read_generation_event(response)
            self.assertEqual(next_segment["type"], "segment")
            worker = threading.Thread(target=lambda: self._capture_request(speech_result, "POST", "/api/speak", {
                "generation_id": identifier, "segment_id": 0, "spoken_text": segment["spoken_text"],
                "delivery": segment["delivery"]["instruction"]}))
            worker.start()
            self.assertTrue(self.backend.tts_started.wait(3), "child TTS did not reach its backend")
            run = self.application.generations[identifier]
            with run.lock:
                children = tuple(run.children)
            self.assertEqual(len(children), 1)
            with run.lock:
                self.assertGreaterEqual(run.pending_segments, 1, "active TTS child remains pending")
            status, _, result = self.request("POST", "/api/cancel", {"generation_id": identifier})
            self.assertEqual(status, 200)
            self.assertTrue(run.producer.event.is_set())
            self.assertTrue(all(token.event.is_set() for token in children))
            worker.join(3)
            self.assertFalse(worker.is_alive(), "cancelled child TTS remained blocked")
            with run.lock:
                self.assertEqual(run.pending_segments, 0)
            self.assertTrue(self.backend.stream_release.is_set(), "LLM schema must validate before child TTS")
            self.assertEqual(run.state, "cancelling")
            status, _, _ = self.request("POST", "/api/cancel", {"generation_id": identifier})
            self.assertEqual(status, 200, "repeated cancellation must remain successful")
            self.assertTrue(json.loads(result)["active_request_found"])
            try:
                leaked = response.readline()
            except http.client.IncompleteRead as exc:
                leaked = exc.partial
            self.assertEqual(leaked, b"", "cancelled generation must not emit later events")
        finally:
            self.backend.tts_block.clear()
            self.backend.tts_release.set()
            self.backend.stream_release.set()
            connection.close()

    def _capture_request(self, output, method, path, body):
        try:
            output.append(self.request(method, path, body))
        except Exception as exc:
            output.append(exc)

    def test_generation_pending_segment_queue_never_exceeds_two(self):
        run = Generation(uuid.uuid4().hex)
        for segment_id in range(2):
            run.enqueue_segment({"type": "segment", "segment_id": segment_id, "spoken_text": "x" * 2000})
        queued = threading.Event()
        producer = threading.Thread(target=lambda: (queued.set(), run.enqueue_segment(
            {"type": "segment", "segment_id": 2, "spoken_text": "x"})))
        producer.start()
        self.assertTrue(queued.wait(1))
        self.assertEqual(run.pending_segments, 2)
        self.assertEqual(run.events.qsize(), 2)
        event = run.events.get_nowait()[1]
        run.segment_sent(event)
        producer.join(1)
        self.assertFalse(producer.is_alive(), "producer did not resume after pending capacity opened")
        self.assertEqual(run.pending_segments, 2)
        self.assertEqual(run.events.qsize(), 2)
        run.cancel()
        self.assertEqual(run.pending_segments, 0, "cancellation drains queued segments")
        self.assertEqual(run.events.get_nowait(), ("cancel", None))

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

    def test_multibyte_annotations_survive_restart_and_pack_export(self):
        import zipfile
        identifier = self.create()["id"]
        notes = {"transcript": "\U0001d11e" * 8000, "delivery": "\U0001d11e" * 1000}
        self.assets.annotate(identifier, notes)
        reopened = Assets(self.assets.root)
        self.assertEqual(reopened.read(identifier)["annotations"], notes)
        with tempfile.TemporaryDirectory() as work:
            with zipfile.ZipFile(reopened.export(identifier, "pack", work)) as archive:
                self.assertEqual(json.loads(archive.read("manifest.json"))["annotations"], notes)

    def test_oversized_metadata_preserves_last_valid_manifest(self):
        data = self.create()
        directory = self.assets.directory(data["id"])
        with self.assertRaises(AssetError):
            self.assets.write_metadata(directory, {**data, "title": "x" * 65536})
        self.assertEqual(self.assets.read(data["id"]), data)
        with (directory / "manifest.json").open("ab") as file:
            file.write(b" " * 65536)
        self.assertEqual(self.assets.inventory()["unknown_entries"], 1)

    def test_audio_pack_contains_transcript_direction_and_checksums(self):
        import zipfile
        data = self.create()
        self.assets.annotate(data["id"], {"transcript": "Hello.", "delivery": "Quiet and warm.", "voice": "ryan"})
        with tempfile.TemporaryDirectory() as work:
            output = self.assets.export(data["id"], "pack", work)
            with zipfile.ZipFile(output) as archive:
                self.assertEqual(set(archive.namelist()), {"audio.flac", "manifest.json", "SHA256SUMS"})
                self.assertEqual(json.loads(archive.read("manifest.json"))["annotations"]["transcript"], "Hello.")


if __name__ == "__main__":
    unittest.main()
