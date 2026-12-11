"""HTTPS transaction tests, with Caddy/account/systemd operations mocked."""
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import types
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("https_setup", Path(__file__).parents[1] / "scripts/configure-https.py")
https = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(https)
probe_https = https.probe_https


class HttpsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.stack = contextlib.ExitStack()
        for key, relative in (("DIRECTORY", "etc/proxy"), ("STATE", "var/proxy"), ("UNIT", "etc/systemd/voicechat-https.service"), ("APP_UNIT", "etc/systemd/voicechat.service"), ("APP_CONFIG", "etc/app/config.json")):
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            self.stack.enter_context(patch.object(https, key, path))
        https.APP_UNIT.write_text(https.MARKER + "\n")
        self.original_config = {"listen_host": "127.0.0.1", "listen_port": 8765, "allowed_origins": ["https://existing.example:8443"], "access_token": "private-token-must-survive"}
        https.APP_CONFIG.write_text(json.dumps(self.original_config))
        self.cert = self.root / "server.crt"
        self.key = self.root / "server.key"
        self.cert.write_text("new-certificate")
        self.key.write_text("new-private-key")
        self.args = types.SimpleNamespace(host="voicechat.home.arpa", port=8443, cert=self.cert, key=self.key)
        self.stack.enter_context(patch.object(https, "ensure_binary", return_value="/usr/bin/caddy"))
        self.stack.enter_context(patch.object(https, "ensure_account", return_value=(types.SimpleNamespace(pw_uid=999), types.SimpleNamespace(gr_gid=991))))
        self.stack.enter_context(patch.object(https.pwd, "getpwnam", return_value=types.SimpleNamespace(pw_gid=22)))
        self.stack.enter_context(patch.object(https.os, "chown"))
        self.stack.enter_context(patch.object(https.socket, "socket"))
        self.stack.enter_context(patch.object(https, "probe_https"))

    def tearDown(self):
        self.stack.close()
        self.temp.cleanup()

    def fake_run(self, args, **kwargs):
        inactive = len(args) > 1 and args[0] == "systemctl" and args[1] in ("is-active", "is-enabled")
        return subprocess.CompletedProcess(args, 1 if inactive and kwargs.get("check") is False else 0)

    def existing_proxy(self):
        https.DIRECTORY.mkdir()
        (https.DIRECTORY / "settings.json").write_text(json.dumps({"managed_by": "Geeboh/VoiceChat", "port": 8443}))
        (https.DIRECTORY / "Caddyfile").write_text(https.MARKER + "\n# old proxy\n")
        (https.DIRECTORY / "server.crt").write_text("old-certificate")
        (https.DIRECTORY / "server.key").write_text("old-private-key")
        https.UNIT.write_text(https.MARKER + "\n# old unit\n")

    def test_probe_reports_tls_failure_without_exposing_exception_text(self):
        def fail_handshake(*args, **kwargs):
            raise https.ssl.SSLError("private-key-material")

        context = types.SimpleNamespace(wrap_socket=fail_handshake)
        with patch.object(https.ssl, "SSLContext", return_value=context), \
                patch.object(https.socket, "create_connection", return_value=contextlib.nullcontext(object())), \
                patch.object(https.time, "monotonic", side_effect=(0, 0, 26)), \
                patch.object(https.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, r"TLS handshake failed \(SSLError\)") as raised:
                probe_https("voicechat.home.arpa", 8443, custom=True)
        self.assertNotIn("private-key-material", str(raised.exception))

    def test_host_validation_rejects_injection_and_bad_labels(self):
        for value in ("https://voice", "voice:8443", "voice\nadmin", "-bad.home", "bad..home", "a" * 64 + ".home", "999.999.999.999", "voice_home"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                https.valid_host(value)
        self.assertEqual(https.valid_host("VoiceChat.Home.Arpa"), "voicechat.home.arpa")
        self.assertEqual(https.valid_host("192.168.1.131"), "192.168.1.131")

    def test_caddyfile_uses_internal_ca_and_loopback(self):
        text = https.caddy_text("voice.home.arpa", 8443, 8765)
        self.assertIn("tls internal", text)
        self.assertIn("reverse_proxy 127.0.0.1:8765", text)
        self.assertIn("skip_install_trust", text)
        self.assertNotIn("default_sni", text)
        ip_config = https.caddy_text("192.0.2.10", 8443, 8765)
        self.assertIn("default_sni 192.0.2.10\n", ip_config)
        self.assertNotIn("fallback_sni", ip_config)

    def test_success_preserves_other_origins_and_private_token(self):
        with patch.object(https, "run", side_effect=self.fake_run):
            https.apply_settings(self.args)
        new = json.loads(https.APP_CONFIG.read_text())
        self.assertEqual(new["access_token"], self.original_config["access_token"])
        self.assertEqual(new["allowed_origins"], ["https://existing.example:8443", "https://voicechat.home.arpa:8443"])
        self.assertIn("/usr/bin/caddy run", https.UNIT.read_text())
        self.assertTrue(list((https.DIRECTORY / "backups").glob("*/restore-map.json")))

    def test_failed_candidate_never_changes_active_files(self):
        self.existing_proxy()
        before = {path: path.read_bytes() for path in (https.APP_CONFIG, https.UNIT, https.DIRECTORY / "Caddyfile", https.DIRECTORY / "server.crt", https.DIRECTORY / "server.key")}
        def fake(args, **kwargs):
            if "validate" in args:
                raise subprocess.CalledProcessError(1, args)
            return self.fake_run(args, **kwargs)
        with patch.object(https, "run", side_effect=fake):
            with self.assertRaises(subprocess.CalledProcessError):
                https.apply_settings(self.args)
        self.assertEqual(before, {path: path.read_bytes() for path in before})

    def test_failed_proxy_start_restores_origins_certificates_key_and_unit(self):
        self.existing_proxy()
        before = {path: path.read_bytes() for path in (https.APP_CONFIG, https.UNIT, https.DIRECTORY / "Caddyfile", https.DIRECTORY / "server.crt", https.DIRECTORY / "server.key", https.DIRECTORY / "settings.json")}
        def fake(args, **kwargs):
            if args == ["systemctl", "restart", https.UNIT.name]:
                raise subprocess.CalledProcessError(1, args)
            return self.fake_run(args, **kwargs)
        with patch.object(https, "run", side_effect=fake):
            with self.assertRaises(subprocess.CalledProcessError):
                https.apply_settings(self.args)
        self.assertEqual(before, {path: path.read_bytes() for path in before})

    def test_first_install_failure_is_resumable(self):
        def fake(args, **kwargs):
            if "validate" in args:
                raise subprocess.CalledProcessError(1, args)
            return self.fake_run(args, **kwargs)
        with patch.object(https, "run", side_effect=fake), self.assertRaises(subprocess.CalledProcessError):
            https.apply_settings(self.args)
        with patch.object(https, "run", side_effect=self.fake_run):
            https.apply_settings(self.args)
        self.assertTrue(https.UNIT.is_file())

    def test_unowned_proxy_is_not_overwritten(self):
        https.DIRECTORY.mkdir()
        (https.DIRECTORY / "Caddyfile").write_text("someone else's Caddyfile")
        with patch.object(https, "run") as run:
            with self.assertRaisesRegex(ValueError, "not owned"):
                https.apply_settings(self.args)
        run.assert_not_called()

    def test_symlink_config_is_refused(self):
        original = https.APP_CONFIG.with_name("original.json")
        https.APP_CONFIG.rename(original)
        https.APP_CONFIG.symlink_to(original)
        with self.assertRaisesRegex(ValueError, "linked"):
            https.apply_settings(self.args)
        self.assertEqual(json.loads(original.read_text()), self.original_config)

    def test_public_app_bind_is_not_hidden_by_proxy(self):
        https.APP_CONFIG.write_text(json.dumps(dict(self.original_config, listen_host="0.0.0.0")))
        with self.assertRaisesRegex(ValueError, "loopback"):
            https.apply_settings(self.args)


if __name__ == "__main__":
    unittest.main()
