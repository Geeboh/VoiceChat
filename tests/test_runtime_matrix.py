"""Fixture-only guards for the finite runtime matrix runner."""
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "runtime_matrix.py"
spec = importlib.util.spec_from_file_location("runtime_matrix_test", SCRIPT)
matrix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(matrix)


class PCMResponse:
    def __init__(self, chunks, content_type="audio/pcm"):
        self.chunks = iter(chunks)
        self.headers = type("Headers", (), {"get_content_type": lambda self: content_type})()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read1(self, size):
        return next(self.chunks, b"")



class RuntimeMatrixTests(unittest.TestCase):
    def test_combined_requires_each_comparable_cold_and_warm_sample_to_improve(self):
        trials = [{"trial": label, "realtime_factor": 1.0, "first_pcm_ms": 100}
                  for label in ("short_cold", "short_warm", "long_warm_a", "long_warm_b")]
        baseline = {"status": "measured", "runtime_device_selection_observed": True,
                    "hardware_activity_observed": True, "valid_nonzero_pcm_observed": True,
                    "trials": trials}
        improved = {"status": "measured", "runtime_device_selection_observed": True,
                    "hardware_activity_observed": True, "valid_nonzero_pcm_observed": True,
                    "trials": [{**trial, "realtime_factor": 0.8, "first_pcm_ms": 90}
                               for trial in trials]}
        self.assertTrue(matrix.supports_combined(improved, baseline))
        regressed = {**improved, "trials": [{**trial, "first_pcm_ms": 110}
            if trial["trial"] == "long_warm_b" else trial for trial in improved["trials"]]}
        self.assertFalse(matrix.supports_combined(regressed, baseline))
    def test_worker_environment_clears_inherited_experiment_flags(self):
        with mock.patch.dict(os.environ, {"GGML_VK_ENABLE_MEMORY_PRIORITY": "0",
                                         "GGML_VK_ALLOW_GRAPHICS_QUEUE": "1",
                                         "MESA_VK_DEVICE_SELECT": "wrong"}, clear=False):
            baseline = matrix.worker_environment({})
            queued = matrix.worker_environment(matrix.PROFILES["queue"])
        self.assertNotIn("GGML_VK_ENABLE_MEMORY_PRIORITY", baseline)
        self.assertNotIn("GGML_VK_ALLOW_GRAPHICS_QUEUE", baseline)
        self.assertEqual(queued["GGML_VK_ALLOW_GRAPHICS_QUEUE"], "1")
        self.assertEqual(queued["MESA_VK_DEVICE_SELECT"], "1002:731f!")

    def test_worker_command_uses_only_pinned_arguments_and_selected_loopback_port(self):
        command = matrix.worker_command({"model": "/pinned/model.gguf", "codec": "/pinned/codec.gguf"},
                                        Path("/pinned/tts-server"), 18765)
        self.assertEqual(command, ["/pinned/tts-server", "--model", "/pinned/model.gguf",
            "--codec", "/pinned/codec.gguf", "--device", "Vulkan0", "--alias",
            "qwen3-tts-customvoice", "--lang", "English", "--host", "127.0.0.1",
            "--port", "18765", "--max-batch", "1"])

    def test_pcm_trial_requires_nonempty_even_pcm_and_reports_rtf(self):
        with mock.patch.object(matrix.urllib.request, "urlopen", return_value=PCMResponse([b"\x01\x02"])):
            result = matrix.pcm_request("http://127.0.0.1:12345", "fixed text")
        self.assertEqual(result["pcm_bytes"], 2)
        self.assertGreaterEqual(result["first_pcm_ms"], 0)
        self.assertGreater(result["realtime_factor"], 0)
        with mock.patch.object(matrix.urllib.request, "urlopen", return_value=PCMResponse([b"\x00\x00"])):
            with self.assertRaisesRegex(RuntimeError, "only zero-valued PCM"):
                matrix.pcm_request("http://127.0.0.1:12345", "fixed text")
        with mock.patch.object(matrix.urllib.request, "urlopen", return_value=PCMResponse([b"\x01"])):
            with self.assertRaisesRegex(RuntimeError, "complete non-empty PCM16"):
                matrix.pcm_request("http://127.0.0.1:12345", "fixed text")
        with mock.patch.object(matrix.urllib.request, "urlopen", return_value=PCMResponse([b"\x01\x02"], "audio/wav")):
            with self.assertRaisesRegex(RuntimeError, "non-PCM"):
                matrix.pcm_request("http://127.0.0.1:12345", "fixed text")

    def test_private_report_directory_rejects_shared_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chmod(tmp, 0o755)
            with self.assertRaisesRegex(ValueError, "deny group/other"):
                matrix.checked_report_dir(Path(tmp))

    def test_controlled_worker_runs_full_profile_then_is_reaped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            os.chmod(root, 0o700)
            executable = root / "controlled-worker"
            executable.write_text("""#!/usr/bin/env python3
import json, time
from http.server import BaseHTTPRequestHandler, HTTPServer
print('Vulkan0 selected AMD 1002:731f RX 5700 XT', flush=True)
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  if self.path == '/health': body = json.dumps({'status':'ok'})
  elif self.path == '/v1/models': body = json.dumps({'data':[{'id':'qwen3-tts-customvoice'}]})
  else: body = json.dumps({'voices':[{'name':'Ryan'},{'name':'Serena'}]})
  body = body.encode()
  self.send_response(200); self.send_header('Content-Type','application/json')
  self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
 def do_POST(self):
  self.rfile.read(int(self.headers.get('Content-Length', '0')))
  time.sleep(0.16)
  body = bytes([1, 0]) * 1920
  self.send_response(200); self.send_header('Content-Type','audio/pcm')
  self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
 def log_message(self,*args): pass
HTTPServer(('127.0.0.1', int(__import__('sys').argv[__import__('sys').argv.index('--port')+1])), H).serve_forever()
""")
            executable.chmod(0o700)
            children = []
            original_popen = matrix.subprocess.Popen
            def capture(*args, **kwargs):
                process = original_popen(*args, **kwargs)
                children.append(process)
                return process
            device = {"scope": "device-wide", "vram_used_bytes": 1,
                      "vram_total_bytes": 8 * 1024**3, "gpu_busy_percent": 10}
            config = {"model": "/unused/model", "codec": "/unused/codec",
                      "binary_sha256": "controlled-hash",
                      "model_files": [{"filename": "model", "sha256": "controlled-hash"},
                                      {"filename": "codec", "sha256": "controlled-hash"}]}
            with (
                mock.patch.object(matrix, "gpu_stats", side_effect=lambda: {
                    **device, "vram_used_bytes": 7 if children and children[0].poll() is not None else 10,
                    "gtt_used_bytes": 17 if children and children[0].poll() is not None else 20}),
                mock.patch.object(matrix, "IDLE_SECONDS", 0),
                mock.patch.object(matrix, "worker_command",
                    side_effect=lambda cfg, binary, port: [str(executable), "--port", str(port)]),
                mock.patch.object(matrix.LAUNCHER, "validate_runtime", return_value=executable),
                mock.patch.object(matrix, "sha256_file", return_value="controlled-hash"),
                mock.patch.object(matrix.subprocess, "Popen", side_effect=capture),
            ):
                result = matrix.run_profile("fixture", {}, config, executable, root,
                                            time.monotonic() + 15)
            self.assertEqual(result["status"], "measured", result)
            self.assertEqual(result["trial_count"], matrix.MAX_PROFILE_TRIALS)
            self.assertIn("serena", [trial.get("voice") for trial in result["trials"]])
            self.assertTrue(all(trial["nonzero_pcm_samples"] for trial in result["trials"]
                                if "pcm_bytes" in trial))
            self.assertTrue(result["cleanup"]["worker_stopped"])
            self.assertTrue(result["cleanup"]["log_capture_finished"])
            after_exit = result["cleanup"]["device_after_worker_exit"]
            self.assertEqual((after_exit["vram_used_bytes"], after_exit["gtt_used_bytes"]), (7, 17))
            self.assertEqual(result["gpu_after"]["vram_used_bytes"], 10)
            self.assertEqual(len(children), 1)
            self.assertIsNotNone(children[0].poll())

    def test_unknown_device_selection_fails_closed_and_reaps_owned_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            os.chmod(root, 0o700)
            executable = root / "controlled-worker"
            executable.write_text("""#!/usr/bin/env python3
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
print('Vulkan0', flush=True)
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  if self.path == '/health': body = json.dumps({'status':'ok'})
  elif self.path == '/v1/models': body = json.dumps({'data':[{'id':'qwen3-tts-customvoice'}]})
  else: body = json.dumps({'voices':[{'name':'Ryan'},{'name':'Serena'}]})
  body = body.encode()
  self.send_response(200); self.send_header('Content-Type','application/json')
  self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
 def log_message(self,*args): pass
HTTPServer(('127.0.0.1', int(__import__('sys').argv[__import__('sys').argv.index('--port')+1])), H).serve_forever()
""")
            executable.chmod(0o700)
            config = {"model": "/unused/model", "codec": "/unused/codec"}
            children = []
            original_popen = matrix.subprocess.Popen
            def capture(*args, **kwargs):
                process = original_popen(*args, **kwargs)
                children.append(process)
                return process
            with mock.patch.object(matrix, "gpu_stats", return_value={
                    "scope": "device-wide", "vram_used_bytes": 1, "vram_total_bytes": 8 * 1024**3}), \
                 mock.patch.object(matrix, "worker_command",
                     side_effect=lambda cfg, binary, port: [str(executable), "--port", str(port)]), \
                 mock.patch.object(matrix.LAUNCHER, "validate_runtime", return_value=executable), \
                 mock.patch.object(matrix, "sha256_file", return_value="controlled-hash"), \
                 mock.patch.object(matrix.subprocess, "Popen", side_effect=capture):
                result = matrix.run_profile("fixture", {}, {**config, "binary_sha256": "controlled-hash"},
                                            executable, root, time.monotonic() + 10)
            self.assertEqual(result["status"], "failed")
            self.assertIn("did not identify the pinned Radeon", result["error"])
            self.assertTrue(result["cleanup"]["worker_stopped"])
            self.assertTrue(result["cleanup"]["log_capture_finished"], result)
            self.assertEqual(result["trials"], [])
            self.assertEqual(len(children), 1)
            self.assertIsNotNone(children[0].poll())


if __name__ == "__main__":
    unittest.main()
