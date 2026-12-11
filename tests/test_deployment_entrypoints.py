"""Deployment regressions: clean restarts and no immutable-release bytecode."""
import copy
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from voicechat.config import DEFAULTS
from voicechat.server import Application, Server
from lifecycle import verify_source


class RestartTests(unittest.TestCase):
    def test_immediate_http_restart_and_live_listener_rejection(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = copy.deepcopy(DEFAULTS)
            config["access_token"] = "x" * 32
            config["audio_dir"] = str(Path(temporary) / "assets")
            config["state_dir"] = str(Path(temporary) / "state")
            app = Application(config)
            port = 0
            for iteration in range(2):
                server = Server(("127.0.0.1", port), app)
                port = server.server_port
                thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
                thread.start()
                try:
                    with self.assertRaises(OSError):
                        Server(("127.0.0.1", port), app)
                    with socket.create_connection(("127.0.0.1", port), timeout=2) as client:
                        client.sendall(b"GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
                        body = b""
                        while chunk := client.recv(65536):
                            body += chunk
                        self.assertIn(b'"application": "voicechat"', body)
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(2)


class ImmutableEntrypointTests(unittest.TestCase):
    def test_supported_entrypoints_do_not_write_release_bytecode(self):
        with tempfile.TemporaryDirectory() as temporary:
            release = Path(temporary) / "release"
            release.mkdir()
            for name in ("src", "scripts"):
                shutil.copytree(ROOT / name, release / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            for name in ("bootstrap.sh", "VERSION", "config/config.example.json", "deploy/systemd/voicechat.service"):
                output = release / name
                output.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, output)
            files = sorted(path for path in release.rglob("*") if path.is_file())
            (release / "MANIFEST.sha256").write_text("".join(hashlib.sha256(path.read_bytes()).hexdigest() + "  " + path.relative_to(release).as_posix() + "\n" for path in files))
            before = verify_source(release)
            env = dict(os.environ)
            env.pop("PYTHONDONTWRITEBYTECODE", None)
            env.pop("PYTHONPYCACHEPREFIX", None)
            for script in ("prepare-stt.py", "tts-launch.py", "stt-launch.py", "configure-https.py", "lifecycle.py", "runtime_prepare.py", "package.py", "validate_package.py", "proxmox_create.py"):
                with self.subTest(script=script):
                    result = subprocess.run([sys.executable, str(release / "scripts" / script), "--help"], cwd=release, env=env, capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertFalse(list(release.rglob("__pycache__")), script)
            # The documented module/service self-check sets the environment before
            # Python imports the package itself, including __init__.py.
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PYTHONPATH"] = str(release / "src")
            result = subprocess.run([sys.executable, "-m", "voicechat", "--self-check"], cwd=release, env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(list(release.rglob("__pycache__")))
            self.assertEqual(verify_source(release), before)


if __name__ == "__main__":
    unittest.main()
