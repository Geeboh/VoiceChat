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
from voicechat.backends import BackendError, RequestToken, Response, local_endpoint, parse_performance, speech_payload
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

    def log_message(self, *_):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        data = json.loads(raw)
        self.server.recorded.append((self.path, data))
        if self.path == "/v1/chat/completions":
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
        cls.backend.recorded, cls.backend.truncate = [], False
        cls.backend_thread = threading.Thread(target=cls.backend.serve_forever, daemon=True)
        cls.backend_thread.start()
        config = copy.deepcopy(DEFAULTS)
        config["access_token"] = "secret-for-test-" + "a" * 32
        config["audio_dir"] = str(Path(cls.temporary.name) / "assets")
        config["allowed_origins"] = ["https://voice.test:8443"]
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

    def request(self, method, path, body=None, *, authenticated=True, origin=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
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
