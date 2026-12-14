"""Lifecycle safety/rollback tests with isolated files and mocked OS mutations."""
import hashlib
import io
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import tarfile
import types
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("voicechat_lifecycle", Path(__file__).parents[1] / "scripts/lifecycle.py")
life = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(life)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.layout = life.Layout(self.root)
        self.source = self.root / "source"
        self.source.mkdir()
        files = {
            "bootstrap.sh": "#!/bin/bash\nexit 0\n",
            "scripts/lifecycle.py": "# fixture\n",
            "src/voicechat/__main__.py": "# fixture\n",
            "config/config.example.json": json.dumps({"listen_host": "127.0.0.1", "listen_port": 8765, "access_token": ""}),
            "deploy/systemd/voicechat.service": life.MARKER + "\n[Service]\nUser=voice\n",
        }
        for name, value in files.items():
            file = self.source / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(value)
        self.manifest()
        self.sha1 = "a" * 40
        self.sha2 = "b" * 40

    def tearDown(self):
        self.temp.cleanup()

    def manifest(self):
        files = sorted(p for p in self.source.rglob("*") if p.is_file() and p.name != "MANIFEST.sha256")
        (self.source / "MANIFEST.sha256").write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(self.source)}\n" for p in files))

    def managed(self):
        self.layout.base.mkdir(parents=True, exist_ok=True)
        self.layout.marker.write_text(json.dumps({"repository": life.REPOSITORY, "schema": 1}))
        self.layout.units.mkdir(parents=True, exist_ok=True)
        self.layout.config_dir.mkdir(parents=True, exist_ok=True)
        self.layout.config.write_text(json.dumps({"listen_host": "127.0.0.1", "listen_port": 8765}))

    def fake_run(self, argv, **kwargs):
        # Fixture represents an initially inactive, disabled managed app.
        return subprocess.CompletedProcess(argv, 1 if "is-active" in argv or "is-enabled" in argv else 0, stdout="inactive\n")

    def test_complete_manifest_verifies(self):
        self.assertEqual(len(life.verify_source(self.source)), 5)

    def test_modified_source_rejected(self):
        (self.source / "bootstrap.sh").write_text("changed")
        with self.assertRaisesRegex(life.LifecycleError, "checksum"):
            life.verify_source(self.source)

    def test_unlisted_file_rejected(self):
        (self.source / "injected.py").write_text("bad")
        with self.assertRaisesRegex(life.LifecycleError, "exactly"):
            life.verify_source(self.source)

    def test_symlink_source_rejected(self):
        (self.source / "other").symlink_to(self.source / "bootstrap.sh")
        with self.assertRaisesRegex(life.LifecycleError, "Non-regular"):
            life.verify_source(self.source)

    def test_parent_traversal_manifest_rejected(self):
        with (self.source / "MANIFEST.sha256").open("a") as output:
            output.write("0" * 64 + "  ../escape\n")
        with self.assertRaisesRegex(life.LifecycleError, "Unsafe"):
            life.verify_source(self.source)

    def test_unmarked_application_directory_not_adopted(self):
        self.layout.base.mkdir(parents=True)
        (self.layout.base / "unknown").write_text("user file")
        with self.assertRaisesRegex(life.LifecycleError, "refusing to adopt"):
            life.managed(self.layout, required=False)

    def test_stage_is_idempotent_and_traversable_after_private_umask(self):
        self.managed()
        before = os.umask(0o077)
        try:
            target = life.stage_release(self.layout, self.source, self.sha1)
        finally:
            os.umask(before)
        self.assertEqual(target.stat().st_mode & 0o777, 0o755)
        self.assertTrue(all(p.stat().st_mode & 0o777 == 0o755 for p in target.rglob("*") if p.is_dir()))
        self.assertEqual(life.stage_release(self.layout, self.source, self.sha1), target)
        self.assertEqual(len(life.verify_source(target)), 5)

    def test_revision_same_name_different_contents_refused(self):
        self.managed()
        life.stage_release(self.layout, self.source, self.sha1)
        (self.source / "bootstrap.sh").write_text("different")
        self.manifest()
        with self.assertRaisesRegex(life.LifecycleError, "different contents"):
            life.stage_release(self.layout, self.source, self.sha1)

    def test_escaping_current_symlink_refused(self):
        self.managed()
        self.layout.current.symlink_to(self.root)
        with self.assertRaisesRegex(life.LifecycleError, "leaves"):
            life.release_target(self.layout.current, self.layout)

    def test_failed_candidate_does_not_change_current(self):
        self.managed()
        old = life.stage_release(self.layout, self.source, self.sha1)
        new = life.stage_release(self.layout, self.source, self.sha2)
        life.atomic_link(self.layout.current, old)
        with patch.object(life, "run", side_effect=self.fake_run), patch.object(life, "app_check", side_effect=life.LifecycleError("broken candidate")):
            with self.assertRaisesRegex(life.LifecycleError, "broken candidate"):
                life.switch_release(self.layout, new, True)
        self.assertEqual(self.layout.current.resolve(), old)

    def test_failed_health_restores_old_code_and_unit(self):
        self.managed()
        old = life.stage_release(self.layout, self.source, self.sha1)
        new = life.stage_release(self.layout, self.source, self.sha2)
        life.atomic_link(self.layout.current, old)
        old_text = life.MARKER + "\n# old unit\n"
        (self.layout.units / "voicechat.service").write_text(old_text)
        with patch.object(life, "run", side_effect=self.fake_run), patch.object(life, "app_check"), patch.object(life, "ensure_port_available"), patch.object(life, "wait_healthy", side_effect=life.LifecycleError("health failed")):
            with self.assertRaisesRegex(life.LifecycleError, "health failed"):
                life.switch_release(self.layout, new, True)
        self.assertEqual(self.layout.current.resolve(), old)
        self.assertFalse(self.layout.previous.exists())
        self.assertEqual((self.layout.units / "voicechat.service").read_text(), old_text)

    def test_failed_candidate_checks_restarted_previous_release(self):
        self.managed()
        old = life.stage_release(self.layout, self.source, self.sha1)
        new = life.stage_release(self.layout, self.source, self.sha2)
        life.atomic_link(self.layout.current, old)
        self.layout.log_dir.mkdir(parents=True)
        for recovered in (False, True):
            with self.subTest(recovered=recovered):
                def health(config):
                    if self.layout.current.resolve() == new:
                        raise life.LifecycleError("candidate unavailable")
                    if not recovered:
                        raise life.LifecycleError("previous release unavailable")
                expected = "candidate unavailable" if recovered else "Service recovery also failed: previous release unavailable"
                with patch.object(life, "app_check"), patch.object(life, "run", return_value=subprocess.CompletedProcess([], 0)), \
                        patch.object(life, "wait_healthy", side_effect=health), self.assertRaisesRegex(life.LifecycleError, expected):
                    life.switch_release(self.layout, new, True)
                self.assertEqual(self.layout.current.resolve(), old)
                receipt = self.layout.log_dir / "lifecycle.jsonl"
                if recovered:
                    event = json.loads(receipt.read_text())
                    self.assertEqual(event["stage"], "recovered")
                    self.assertIn(self.sha1, event["message"])
                else:
                    self.assertFalse(receipt.exists())

    def test_port_collision_stops_before_switch(self):
        self.managed()
        target = life.stage_release(self.layout, self.source, self.sha1)
        with patch.object(life, "run", side_effect=self.fake_run), patch.object(life, "app_check"), patch.object(life, "ensure_port_available", side_effect=life.LifecycleError("occupied")):
            with self.assertRaisesRegex(life.LifecycleError, "occupied"):
                life.switch_release(self.layout, target, True)
        self.assertFalse(self.layout.current.exists())

    def test_proxy_rejects_injection_credentials_and_non_http(self):
        for proxy in ("http://host\nBAD", 'http://host";', "http://user:password@host", "https://host", "http://host/path", "http://host:99999"):
            with self.subTest(proxy=proxy), self.assertRaises(life.LifecycleError):
                life.validate_proxy(proxy)
        self.assertEqual(life.validate_proxy("http://192.168.1.106:3142/"), "http://192.168.1.106:3142")

    def test_proxy_can_be_reapplied(self):
        self.layout.proxy.parent.mkdir(parents=True)
        life.packages(self.layout, "http://192.168.1.106:3142", True)
        life.packages(self.layout, "http://192.168.1.106:3142", True)
        self.assertIn('Acquire::https::Proxy "DIRECT";', self.layout.proxy.read_text())

    def test_interrupted_unpack_is_not_retried_as_download_failure(self):
        calls = []
        def interrupt(argv, **kwargs):
            calls.append(argv)
            if "--no-download" in argv:
                raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        with patch.object(life, "run", side_effect=interrupt), self.assertRaisesRegex(life.LifecycleError, "dpkg --configure -a"):
            life.packages(self.layout, None, False)
        self.assertEqual(len(calls), 3)
        self.assertIn("--download-only", calls[1])
        self.assertIn("--no-download", calls[2])

    def test_existing_voice_group_is_reused_explicitly(self):
        voice = types.SimpleNamespace(pw_uid=999, pw_gid=22)
        voice_group = types.SimpleNamespace(gr_gid=22)
        data_group = types.SimpleNamespace(gr_name="host-data")
        with patch.object(life.pwd, "getpwnam", side_effect=[KeyError(), voice]), patch.object(life.grp, "getgrnam", return_value=voice_group), patch.object(life.grp, "getgrgid", return_value=data_group), patch.object(life, "run") as run:
            self.assertEqual(life.ensure_account(), (999, 22))
        useradd = next(call.args[0] for call in run.call_args_list if call.args[0][0] == "useradd")
        self.assertIn("--no-user-group", useradd)
        self.assertEqual(useradd[useradd.index("--gid") + 1], "22")

    def test_uninstall_preserves_config_state_and_shared_models(self):
        self.managed()
        target = life.stage_release(self.layout, self.source, self.sha1)
        life.atomic_link(self.layout.current, target)
        self.layout.state.mkdir(parents=True)
        self.layout.assets.mkdir(parents=True)
        saved = self.layout.assets / "reference.flac"
        saved.write_bytes(b"reference")
        (self.layout.state / "database.sqlite").write_bytes(b"database")
        deployed_units = [unit.name for unit in (Path(__file__).parents[1] / "deploy/systemd").glob("voicechat*.service")]
        for name in deployed_units:
            (self.layout.units / name).write_text(life.MARKER + "\n")
        with patch.object(life, "run", side_effect=self.fake_run):
            life.uninstall(self.layout)
        self.assertFalse(self.layout.base.exists())
        self.assertTrue(self.layout.config.is_file())
        self.assertTrue((self.layout.state / "database.sqlite").is_file())
        self.assertEqual(saved.read_bytes(), b"reference")
        self.assertFalse(any((self.layout.units / name).exists() for name in deployed_units))

    def test_unowned_unit_blocks_uninstall_before_stop(self):
        self.managed()
        (self.layout.units / "voicechat.service").write_text("user owned service")
        with patch.object(life, "run") as run:
            with self.assertRaisesRegex(life.LifecycleError, "no longer owned"):
                life.uninstall(self.layout)
        run.assert_not_called()
        self.assertTrue(self.layout.base.is_dir())

    def test_failed_service_stop_preserves_code_and_units(self):
        self.managed()
        unit = self.layout.units / "voicechat.service"
        unit.write_text(life.MARKER + "\n")
        with patch.object(life, "run", side_effect=life.LifecycleError("stop failed")):
            with self.assertRaisesRegex(life.LifecycleError, "stop failed"):
                life.uninstall(self.layout)
        self.assertTrue(self.layout.base.is_dir())
        self.assertTrue(unit.is_file())

    def test_dangling_unit_symlink_blocks_uninstall(self):
        self.managed()
        unit = self.layout.units / "voicechat.service"
        unit.symlink_to(self.root / "missing-unit")
        with patch.object(life, "run") as run:
            with self.assertRaisesRegex(life.LifecycleError, "symlink unit"):
                life.uninstall(self.layout)
        run.assert_not_called()

    def test_mount_under_code_blocks_uninstall(self):
        self.managed()
        with patch.object(life, "assert_no_mounts_under", side_effect=life.LifecycleError("mounted dataset")), patch.object(life, "run") as run:
            with self.assertRaisesRegex(life.LifecycleError, "mounted dataset"):
                life.uninstall(self.layout)
        run.assert_not_called()
        self.assertTrue(self.layout.base.is_dir())

    def test_no_public_bind_for_managed_web_app(self):
        self.managed()
        self.layout.config.write_text(json.dumps({"listen_host": "0.0.0.0", "listen_port": 8765}))
        with self.assertRaisesRegex(life.LifecycleError, "loopback"):
            life.health_url(self.layout.config)

    def extract_with_bootstrap(self, extra=None):
        script = (Path(__file__).parents[1] / "bootstrap.sh").read_text()
        start = 'python3 - "$scratch/source.tar.gz" "$scratch/source" "$revision" <<\'PY\'\n'
        extraction = script.split(start, 1)[1].split("\nPY\n", 1)[0]
        archive = self.root / "bundle.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(self.source, arcname="VoiceChat-" + self.sha1)
            if extra is not None:
                info, content = extra
                tar.addfile(info, io.BytesIO(content) if content is not None else None)
        return subprocess.run(["python3", "-", str(archive), str(self.root / "extracted"), self.sha1],
                              input=extraction, text=True, capture_output=True)

    def test_bootstrap_extracts_verified_archive(self):
        result = self.extract_with_bootstrap()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "extracted/.voicechat-source-revision").read_text().strip(), self.sha1)

    def test_bootstrap_rejects_archive_path_escape(self):
        info = tarfile.TarInfo("VoiceChat-" + self.sha1 + "/../escaped")
        info.size = 4
        result = self.extract_with_bootstrap((info, b"nope"))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "escaped").exists())

    def test_bootstrap_rejects_archive_symlink(self):
        info = tarfile.TarInfo("VoiceChat-" + self.sha1 + "/linked")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc"
        result = self.extract_with_bootstrap((info, None))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("links or special", result.stderr)

    def test_bootstrap_rejects_unlisted_archive_file(self):
        info = tarfile.TarInfo("VoiceChat-" + self.sha1 + "/unlisted")
        info.size = 4
        result = self.extract_with_bootstrap((info, b"nope"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not cover", result.stderr)


if __name__ == "__main__":
    unittest.main()
