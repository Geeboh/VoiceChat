"""Fixture checks for runtime integrity and streaming protocol guards.

These tests do not compile qwentts or certify GPU performance.
"""
import copy
from email.message import Message
import hashlib
import importlib.util
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import runtime_prepare as prepare


def load_script(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


launch = load_script("tts_launch_test", "tts-launch.py")
warm = load_script("warm_tts_test", "warm-tts.py")

GPU = """GPU0:
 vendorID = 0x1002
 deviceID = 0x731f
 deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
 deviceName = AMD Radeon RX 5700 XT (RADV NAVI10)
"""
CPU = """GPU1:
 vendorID = 0x10005
 deviceID = 0x0000
 deviceType = PHYSICAL_DEVICE_TYPE_CPU
 deviceName = llvmpipe (LLVM)
"""


class RuntimeGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()

    def tearDown(self):
        self.temp.cleanup()

    def test_model_integrity_rejects_same_size_tamper_and_wrong_magic(self):
        path = self.root / "model.gguf"
        original = b"GGUF\x00\x01test-data"
        digest = hashlib.sha256(original).hexdigest()
        path.write_bytes(original)
        prepare.verify_model(path, len(original), digest)
        path.write_bytes(original[:-1] + b"z")
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            prepare.verify_model(path, len(original), digest)
        path.write_bytes(b"FAIL" + original[4:])
        with self.assertRaisesRegex(RuntimeError, "GGUF"):
            prepare.verify_model(path, len(original), hashlib.sha256(path.read_bytes()).hexdigest())

    def test_model_link_is_rejected_and_target_preserved(self):
        target = self.root / "target"
        target.write_bytes(b"GGUFdata")
        link = self.root / "model.gguf"
        link.symlink_to(target)
        with self.assertRaises(RuntimeError):
            prepare.verify_model(link, 8, hashlib.sha256(target.read_bytes()).hexdigest())
        self.assertEqual(target.read_bytes(), b"GGUFdata")

    def test_directory_ancestor_symlink_is_rejected(self):
        real = self.root / "real"
        real.mkdir()
        link = self.root / "alias"
        link.symlink_to(real, target_is_directory=True)
        with self.assertRaises(RuntimeError):
            prepare.real_directory(link / "child", create=True)
        self.assertFalse((real / "child").exists())

    def test_vulkan_requires_exactly_one_selected_radeon(self):
        prepare.verify_vulkan_summary(GPU)
        for invalid in (CPU, GPU + CPU, GPU + GPU, GPU.replace("0x731f", "0x744c"), ""):
            with self.subTest(invalid=invalid):
                with self.assertRaises(RuntimeError):
                    prepare.verify_vulkan_summary(invalid)

    def test_port_collision_probe_never_takes_over_listener(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            self.assertFalse(prepare.port_available(port))
            self.assertEqual(listener.getsockname()[1], port)

    def test_closed_server_connections_do_not_block_restart_probe(self):
        # Force the server endpoint to actively close first, leaving TIME_WAIT.
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            with socket.create_connection(("127.0.0.1", port), timeout=2) as client:
                accepted, _ = listener.accept()
                with accepted:
                    accepted.shutdown(socket.SHUT_WR)
                    self.assertEqual(client.recv(1), b"")
                    client.shutdown(socket.SHUT_WR)
                    self.assertEqual(accepted.recv(1), b"")
        self.assertTrue(prepare.port_available(port))

    def test_busy_lifecycle_lock_prevents_reading_mutable_install_state(self):
        # A concurrent updater/uninstaller owns the lock. No account, current
        # release, runtime config, or worker/socket decision may be cached first.
        with mock.patch.object(prepare.sys, "argv", ["runtime_prepare.py", "--skip-packages", "--install-service"]), \
             mock.patch.object(prepare.os, "geteuid", return_value=0), \
             mock.patch.object(prepare.Path, "exists", return_value=False), \
             mock.patch.object(prepare.Path, "is_dir", return_value=True) as directory, \
             mock.patch.object(prepare.Path, "read_text", return_value='ID=ubuntu\nVERSION_ID="24.04"\n'), \
             mock.patch.object(prepare.os, "open", return_value=123), \
             mock.patch.object(prepare.os, "fdopen"), \
             mock.patch.object(prepare.fcntl, "flock", side_effect=BlockingIOError("busy")), \
             mock.patch.object(prepare.pwd, "getpwnam") as account, \
             mock.patch.object(prepare, "trusted_root_directory") as trusted, \
             mock.patch.object(prepare, "owned_service_running") as worker, \
             mock.patch.object(prepare, "port_available") as port:
            with self.assertRaises(BlockingIOError):
                prepare.main()
        account.assert_not_called()
        directory.assert_not_called()
        trusted.assert_not_called()
        worker.assert_not_called()
        port.assert_not_called()

    def test_dirty_and_untracked_source_refused(self):
        with mock.patch.object(prepare, "run", return_value="?? injected.cmake\n") as run:
            with self.assertRaisesRegex(RuntimeError, "untracked"):
                prepare.checkout_clean(self.root)
            self.assertIn("--untracked-files=all", run.call_args.args[0])

    def test_experimental_environment_never_leaks_from_parent(self):
        cfg = {"mesa_device_select": "1002:731f!", "memory_priority": False,
               "allow_graphics_queue": True}
        with mock.patch.dict(launch.os.environ, {"GGML_VK_PREFER_HOST_MEMORY": "1",
                                               "GGML_VK_ENABLE_MEMORY_PRIORITY": "1"}, clear=True):
            env = launch.environment(cfg)
        self.assertNotIn("GGML_VK_PREFER_HOST_MEMORY", env)
        self.assertNotIn("GGML_VK_ENABLE_MEMORY_PRIORITY", env)
        self.assertEqual(env["GGML_VK_ALLOW_GRAPHICS_QUEUE"], "1")
        self.assertEqual(env["MESA_VK_DEVICE_SELECT"], "1002:731f!")

    def fixture_runtime(self):
        runtime_root = self.root / "runtime"
        binary = runtime_root / prepare.SOURCE_REV / "tts-server"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"fixture binary, never executed")
        models = self.root / "models"
        model_dir = models / prepare.MODEL_REV
        model_dir.mkdir(parents=True)
        entries = {}
        for index, filename in enumerate(prepare.MODEL_FILES):
            data = b"GGUF" + bytes([index]) + b"fixture-model"
            (model_dir / filename).write_bytes(data)
            entries[filename] = (len(data), hashlib.sha256(data).hexdigest())
        cfg = {"managed_by": "Geeboh/VoiceChat", "schema_version": 1,
               "binary": str(binary), "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
               "source_commit": prepare.SOURCE_REV, "ggml_commit": prepare.GGML_REV,
               "model_revision": prepare.MODEL_REV, "host": "127.0.0.1", "port": 8080,
               "device": "Vulkan0", "mesa_device_select": "1002:731f!",
               "model": str(model_dir / "qwen-talker-1.7b-customvoice-Q8_0.gguf"),
               "codec": str(model_dir / "qwen-tokenizer-12hz-Q8_0.gguf"),
               "model_files": [{"filename": name, "bytes": pair[0], "sha256": pair[1]}
                               for name, pair in entries.items()]}
        return cfg, entries, runtime_root, models

    def test_launcher_pins_revision_models_binary_and_selector(self):
        cfg, entries, runtimes, models = self.fixture_runtime()
        with mock.patch.object(launch, "MODEL_FILES", entries):
            self.assertEqual(launch.validate_runtime(cfg, verify_hashes=True,
                             runtime_root=runtimes, model_root=models), Path(cfg["binary"]))
            for key, value in [("source_commit", "f" * 40), ("host", "0.0.0.0"),
                               ("mesa_device_select", "10005:0000!"), ("memory_priority", "false")]:
                changed = dict(cfg, **{key: value})
                with self.subTest(key=key), self.assertRaises(ValueError):
                    launch.validate_runtime(changed, runtime_root=runtimes, model_root=models)
            changed = copy.deepcopy(cfg)
            changed["model_files"][0]["sha256"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "manifest"):
                launch.validate_runtime(changed, runtime_root=runtimes, model_root=models)
            Path(cfg["binary"]).write_bytes(b"changed binary")
            with self.assertRaisesRegex(ValueError, "checksum"):
                launch.validate_runtime(cfg, runtime_root=runtimes, model_root=models)

    def test_readiness_write_is_atomic_and_refuses_symlink(self):
        path = self.root / "ready.json"
        warm.write_report(path, {"status": "warmed"})
        self.assertEqual(json.loads(path.read_text()), {"status": "warmed"})
        self.assertEqual(list(self.root.glob(".tts-ready-*")), [])
        link = self.root / "linked.json"
        link.symlink_to(path)
        with self.assertRaises(RuntimeError):
            warm.write_report(link, {"status": "wrong"})
        self.assertEqual(json.loads(path.read_text())["status"], "warmed")


class PCMResponse:
    def __init__(self, blocks, content_type="audio/pcm"):
        self.blocks = iter(blocks)
        self.headers = Message()
        self.headers["Content-Type"] = content_type

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read1(self, size):
        return next(self.blocks, b"")

    def read(self, size):
        raise AssertionError("Buffered reads distort first available PCM timing")


class WarmupProtocolTests(unittest.TestCase):
    def test_pcm_streaming_and_exact_request_contract(self):
        response = PCMResponse([b"\0\0", b"\1\0"])
        with mock.patch.object(warm.urllib.request, "urlopen", return_value=response) as open_url:
            report = warm.warm_trial("http://127.0.0.1:8080", "Hello.", "Warm, relaxed.")
        payload = json.loads(open_url.call_args.args[0].data)
        self.assertEqual(payload["instructions"], "Warm, relaxed.")
        self.assertEqual(payload["response_format"], "pcm")
        self.assertNotIn("stream", payload)
        self.assertAlmostEqual(report["audio_seconds"], 4 / 48000)
        self.assertIsNotNone(report["first_pcm_ms"])

    def test_non_audio_empty_and_incomplete_pcm_rejected(self):
        for response in (PCMResponse([b"{}"], "application/json"), PCMResponse([]), PCMResponse([b"\0"])):
            with self.subTest(response=response), mock.patch.object(warm.urllib.request, "urlopen", return_value=response):
                with self.assertRaises(RuntimeError):
                    warm.warm_trial("http://127.0.0.1:8080", "Hello.", "Warm.")


if __name__ == "__main__":
    unittest.main()
