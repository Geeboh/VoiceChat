"""Regression checks for transport boundaries and uploaded audio containment."""
import io
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from voicechat.assets import AssetError, Assets, open_regular, probe
from voicechat.backends import BackendError, RequestToken, Response


class EndpointHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.seen_host = self.headers["Host"]
        if self.path == "/slow":
            try:
                self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nX-Slow: ")
                self.wfile.flush()
                for _ in range(30):
                    time.sleep(0.03)
                    self.wfile.write(b"a")
                    self.wfile.flush()
                self.wfile.write(b"\r\n\r\n{}")
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")


class TransportBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), EndpointHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def test_dns_is_not_resolved_again_after_private_address_check(self):
        address = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", self.server.server_port))]
        rebound = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", 80))]
        with patch("socket.getaddrinfo", side_effect=[address, rebound]) as resolver:
            response = Response(f"http://private.example:{self.server.server_port}", "/", b"{}", RequestToken(), 2)
            self.assertEqual(b"".join(response.chunks(100)), b"{}")
            self.assertEqual(resolver.call_count, 1)
        self.assertEqual(self.server.seen_host, f"private.example:{self.server.server_port}")

    def test_total_deadline_stops_trickled_http_headers(self):
        started = time.monotonic()
        with self.assertRaises(BackendError):
            Response(f"http://127.0.0.1:{self.server.server_port}", "/slow", b"{}", RequestToken(), 0.12)
        self.assertLess(time.monotonic() - started, 0.7)


class AssetBoundaryTests(unittest.TestCase):
    def test_fifo_manifest_is_rejected_without_waiting_for_writer(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            os.mkfifo(path)
            outcome = []

            def read_fifo():
                try:
                    open_regular(path)
                except AssetError:
                    outcome.append("rejected")

            worker = threading.Thread(target=read_fifo, daemon=True)
            worker.start()
            worker.join(1)
            self.assertFalse(worker.is_alive(), "asset metadata read blocked on a FIFO")
            self.assertEqual(outcome, ["rejected"])

    def test_symlink_ancestor_is_rejected_before_creating_namespace(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "outside").mkdir()
            (root / "link").symlink_to(root / "outside", target_is_directory=True)
            with self.assertRaises(AssetError):
                Assets(root / "link" / "new-assets")
            self.assertFalse((root / "outside" / "new-assets").exists())

    def test_namespace_symlink_replacement_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            assets = Assets(root / "assets")
            (root / "outside").mkdir()
            (assets.root / "active").rmdir()
            (assets.root / "active").symlink_to(root / "outside", target_is_directory=True)
            with self.assertRaises(AssetError):
                assets.inventory()

    @staticmethod
    def wav(seconds=0.1):
        output = io.BytesIO()
        with wave.open(output, "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(24000)
            stream.writeframes(b"\0\0" * int(24000 * seconds))
        return output.getvalue()

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_playlist_cannot_fetch_another_local_audio_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "private.wav").write_bytes(self.wav())
            playlist = root / "uploaded.wav"
            playlist.write_text("ffconcat version 1.0\nfile 'private.wav'\nduration 0.1\n")
            # The valid playlist can otherwise demux the other local audio file.
            raw = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-of", "json", str(playlist)],
                                 check=True, capture_output=True, timeout=10).stdout
            self.assertEqual(json.loads(raw)["format"]["format_name"], "concat")
            with self.assertRaises(AssetError):
                probe(playlist, 600)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_mislabeled_audio_is_not_archived_or_transcribed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            assets = Assets(root / "assets")
            with self.assertRaisesRegex(AssetError, "filename extension"):
                assets.import_audio(self.wav(), "reference.flac")
            self.assertEqual(assets.inventory()["active"], [])
            with self.assertRaisesRegex(AssetError, "filename extension"):
                assets.stt_wav(self.wav(), ".webm", root)
            self.assertFalse((root / "normalized.wav").exists())

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_stt_decode_limit_does_not_trust_reported_duration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            assets = Assets(root / "assets", max_seconds=1)
            output = root / "work"
            output.mkdir()
            with patch("voicechat.assets.probe", return_value={"duration_seconds": 0.1}):
                normalized = assets.stt_wav(self.wav(2), ".wav", output)
            with wave.open(io.BytesIO(normalized), "rb") as wav:
                self.assertEqual(wav.getframerate(), 16000)
                self.assertEqual(wav.getnchannels(), 1)
                self.assertLessEqual(wav.getnframes(), 16000)
            self.assertLessEqual(len(normalized), 32000 + 4096)


    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_probe_uses_packet_duration_for_browser_webm(self):
        fixture = ROOT / "tests" / "fixtures" / "mediarecorder-opus-no-duration.webm.b64"
        with tempfile.TemporaryDirectory() as directory:
            webm = Path(directory) / "browser.webm"
            webm.write_bytes(base64.b64decode(fixture.read_bytes().strip(), validate=True))
            info = probe(webm, 600)
        self.assertGreater(info["duration_seconds"], 1.2)
        self.assertLess(info["duration_seconds"], 1.5)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_probe_rejects_durationless_webm_over_limit_with_duration_error(self):
        fixture = ROOT / "tests" / "fixtures" / "mediarecorder-opus-no-duration.webm.b64"
        with tempfile.TemporaryDirectory() as directory:
            webm = Path(directory) / "browser.webm"
            webm.write_bytes(base64.b64decode(fixture.read_bytes().strip(), validate=True))
            with self.assertRaisesRegex(AssetError, "Audio must be mono/stereo and within the configured duration limit"):
                probe(webm, 1)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_stt_normalizes_browser_webm_without_container_duration(self):
        fixture = ROOT / "tests" / "fixtures" / "mediarecorder-opus-no-duration.webm.b64"
        body = base64.b64decode(fixture.read_bytes().strip(), validate=True)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "work"
            output.mkdir()
            wav = Assets(root / "assets", max_seconds=600).stt_wav(body, ".webm", output)
        with wave.open(io.BytesIO(wav), "rb") as stream:
            self.assertEqual((stream.getnchannels(), stream.getsampwidth(), stream.getframerate()), (1, 2, 16000))
            self.assertGreater(stream.getnframes(), 1.2 * 16000)
            self.assertLess(stream.getnframes(), 1.5 * 16000)

class CaptureLogicTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is needed for JavaScript callback regression checks")
    def test_microphone_permission_and_stale_callbacks_honor_stop(self):
        result = subprocess.run([shutil.which("node"), str(ROOT / "tests" / "capture-regression.cjs")],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
