"""CPU STT installer/profile tests; no real speech-quality benchmark."""
import importlib.util
import io
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import wave

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))


def script(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


prepare = script("stt_prepare_tests", "prepare-stt.py")
launch = script("stt_launch_tests", "stt-launch.py")


class STTTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()

    def tearDown(self):
        self.temp.cleanup()

    def test_prepare_rejects_unmounted_model_store_before_package_changes(self):
        args = prepare.argparse.Namespace(local_test_model_store=False)
        with mock.patch.object(prepare.os, "geteuid", return_value=0), \
                mock.patch.object(prepare.Path, "exists", return_value=False), \
                mock.patch.object(prepare.os.path, "ismount", return_value=False), \
                mock.patch.object(prepare.subprocess, "run") as run, \
                mock.patch.object(prepare, "real_directory") as real_directory:
            with self.assertRaisesRegex(RuntimeError, "Mount the shared model array"):
                prepare.prepare(args)
        run.assert_not_called()
        real_directory.assert_not_called()

    def test_local_model_store_requires_kvm_or_qemu_outside_containers(self):
        for vm in ("kvm", "qemu"):
            with self.subTest(vm=vm), mock.patch.object(
                    prepare.subprocess, "run",
                    side_effect=[subprocess.CompletedProcess([], 0, vm + "\n"),
                                 subprocess.CompletedProcess([], 1, "none\n")]) as run:
                prepare.validate_model_store(True)
            self.assertEqual([call.args[0] for call in run.call_args_list],
                             [["systemd-detect-virt", "--vm"],
                              ["systemd-detect-virt", "--container"]])
        for vm, container in (("xen", "none"), ("kvm", "docker")):
            with self.subTest(vm=vm, container=container), mock.patch.object(
                    prepare.subprocess, "run",
                    side_effect=[subprocess.CompletedProcess([], 0, vm),
                                 subprocess.CompletedProcess([], 0, container)]):
                with self.assertRaisesRegex(RuntimeError, "requires a KVM/QEMU VM"):
                    prepare.validate_model_store(True)

    def test_local_model_store_rejects_unexpected_container_detector_status(self):
        with mock.patch.object(
                prepare.subprocess, "run",
                side_effect=[subprocess.CompletedProcess([], 0, "kvm\n"),
                             subprocess.CompletedProcess([], 2, "none\n")]):
            with self.assertRaisesRegex(RuntimeError, "requires a KVM/QEMU VM"):
                prepare.validate_model_store(True)


    def test_local_model_store_rejects_virtualization_detection_failure(self):
        with mock.patch.object(prepare.subprocess, "run",
                               side_effect=subprocess.CalledProcessError(1, "systemd-detect-virt")):
            with self.assertRaisesRegex(RuntimeError, "Cannot verify local-test VM storage safety"):
                prepare.validate_model_store(True)

    def test_installer_and_launcher_share_exact_source_and_weight_pins(self):
        self.assertEqual(prepare.SOURCE_REV, launch.SOURCE_REV)
        self.assertEqual(prepare.MODEL_REV, launch.MODEL_REV)
        self.assertEqual(prepare.MODELS, launch.MODELS)
        self.assertEqual(len(prepare.SOURCE_REV), 40)
        for _, size, digest in prepare.MODELS.values():
            self.assertGreater(size, 1)
            self.assertEqual(len(digest), 64)

    def test_corrupt_and_linked_weights_are_preserved_and_rejected(self):
        path = self.root / "model.bin"
        path.write_bytes(b"fixture whisper model")
        expected = hashlib.sha256(path.read_bytes()).hexdigest()
        size = path.stat().st_size
        prepare.verify_weight(path, size, expected)
        linked = self.root / "linked.bin"
        linked.symlink_to(path)
        with self.assertRaises(RuntimeError):
            prepare.verify_weight(linked, size, expected)
        path.write_bytes(b"x" * size)
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            prepare.verify_weight(path, size, expected)
        self.assertEqual(path.read_bytes(), b"x" * size)

    def test_cpu_server_command_omits_unsupported_or_shell_conversion_flags(self):
        args = launch.command({"binary": "/pinned/whisper-server", "model": "/pinned/model.bin", "threads": 4})
        self.assertIn("--no-gpu", args)
        self.assertNotIn("--no-context", args)
        self.assertNotIn("--convert", args)
        self.assertEqual(args[args.index("--port") + 1], "8081")
        self.assertEqual(args[args.index("--host") + 1], "127.0.0.1")

    def test_protocol_probe_contains_pcm16_mono_16k_wav_and_json_field(self):
        request = launch.silent_probe_request()
        self.assertEqual(request.full_url, "http://127.0.0.1:8081/inference")
        body = request.data
        start = body.index(b"RIFF")
        length = int.from_bytes(body[start + 4:start + 8], "little") + 8
        with wave.open(io.BytesIO(body[start:start + length]), "rb") as wav:
            self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()), (1, 2, 16000))
            self.assertEqual(wav.getnframes(), 17600)
        self.assertIn(b'name="response_format"\r\n\r\njson\r\n', body)

    def test_manifest_rejects_gpu_or_wrong_revision_or_checksum(self):
        runtimes, models = self.root / "runtime", self.root / "models"
        binary = runtimes / launch.SOURCE_REV / "whisper-server"
        model = models / launch.MODEL_REV / "ggml-base.en.bin"
        binary.parent.mkdir(parents=True)
        model.parent.mkdir(parents=True)
        binary.write_bytes(b"not executable fixture")
        model.write_bytes(b"model fixture")
        size, sha = model.stat().st_size, hashlib.sha256(model.read_bytes()).hexdigest()
        cfg = {"managed_by": "Geeboh/VoiceChat", "schema_version": 1, "source_commit": launch.SOURCE_REV,
               "model_revision": launch.MODEL_REV, "binary": str(binary), "binary_sha256": launch.hash_file(binary),
               "model_name": "base.en", "model": str(model), "model_size": size, "model_sha256": sha,
               "device": "CPU", "host": "127.0.0.1", "port": 8081, "threads": 4}
        with mock.patch.object(launch, "MODELS", {"base.en": (model.name, size, sha)}):
            self.assertEqual(launch.validate_config(cfg, full_hash=True, runtime_root=runtimes, model_root=models), binary)
            for change in [{"device": "Vulkan0"}, {"source_commit": "x" * 40}, {"threads": True}, {"host": "0.0.0.0"}]:
                with self.subTest(change=change), self.assertRaises(ValueError):
                    launch.validate_config(dict(cfg, **change), runtime_root=runtimes, model_root=models)
            model.write_bytes(b"x" * size)
            with self.assertRaisesRegex(ValueError, "checksum"):
                launch.validate_config(cfg, full_hash=True, runtime_root=runtimes, model_root=models)

    def test_failed_app_restart_restores_config_and_keeps_private_backup(self):
        app_config = self.root / "config.json"
        app_unit = self.root / "voicechat.service"
        app_unit.write_text(prepare.MARKER + "\n")
        original = {"access_token": "fixture-only", "stt": {"base_url": "http://existing:9000", "language": "en"}}
        app_config.write_text(json.dumps(original))

        def write_json(path, value, gid):
            Path(path).write_text(json.dumps(value))

        calls = [subprocess.CompletedProcess([], 0), subprocess.CalledProcessError(1, ["systemctl", "restart"]),
                 subprocess.CompletedProcess([], 0)]
        with mock.patch.object(prepare, "APP_CONFIG", app_config), mock.patch.object(prepare, "UNIT", self.root / "voicechat-stt.service"), \
             mock.patch.object(prepare, "trusted_file", side_effect=lambda path: path), \
             mock.patch.object(prepare, "write_json_atomic", side_effect=write_json), \
             mock.patch.object(prepare, "run", side_effect=calls):
            with self.assertRaises(subprocess.CalledProcessError):
                prepare.configure_app(1000)
        self.assertEqual(json.loads(app_config.read_text()), original)
        backups = list(self.root.glob("config.before-stt-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(backups[0].read_text()), original)


if __name__ == "__main__":
    unittest.main()
