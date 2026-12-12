"""Dedicated client-key regressions; execute only in the isolated CI VM.

Real key generation is confined to private temporary directories in these tests.
Proxmox transport is mocked; these are not real LXC or SSH-login acceptance tests.
"""
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

SPEC = importlib.util.spec_from_file_location("prepare_omp_client_key", Path(__file__).parents[1] / "scripts/prepare_omp_client_key.py")
key = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = key
SPEC.loader.exec_module(key)
GUEST_SPEC = importlib.util.spec_from_file_location("gpu_test_guest_keys", Path(__file__).parents[1] / "scripts/gpu_test_guest.py")
guest = importlib.util.module_from_spec(GUEST_SPEC)
GUEST_SPEC.loader.exec_module(guest)


def public_key(seed=1):
    kind = b"ssh-ed25519"
    wire = struct.pack(">I", len(kind)) + kind + struct.pack(">I", 32) + bytes([seed]) * 32
    return "ssh-ed25519 " + base64.b64encode(wire).decode() + "\n"


def client_result(seed=1):
    return {"schema_version": 1, "client_user": "root", "target_ctid": 582,
            "private_key_path": "/root/.ssh/voicechat/ct-582/id_ed25519",
            **key.public_key_info(public_key(seed)), "action": "created"}


class PrivateDirectoryTest(unittest.TestCase):
    def setUp(self):
        # /tmp is intentionally not acceptable to production path guards.
        self.temporary = tempfile.TemporaryDirectory(prefix="voicechat-key-test-", dir=Path.home())
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.uid = os.geteuid()


class PublicIdentityTests(unittest.TestCase):
    def test_canonical_hash_and_fingerprint_match_guest_authorized_key_contract(self):
        info = key.public_key_info(public_key().strip() + " any comment\n")
        authorized = guest.parse_public_keys(public_key(), verify_openssh=False)
        self.assertEqual(info["public_key"], authorized["authorized_keys"])
        self.assertEqual(info["public_key_sha256"], authorized["sha256"])
        self.assertEqual(info["client_key_fingerprints"], authorized["fingerprints"])

    def test_options_private_multiple_keys_and_bad_wire_data_are_refused(self):
        for value in ("-----BEGIN OPENSSH PRIVATE KEY-----", "command=x " + public_key(),
                      public_key() + public_key(2), "ssh-ed25519 YQ==", "ssh-rsa " + public_key().split()[1]):
            with self.subTest(value=value[:30]), self.assertRaises(key.KeyErrorSafe):
                key.public_key_info(value)

    def test_client_response_is_bound_to_exact_scope_and_public_data(self):
        response = client_result()
        self.assertEqual(key.validate_client_result(json.dumps(response).encode(), 582), response)
        for change in ({"private_key_path": "/root/.ssh/id_ed25519"}, {"target_ctid": 580},
                       {"private_key": "untrusted secret-like data"}, {"public_key_sha256": "f" * 64},
                       {"client_key_fingerprints": ["SHA256:wrong"]}, {"schema_version": True}):
            with self.subTest(change=tuple(change)), self.assertRaises(key.KeyErrorSafe):
                key.validate_client_result(json.dumps({**response, **change}).encode(), 582)
        with self.assertRaises(key.KeyErrorSafe):
            key.validate_client_result(b"x" * (key.MAX_OUTPUT + 1), 582)


@unittest.skipUnless(os.access("/usr/bin/ssh-keygen", os.X_OK), "OpenSSH client required inside CI VM")
class ClientPairTests(PrivateDirectoryTest):
    def prepare(self, target=582, expected=None):
        return key.prepare_client_pair(self.root, target, expected, owner_uid=self.uid)

    def test_real_generation_reuse_and_missing_public_recovery_keep_private_identity(self):
        created = self.prepare()
        private = Path(created["private_key_path"])
        public = private.with_name("id_ed25519.pub")
        marker = private.with_name("managed.json")
        self.assertEqual(created["action"], "created")
        self.assertEqual(stat.S_IMODE(private.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(private.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(marker.stat().st_mode), 0o600)
        identity_stat = private.stat()
        reused = self.prepare(expected=created["public_key_sha256"])
        self.assertEqual(reused["action"], "reused")
        self.assertEqual(reused["public_key"], created["public_key"])
        public.unlink()
        recovered = self.prepare(expected=created["public_key_sha256"])
        self.assertEqual(recovered["action"], "recovered_public")
        self.assertEqual(recovered["public_key_sha256"], created["public_key_sha256"])
        self.assertEqual(private.stat().st_mtime_ns, identity_stat.st_mtime_ns)
        self.assertEqual(private.stat().st_ino, identity_stat.st_ino)
        self.assertNotIn("PRIVATE KEY", json.dumps(recovered))

    def test_owned_partial_marker_recovers_the_pair_without_regeneration(self):
        created = self.prepare()
        private = Path(created["private_key_path"])
        marker = private.with_name("managed.json")
        record = json.loads(marker.read_text())
        record.update(phase="creating", public_key_sha256=None)
        marker.write_text(json.dumps(record))
        private.with_name("id_ed25519.pub").unlink()
        before = private.stat().st_mtime_ns
        recovered = self.prepare()
        self.assertEqual(recovered["public_key_sha256"], created["public_key_sha256"])
        self.assertEqual(private.stat().st_mtime_ns, before)
        self.assertEqual(json.loads(marker.read_text())["phase"], "ready")

    def test_frozen_missing_private_does_not_create_directories_or_call_keygen(self):
        with patch.object(key, "keygen") as generate, self.assertRaisesRegex(key.KeyErrorSafe, "Frozen client key"):
            self.prepare(expected="a" * 64)
        generate.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_frozen_mismatch_does_not_recreate_missing_public_or_change_marker(self):
        created = self.prepare()
        private = Path(created["private_key_path"])
        public = private.with_name("id_ed25519.pub")
        marker = private.with_name("managed.json")
        public.unlink()
        old_marker = marker.read_bytes()
        old_mtime = private.stat().st_mtime_ns
        with self.assertRaisesRegex(key.KeyErrorSafe, "frozen identity"):
            self.prepare(expected="a" * 64)
        self.assertFalse(public.exists())
        self.assertEqual(marker.read_bytes(), old_marker)
        self.assertEqual(private.stat().st_mtime_ns, old_mtime)

    def test_public_only_or_missing_committed_pair_is_not_regenerated(self):
        created = self.prepare()
        private = Path(created["private_key_path"])
        public = private.with_name("id_ed25519.pub")
        private.unlink()
        with patch.object(key, "keygen") as generate, self.assertRaisesRegex(key.KeyErrorSafe, "public-only"):
            self.prepare()
        generate.assert_not_called()
        public.unlink()
        with patch.object(key, "keygen") as generate, self.assertRaisesRegex(key.KeyErrorSafe, "recorded client private key"):
            self.prepare()
        generate.assert_not_called()

    def test_mismatching_existing_public_key_is_preserved_and_refused(self):
        created = self.prepare()
        other = self.prepare(target=583)
        public = Path(created["private_key_path"]).with_name("id_ed25519.pub")
        public.write_text(other["public_key"])
        with self.assertRaisesRegex(key.KeyErrorSafe, "do not match"):
            self.prepare()
        self.assertEqual(public.read_text(), other["public_key"])

    def test_unowned_directory_and_symlink_parent_are_not_adopted(self):
        target = self.root / ".ssh" / "voicechat" / "ct-582"
        (self.root / ".ssh").mkdir(mode=0o700)
        target.parent.mkdir(mode=0o700)
        target.mkdir(mode=0o700)
        with patch.object(key, "keygen") as generate, self.assertRaisesRegex(key.KeyErrorSafe, "unowned"):
            self.prepare()
        generate.assert_not_called()
        self.assertEqual(list(target.iterdir()), [])
        other_home = self.root / "other"
        other_home.mkdir(mode=0o700)
        (other_home / ".ssh").symlink_to(self.root / ".ssh")
        with self.assertRaises(key.KeyErrorSafe):
            key.prepare_client_pair(other_home, 584, owner_uid=self.uid)

    def test_rendered_pct_program_runs_all_client_definitions_in_an_isolated_python(self):
        program = key.client_program(582, None)
        self.assertTrue(program.rstrip().endswith("))"))
        # Keep all production imports/functions. Replace just the final fixed-/root
        # entry call with a fixture-scoped call; no production bypass is introduced.
        definitions, _ = program.rsplit("\nclient_entry(", 1)
        fixture_call = ("\nprint(json.dumps(prepare_client_pair(Path(" + repr(str(self.root))
                        + "), 582, owner_uid=" + str(self.uid) + ")))\n")
        completed = subprocess.run([sys.executable, "-I", "-"], input=definitions + fixture_call,
                                   text=True, capture_output=True, timeout=45)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result["action"], "created")
        self.assertTrue(Path(result["private_key_path"]).is_file())
        self.assertEqual(result["public_key_sha256"], hashlib.sha256(result["public_key"].encode("ascii")).hexdigest())
        self.assertNotIn("PRIVATE KEY", completed.stdout)


class HostTransportTests(PrivateDirectoryTest):
    def setUp(self):
        super().setUp()
        self.public = self.root / "state" / "582-omp-client-580.pub"
        self.receipt = self.root / "state" / "582-omp-client.json"

    def transport(self, result=None):
        return Mock(side_effect=[(0, b"status: running\n", b""),
                                 (0, json.dumps(result or client_result()).encode(), b"")])

    def prepare(self, transport, expected=None):
        return key.prepare_on_host(580, 582, self.public, self.receipt, expected,
                                   owner_uid=self.uid, transport=transport)

    def test_pct_stdin_transport_exports_only_public_data_and_eight_field_receipt(self):
        transport = self.transport()
        receipt = self.prepare(transport)
        self.assertEqual(set(receipt), key.RECEIPT_FIELDS)
        self.assertEqual(receipt["client_ctid"], 580)
        self.assertEqual(receipt["private_key_path"], "/root/.ssh/voicechat/ct-582/id_ed25519")
        self.assertEqual(self.public.read_text(), public_key())
        self.assertEqual(json.loads(self.receipt.read_text()), receipt)
        self.assertEqual(stat.S_IMODE(self.public.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.receipt.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.public.parent.stat().st_mode), 0o700)
        invocation = transport.call_args_list[1]
        self.assertEqual(invocation.args[0], ["pct", "exec", "580", "--", "python3", "-I", "-"])
        self.assertIn("client_entry(json.loads(", invocation.kwargs["program"])
        self.assertEqual(invocation.kwargs["timeout"], 120)

    def test_repeat_export_is_idempotent_and_existing_export_freezes_the_client_request(self):
        receipt = self.prepare(self.transport())
        old_public_mtime = self.public.stat().st_mtime_ns
        old_receipt_mtime = self.receipt.stat().st_mtime_ns
        transport = self.transport({**client_result(), "action": "reused"})
        repeated = self.prepare(transport)
        self.assertEqual(repeated, receipt)
        self.assertEqual(self.public.stat().st_mtime_ns, old_public_mtime)
        self.assertEqual(self.receipt.stat().st_mtime_ns, old_receipt_mtime)
        self.assertIn(receipt["public_key_sha256"], transport.call_args_list[1].kwargs["program"])

    def test_conflicting_existing_export_is_preserved_before_any_client_command(self):
        self.public.parent.mkdir(mode=0o700)
        self.public.write_text(public_key(2))
        self.public.chmod(0o600)
        transport = self.transport()
        with self.assertRaisesRegex(key.KeyErrorSafe, "different key"):
            self.prepare(transport, key.public_key_info(public_key())["public_key_sha256"])
        transport.assert_not_called()
        self.assertEqual(self.public.read_text(), public_key(2))
        self.assertFalse(self.receipt.exists())

    def test_changed_client_result_cannot_replace_a_frozen_host_export(self):
        self.prepare(self.transport())
        old_receipt = self.receipt.read_bytes()
        with self.assertRaisesRegex(key.KeyErrorSafe, "frozen identity"):
            self.prepare(self.transport(client_result(2)))
        self.assertEqual(self.public.read_text(), public_key())
        self.assertEqual(self.receipt.read_bytes(), old_receipt)

    def test_symlink_export_preserves_victim_and_never_calls_pct(self):
        self.public.parent.mkdir(mode=0o700)
        victim = self.root / "unrelated"
        victim.write_text("leave this alone")
        self.public.symlink_to(victim)
        transport = self.transport()
        with self.assertRaises((OSError, key.KeyErrorSafe)):
            self.prepare(transport)
        transport.assert_not_called()
        self.assertEqual(victim.read_text(), "leave this alone")

    def test_stopped_client_is_not_started_and_creates_no_host_output(self):
        transport = Mock(return_value=(0, b"status: stopped\n", b""))
        with self.assertRaisesRegex(key.KeyErrorSafe, "not running"):
            self.prepare(transport)
        self.assertEqual(transport.call_count, 1)
        self.assertFalse(self.public.parent.exists())

    def test_fixed_client_permission_failure_is_actionable_without_echoing_untrusted_output(self):
        fixed = "Client private key is not an owned regular file with mode 0600"
        transport = Mock(side_effect=[(0, b"status: running\n", b""),
                                     (1, json.dumps({"error": fixed}).encode(), b"ignored transport diagnostic")])
        with self.assertRaisesRegex(key.KeyErrorSafe, "mode 0600"):
            self.prepare(transport)
        self.assertFalse(self.public.parent.exists())
        transport = Mock(side_effect=[(0, b"status: running\n", b""),
                                     (1, json.dumps({"error": "PRIVATE DATA: do not echo"}).encode(), b"also private")])
        with self.assertRaises(key.KeyErrorSafe) as failure:
            self.prepare(transport)
        self.assertNotIn("PRIVATE DATA", str(failure.exception))

    def test_atomic_publication_refuses_a_different_racing_export(self):
        self.public.parent.mkdir(mode=0o700)
        receipt = {"schema_version": 1, "client_ctid": 580, "client_user": "root", "target_ctid": 582,
                   "private_key_path": "/root/.ssh/voicechat/ct-582/id_ed25519",
                   "public_key_sha256": key.public_key_info(public_key())["public_key_sha256"],
                   "client_key_fingerprints": key.public_key_info(public_key())["client_key_fingerprints"],
                   "public_key_path": str(self.public)}
        original = key.create_file

        def raced(path, data):
            if path == self.public:
                original(path, public_key(2).encode("ascii"))
            return original(path, data)

        with patch.object(key, "create_file", side_effect=raced), self.assertRaisesRegex(key.KeyErrorSafe, "differs"):
            key.publish_outputs(self.public, self.receipt, key.public_key_info(public_key()), receipt, owner_uid=self.uid)
        self.assertEqual(self.public.read_text(), public_key(2))
        self.assertFalse(self.receipt.exists())


if __name__ == "__main__":
    unittest.main()
