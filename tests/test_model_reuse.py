import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("runtime_prepare", ROOT / "scripts/runtime_prepare.py")
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


class ModelReuse(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.family = Path(self.tmp.name) / "family"
        self.old = self.family / ("a" * 40)
        self.new = self.family / ("b" * 40)
        self.old.mkdir(parents=True)
        self.new.mkdir()
        self.data = b"GGUF" + b"retained-weight" * 100
        self.digest = hashlib.sha256(self.data).hexdigest()
        self.name = "model.gguf"
        self.old_file = self.old / self.name
        self.old_file.write_bytes(self.data)

    def test_native_download_path_adopts_retained_model_without_network(self):
        with patch.object(runtime, "MODEL_DIR", self.new), patch.object(runtime, "MODEL_FILES", {self.name: (len(self.data), self.digest)}), patch.object(runtime.os, "geteuid", return_value=1000), patch.object(runtime.urllib.request, "urlopen", side_effect=AssertionError("network must not be used")):
            runtime.download_models()
        destination = self.new / self.name
        self.assertEqual(destination.read_bytes(), self.data)
        self.assertNotEqual(self.old_file.stat().st_ino, destination.stat().st_ino)
        destination.write_bytes(b"new")
        self.assertEqual(self.old_file.read_bytes(), self.data)

    def test_native_stt_download_path_also_reuses_without_network(self):
        with patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
            stt_spec = importlib.util.spec_from_file_location("prepare_stt", ROOT / "scripts/prepare-stt.py")
            stt = importlib.util.module_from_spec(stt_spec)
            stt_spec.loader.exec_module(stt)
        with patch.object(stt, "MODEL_DIR", self.new), patch.object(stt, "MODELS", {"base.en": (self.name, len(self.data), self.digest)}), patch.object(stt.os, "geteuid", return_value=1000), patch.object(stt.urllib.request, "urlopen", side_effect=AssertionError("network must not be used")):
            stt.download_weight("base.en")
        self.assertEqual((self.new / self.name).read_bytes(), self.data)

    def test_wrong_same_size_retained_content_not_adopted(self):
        self.old_file.write_bytes(b"x" * len(self.data))
        self.assertFalse(runtime.adopt_retained_model(self.new / self.name, len(self.data), self.digest))
        self.assertEqual(list(self.new.iterdir()), [])
        self.assertEqual(self.old_file.read_bytes(), b"x" * len(self.data))

    def test_resolves_exact_shared_cas_and_leaves_original_protected(self):
        cache = Path(self.tmp.name) / "cache"
        address = cache / "objects" / self.digest[:2] / self.digest
        address.parent.mkdir(parents=True)
        address.write_bytes(self.data)
        self.old_file.unlink()
        with patch.dict(os.environ, {"EMBERCACHE_RESOURCE_ROOT": str(cache)}):
            self.assertTrue(runtime.adopt_retained_model(self.new / self.name, len(self.data), self.digest))
        self.assertEqual(address.read_bytes(), self.data)


if __name__ == "__main__":
    unittest.main()
