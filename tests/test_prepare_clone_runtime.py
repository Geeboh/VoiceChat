"""Offline guards for the opt-in Qwen Base runtime preparation path."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

SPEC = importlib.util.spec_from_file_location("prepare_clone_runtime", SCRIPTS / "prepare-clone-runtime.py")
prepare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(prepare)


class DownloadResponse:
    def __init__(self, content):
        self.content = content
        self.offset = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size):
        block = self.content[self.offset:self.offset + size]
        self.offset += len(block)
        return block


class CloneRuntimePreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.models = self.root / "models"
        self.models.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def test_base_artifacts_match_pinned_hugging_face_lfs_hashes(self):
        self.assertEqual(prepare.MODEL_FILES, {
            "qwen-talker-1.7b-base-Q8_0.gguf":
                (2079448256, "4b9a33a236908dd9435a42f7a396e38038329d053b704342a6413c08544c4fda"),
            "qwen-tokenizer-12hz-Q8_0.gguf":
                (291150624, "1883beeed99348fc35e23dd225e9082f93f6f8c109330a33d935baa8acdbfd94"),
        })

    def test_cached_base_and_codec_are_verified_without_download(self):
        files = {
            "talker.gguf": b"GGUFbase-talk",
            "codec.gguf": b"GGUFcodec-data",
        }
        manifest = {name: (len(data), hashlib.sha256(data).hexdigest())
                    for name, data in files.items()}
        for name, data in files.items():
            (self.models / name).write_bytes(data)
        with patch.object(prepare, "MODEL_DIR", self.models), \
             patch.object(prepare, "MODEL_FILES", manifest), \
             patch.object(prepare.os, "geteuid", return_value=1000), \
             patch.object(prepare.urllib.request, "urlopen", side_effect=AssertionError("unexpected fetch")):
            prepare.download_models()
        self.assertEqual({path.name for path in self.models.iterdir()}, set(files) | {".voicechat-download.lock"})

    def test_download_is_pinned_bounded_and_published_after_hash_check(self):
        payload = b"GGUFfixture"
        digest = hashlib.sha256(payload).hexdigest()
        filename = "base.gguf"
        response = DownloadResponse(payload)
        with patch.object(prepare, "MODEL_DIR", self.models), \
             patch.object(prepare, "MODEL_FILES", {filename: (len(payload), digest)}), \
             patch.object(prepare.os, "geteuid", return_value=1000), \
             patch.object(prepare.urllib.request, "urlopen", return_value=response) as urlopen:
            prepare.download_models()
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url,
                         f"https://huggingface.co/Serveurperso/Qwen3-TTS-GGUF/resolve/{prepare.MODEL_REV}/{filename}")
        self.assertEqual((self.models / filename).read_bytes(), payload)
        self.assertEqual(list(self.models.glob(f".{filename}.*")), [])

    def test_oversized_download_is_not_published(self):
        payload = b"GGUF-toolong"
        filename = "base.gguf"
        with patch.object(prepare, "MODEL_DIR", self.models), \
             patch.object(prepare, "MODEL_FILES", {filename: (8, hashlib.sha256(b"GGUFdata").hexdigest())}), \
             patch.object(prepare.os, "geteuid", return_value=1000), \
             patch.object(prepare.urllib.request, "urlopen", return_value=DownloadResponse(payload)):
            with self.assertRaisesRegex(RuntimeError, "exceeds"):
                prepare.download_models()
        self.assertFalse((self.models / filename).exists())
        self.assertEqual(list(self.models.glob(f".{filename}.*")), [])

    def test_binary_reuse_requires_exact_pinned_runtime_receipt(self):
        runtime = self.root / "runtime"
        runtime.mkdir()
        binary = runtime / "tts-server"
        binary.write_bytes(b"validated binary")
        source_config = self.root / "tts-runtime.json"
        source_config.write_text(json.dumps({
            "managed_by": "Geeboh/VoiceChat",
            "source_commit": prepare.SOURCE_REV,
            "ggml_commit": prepare.GGML_REV,
            "model_revision": prepare.MODEL_REV,
            "binary": str(binary),
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "cmake_options": ["-DGGML_VULKAN=ON"],
        }))
        with patch.object(prepare, "RUNTIME_DIR", runtime), \
             patch.object(prepare, "BINARY", binary), \
             patch.object(prepare, "SOURCE_CONFIG", source_config), \
             patch.object(prepare, "trusted_root_directory"), \
             patch.object(prepare, "trusted_file"):
            receipt = prepare.verify_binary()
            source_config.write_text(json.dumps({"source_commit": "0" * 40}))
            with self.assertRaisesRegex(RuntimeError, "validated pinned"):
                prepare.verify_binary()
        self.assertEqual(receipt["bytes"], len(b"validated binary"))
        self.assertEqual(receipt["sha256"], hashlib.sha256(b"validated binary").hexdigest())


    def test_unit_is_separate_and_not_enabled_or_started_by_template(self):
        unit = (ROOT / "deploy/systemd/voicechat-tts-base.service").read_text()
        self.assertIn("User=voice", unit)
        self.assertIn("--host 127.0.0.1 --port 8082", unit)
        self.assertIn("qwen-talker-1.7b-base-Q8_0.gguf", unit)
        self.assertIn("voicechat-tts-base", unit)
        self.assertNotIn("qwen-talker-1.7b-customvoice", unit)
        self.assertNotIn("systemctl enable", unit)
        self.assertNotIn("systemctl start", unit)

    def test_non_loopback_config_is_rejected_before_artifact_access(self):
        with self.assertRaisesRegex(ValueError, "loopback endpoint"):
            prepare.validate_config({"managed_by": "Geeboh/VoiceChat", "schema_version": 1,
                                    "runtime": "qwentts.cpp-base-clone", "source_commit": prepare.SOURCE_REV,
                                    "ggml_commit": prepare.GGML_REV, "model_revision": prepare.MODEL_REV,
                                    "host": "0.0.0.0", "port": 8082,
                                    "device": "Vulkan0", "mesa_device_select": "1002:731f!",
                                    "alias": "qwen3-tts-base"})


if __name__ == "__main__":
    unittest.main()
