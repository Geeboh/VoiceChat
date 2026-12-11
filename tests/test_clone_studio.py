"""Focused consent, persistence and pinned qwentts protocol checks."""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from voicechat.assets import digest
from voicechat.clone_studio import CloneStudio, CloneStudioError


MODEL_ID = "qwen-talker-1.7b-base-Q8_0.gguf"
ASSET_ID = "a" * 32


def reference_wav():
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(bytes([1, 0]) * 2400)
    return output.getvalue()


class FixtureAssets:
    def __init__(self, root, consent=True):
        self.root = Path(root)
        self.active = self.root / "active"
        self.temporary = self.root / "tmp"
        self.active.mkdir(parents=True)
        self.temporary.mkdir()
        self.lock = threading.RLock()
        directory = self.active / ASSET_ID
        directory.mkdir()
        (directory / "audio.wav").write_bytes(reference_wav())
        self.metadata = {"id": ASSET_ID, "file": "audio.wav", "sha256": digest(directory / "audio.wav"),
                         "kind": "reference", "consent_declared": consent,
                         "audio": {"duration_seconds": 0.1}}

    def read(self, identifier):
        if identifier != ASSET_ID:
            raise ValueError("missing asset")
        return dict(self.metadata)

    def directory(self, identifier):
        if identifier != ASSET_ID:
            raise ValueError("missing asset")
        return self.active / identifier

    def area_directory(self, name):
        return self.temporary if name == "tmp" else self.active

    def export(self, identifier, fmt, destination):
        source = self.directory(identifier) / "audio.wav"
        output = Path(destination) / "copy.wav"
        shutil.copyfile(source, output)
        return output


class ProtocolFixture(BaseHTTPRequestHandler):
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
            self.respond(200, {"object": "list", "data": [{"id": self.server.model_id}]})
        elif self.path == "/v1/audio/voices":
            voices = [{"name": name, "kind": "registered"} for name in self.server.voices]
            self.respond(200, {"voices": voices})
        else:
            self.respond(404, {})

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/audio/voices":
            self.server.registrations.append(payload)
            if self.server.fail_registration:
                self.respond(400, {"error": {"message": "rejected"}})
                return
            self.server.voices[payload["name"]] = payload
            self.respond(200, {"name": payload["name"], "status": "registered"})
        elif self.path == "/v1/audio/speech":
            self.server.speech.append(payload)
            self.respond(200, bytes([0, 0, 16, 0]) * 8, "audio/pcm")
        else:
            self.respond(404, {})

    def do_DELETE(self):
        name = self.path.rsplit("/", 1)[-1]
        if name not in self.server.voices:
            self.respond(404, {})
            return
        del self.server.voices[name]
        self.respond(200, {"status": "deleted"})


class CloneStudioTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.backend = ThreadingHTTPServer(("127.0.0.1", 0), ProtocolFixture)
        self.backend.model_id = MODEL_ID
        self.backend.voices = {}
        self.backend.registrations = []
        self.backend.speech = []
        self.backend.fail_registration = False
        self.thread = threading.Thread(target=self.backend.serve_forever, daemon=True)
        self.thread.start()
        self.assets = FixtureAssets(Path(self.temporary.name) / "assets")
        self.config = {"state_dir": str(Path(self.temporary.name) / "state"),
                       "tts": {"base_url": "http://127.0.0.1:1"},
                       "clone_studio": {"enabled": True,
                                        "base_url": f"http://127.0.0.1:{self.backend.server_port}",
                                        "model_id": MODEL_ID}}

    def tearDown(self):
        self.backend.shutdown()
        self.backend.server_close()
        self.thread.join(2)
        self.temporary.cleanup()

    def service(self):
        return CloneStudio(self.assets, self.config)

    def test_register_speak_and_restart_use_exact_base_protocol(self):
        studio = self.service()
        self.assertTrue(studio.start()["ready"])
        voice = studio.register(ASSET_ID, "These are my words.", True)
        self.assertEqual(voice, {"name": "vc-" + ASSET_ID, "asset_id": ASSET_ID})
        request = self.backend.registrations[-1]
        self.assertEqual(set(request), {"name", "ref_text", "wav_b64"})
        self.assertEqual(request["ref_text"], "These are my words.")
        payload = base64.b64decode(request["wav_b64"])
        with wave.open(io.BytesIO(payload), "rb") as wav:
            self.assertEqual((wav.getnchannels(), wav.getframerate(), wav.getsampwidth()), (1, 24000, 2))
        entry = studio.entries[0]
        self.assertEqual(entry["asset_sha256"], self.assets.metadata["sha256"])
        self.assertNotIn("ref_text", studio.voices()[0])
        response = studio.speak("Hello", voice["name"], "English")
        self.assertEqual(b"".join(response.chunks(100)), b"\x00\x00\x10\x00" * 8)
        self.assertEqual(set(self.backend.speech[-1]), {"input", "voice", "language", "response_format"})
        self.assertEqual(self.backend.speech[-1]["response_format"], "pcm")
        self.backend.voices.clear()
        restarted = self.service()
        self.assertTrue(restarted.start()["ready"])
        self.assertIn(voice["name"], self.backend.voices)
        self.assertEqual(self.backend.registrations[-1]["ref_text"], "These are my words.")
        self.assertEqual((restarted.root / "registry.json").stat().st_mode & 0o777, 0o600)

    def test_requires_both_consent_declarations_and_source_integrity(self):
        studio = self.service()
        self.assertTrue(studio.start()["ready"])
        with self.assertRaises(CloneStudioError):
            studio.register(ASSET_ID, "Transcript", False)
        self.assets.metadata["consent_declared"] = False
        with self.assertRaises(CloneStudioError):
            studio.register(ASSET_ID, "Transcript", True)
        self.assets.metadata["consent_declared"] = True
        studio.register(ASSET_ID, "Transcript", True)
        source = self.assets.directory(ASSET_ID) / "audio.wav"
        source.write_bytes(b"changed")
        restarted = self.service()
        self.assertFalse(restarted.start()["ready"])
        self.assertIn("integrity", restarted.status()["reason"].lower())

    def test_delete_confirmation_and_backup_recovery(self):
        studio = self.service()
        studio.start()
        name = studio.register(ASSET_ID, "Transcript", True)["name"]
        with self.assertRaises(CloneStudioError):
            studio.delete(name, "yes")
        studio.delete(name, "DELETE")
        self.assertEqual(studio.voices(), [])
        studio.state_path.write_text("corrupt")
        recovered = self.service()
        self.assertEqual(recovered.voices(), [])
        self.assertEqual(json.loads(recovered.state_path.read_text())["voices"], [])

    def test_backend_must_be_pinned_base_and_loopback_separate(self):
        self.backend.model_id = "qwen-talker-1.7b-customvoice-Q8_0.gguf"
        studio = self.service()
        self.assertFalse(studio.start()["ready"])
        self.assertFalse(studio.status()["model_verified"])
        bad = dict(self.config)
        bad["clone_studio"] = {**self.config["clone_studio"], "base_url": "http://192.168.1.4:8081"}
        with self.assertRaises(ValueError):
            CloneStudio(self.assets, bad)

    def test_default_is_disabled_and_performance_inputs_are_rejected(self):
        config = {"state_dir": str(Path(self.temporary.name) / "disabled"), "tts": {"base_url": ""}}
        disabled = CloneStudio(self.assets, config)
        self.assertFalse(disabled.status()["enabled"])
        self.assertEqual(disabled.status()["reason"], "disabled")
        from voicechat.clone_studio import CloneStudioRouteMixin
        routed = type("Routes", (CloneStudioRouteMixin,), {})()
        routed.app = type("App", (), {"clone_studio": disabled})()
        for field, value in (("instructions", "warm"), ("speed", 1.1), ("temperature", 0.7)):
            with self.subTest(field=field), self.assertRaisesRegex(CloneStudioError, "accepts"):
                routed.clone_studio_speak({"generation_id": "00000000-0000-0000-0000-000000000000",
                                           "text": "Hi", "voice": "vc-" + ASSET_ID,
                                           "language": "English", field: value}, None)

    def test_failed_registration_rolls_back_registry_and_reference_file(self):
        studio = self.service()
        self.assertTrue(studio.start()["ready"])
        self.backend.fail_registration = True
        with self.assertRaises(CloneStudioError):
            studio.register(ASSET_ID, "Private transcript.", True)
        self.assertEqual(studio.voices(), [])
        self.assertEqual(json.loads(studio.state_path.read_text())["voices"], [])
        self.assertEqual(json.loads(studio.backup_path.read_text())["voices"], [])
        self.assertEqual(list(studio.reference_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
