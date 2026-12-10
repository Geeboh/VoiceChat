"""GPU-test guest access guards. Run this suite in the isolated test VM.

No account, APT, systemd, GPU or network operation is performed by these fixtures.
The small OpenSSH parser check validates public input with the installed client.
"""
import base64
from contextlib import ExitStack
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("gpu_test_guest", Path(__file__).parents[1] / "scripts/gpu_test_guest.py")
guest = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guest)


def public_key(seed=1):
    kind = b"ssh-ed25519"
    raw = struct.pack(">I", len(kind)) + kind + struct.pack(">I", 32) + bytes([seed]) * 32
    return "ssh-ed25519 " + base64.b64encode(raw).decode()


def profile():
    keys = guest.parse_public_keys(public_key(), verify_openssh=False)
    return {"schema_version": 1, "identity": "b" * 32, "ctid": 582, "source_revision": "a" * 40,
            "ssh_user": "omp", "authorized_keys": keys["authorized_keys"], "public_key_sha256": keys["sha256"],
            "client_key_fingerprints": keys["fingerprints"], "pci": "0000:83:00.0",
            "render_node": "/dev/dri/renderD128", "render_gid": 993}


EFFECTIVE_SSH = """permitrootlogin no
passwordauthentication no
kbdinteractiveauthentication no
pubkeyauthentication yes
authenticationmethods publickey
usepam yes
permitemptypasswords no
allowusers omp
port 22
hostkey /etc/ssh/ssh_host_rsa_key
hostkey /etc/ssh/ssh_host_ed25519_key
"""

PHYSICAL_VULKAN = """Devices:
GPU0:
    apiVersion = 1.4.318
    vendorID = 0x1002
    deviceID = 0x731f
    deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
    deviceName = AMD Radeon RX 5700 XT (RADV NAVI10)
    driverID = DRIVER_ID_MESA_RADV
    driverName = radv
GPU1:
    vendorID = 0x10005
    deviceID = 0x0000
    deviceType = PHYSICAL_DEVICE_TYPE_CPU
    deviceName = llvmpipe (LLVM 20)
    driverID = DRIVER_ID_MESA_LLVMPIPE
"""


class PublicKeyTests(unittest.TestCase):
    def test_public_key_comments_order_and_duplicates_do_not_change_authority(self):
        first = guest.parse_public_keys(public_key(1) + " alice@client\n" + public_key(2), verify_openssh=False)
        second = guest.parse_public_keys("# supplied keys\n" + public_key(2) + "\n" + public_key(1) + " changed comment\n" + public_key(2), verify_openssh=False)
        self.assertEqual(first, second)
        self.assertNotIn("alice", first["authorized_keys"])
        self.assertEqual(len(first["fingerprints"]), 2)
        self.assertEqual(first["sha256"], hashlib.sha256(first["authorized_keys"].encode()).hexdigest())

    def test_private_keys_options_and_corrupt_data_fail_before_any_child_process(self):
        invalid = ["-----BEGIN OPENSSH PRIVATE KEY-----\nsecret", "command=evil " + public_key(),
                   "ssh-ed25519 not-base64!", "ssh-rsa " + public_key().split()[1], "", "\x00"]
        with patch.object(guest.subprocess, "run") as run:
            for value in invalid:
                with self.subTest(value=value[:30]), self.assertRaises(ValueError):
                    guest.parse_public_keys(value)
            run.assert_not_called()

    def test_openssh_rejection_is_not_accepted_by_wire_prefix_alone(self):
        with patch.object(guest.shutil, "which", return_value="/usr/bin/ssh-keygen"), \
             patch.object(guest.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, stdout="", stderr="not a public key")):
            with self.assertRaisesRegex(ValueError, "OpenSSH rejected"):
                guest.parse_public_keys(public_key())

    @unittest.skipUnless(shutil.which("ssh-keygen"), "OpenSSH client unavailable")
    def test_openssh_validates_real_public_wire_data(self):
        result = guest.parse_public_keys(public_key())
        self.assertTrue(result["fingerprints"][0].startswith("SHA256:"))

    def test_key_file_links_and_oversize_input_are_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "key.pub"
            target.write_text(public_key())
            link = root / "linked.pub"
            link.symlink_to(target)
            with self.assertRaises(ValueError):
                guest.load_public_key_file(link)
            target.write_bytes(b"x" * (guest.MAX_KEYS_BYTES + 1))
            with self.assertRaises(ValueError):
                guest.load_public_key_file(target)


class AccessIdentityTests(unittest.TestCase):
    def test_account_ownership_marker_is_a_valid_single_gecos_field(self):
        comment = guest.owned_account_comment("a" * 32)
        self.assertNotIn(":", comment)
        self.assertNotIn("\n", comment)
        self.assertIn("a" * 32, comment)
        with self.assertRaises(ValueError):
            guest.owned_account_comment("bad:identity")

    def test_reserved_or_injected_ssh_user_is_refused(self):
        self.assertEqual(guest.validate_ssh_user("omp"), "omp")
        for value in ("root", "voice", "sshd", "../../root", "omp\nroot", "OMP", "-bad"):
            with self.subTest(user=value), self.assertRaises(ValueError):
                guest.validate_ssh_user(value)

    def test_profile_binds_keys_device_and_source_without_accepting_extra_commands(self):
        cfg = profile()
        self.assertIs(guest.validate_profile(cfg), cfg)
        mutations = [{"public_key_sha256": "0" * 64}, {"client_key_fingerprints": ["SHA256:wrong"]},
                     {"render_node": "/dev/kvm"}, {"render_gid": 1000}, {"source_revision": "main"},
                     {"command": "touch /etc/unrelated"}, {"ssh_user": "root"}]
        for change in mutations:
            with self.subTest(change=change), self.assertRaises(ValueError):
                guest.validate_profile({**cfg, **change})

    def test_existing_account_cannot_be_adopted_without_an_owned_record(self):
        with tempfile.TemporaryDirectory() as temporary:
            marker = Path(temporary) / "state.json"
            with self.assertRaisesRegex(RuntimeError, "no matching"):
                guest.read_owned_state(marker, profile(), True)
            state = guest.read_owned_state(marker, profile(), False)
            self.assertEqual(state["phase"], "account_pending")
            self.assertEqual(state["public_key_sha256"], profile()["public_key_sha256"])

    def test_atomic_report_cannot_follow_a_service_controlled_symlink(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            victim = root / "do-not-touch"
            victim.write_text("original")
            report = root / "report.json"
            report.symlink_to(victim)
            with self.assertRaises(RuntimeError):
                guest.atomic_text(report, "new")
            self.assertEqual(victim.read_text(), "original")

    def test_unrelated_sudoers_or_ssh_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config"
            path.write_text("# an administrator's unrelated configuration\n")
            with patch.object(guest, "root_directory"), self.assertRaisesRegex(RuntimeError, "unowned"):
                guest.write_owned(path, "# managed\nnew\n", "# managed")
            self.assertIn("unrelated", path.read_text())


class EffectivePolicyTests(unittest.TestCase):
    def test_effective_ssh_rejects_password_root_or_wrong_user_access(self):
        self.assertEqual(guest.validate_effective_ssh(EFFECTIVE_SSH, "omp")["authenticationmethods"], "publickey")
        invalid = [EFFECTIVE_SSH.replace("passwordauthentication no", "passwordauthentication yes"),
                   EFFECTIVE_SSH.replace("permitrootlogin no", "permitrootlogin prohibit-password"),
                   EFFECTIVE_SSH.replace("allowusers omp", "allowusers omp root"),
                   EFFECTIVE_SSH.replace("usepam yes", "usepam no"),
                   EFFECTIVE_SSH.replace("port 22", "port 2222"),
                   EFFECTIVE_SSH.replace("/etc/ssh/ssh_host_ed25519_key", "/tmp/other-host-key")]
        for text in invalid:
            with self.subTest(text=text), self.assertRaises(RuntimeError):
                guest.validate_effective_ssh(text, "omp")

    def test_ssh_banner_probe_uses_declared_lan_address(self):
        with patch.object(guest.socket, "create_connection") as connect:
            connection = connect.return_value.__enter__.return_value
            connection.recv.return_value = b"SSH-2.0-OpenSSH_9.6\r\n"
            guest.ssh_banner("192.168.1.182")
        connect.assert_called_once_with(("192.168.1.182", 22), timeout=5)

    def test_physical_radv_is_selected_without_counting_software_as_gpu(self):
        result = guest.parse_vulkan_summary(PHYSICAL_VULKAN)
        self.assertEqual(result["selected"]["deviceName"], "AMD Radeon RX 5700 XT (RADV NAVI10)")
        self.assertEqual(result["listed_device_count"], 2)
        self.assertIn("inference remains untested", result["scope"])
        for text in (PHYSICAL_VULKAN.split("GPU1:")[1], PHYSICAL_VULKAN.replace("0x731f", "0x744c"),
                     PHYSICAL_VULKAN.replace("DRIVER_ID_MESA_RADV", "DRIVER_ID_MESA_LLVMPIPE")):
            with self.subTest(text=text), self.assertRaises(RuntimeError):
                guest.parse_vulkan_summary(text)

    def test_handoff_distinguishes_readiness_from_actual_inference_and_login(self):
        report = guest.base_report(profile())
        report["status"] = "ready_for_omp"
        self.assertEqual(report["checks"]["ssh_client_login"], "pending")
        self.assertEqual(report["checks"]["native_gpu_inference"], "pending")
        rendered = guest.handoff_markdown(report)
        self.assertIn("inference benchmark", rendered)
        self.assertIn("First authenticated connection", rendered)
        self.assertNotIn(profile()["authorized_keys"].strip(), rendered)

    def test_failed_report_retains_completed_ssh_evidence(self):
        report = guest.base_report(profile())
        report.update(status="failed", error="software Vulkan only", ipv4=["192.168.1.182"])
        report["ssh"] = {"host_key": public_key(), "host_key_fingerprint": "SHA256:host-example"}
        report["checks"].update(ssh_configuration_and_service="passed", physical_gpu_access="failed")
        rendered = guest.handoff_markdown(report)
        self.assertIn("Status: **failed**", rendered)
        self.assertIn("SHA256:host-example", rendered)
        self.assertIn("omp@192.168.1.182", rendered)
        self.assertIn("physical_gpu_access: `failed`", rendered)


class VerifyOnlyTests(unittest.TestCase):
    def fixture(self, failure=None):
        stack = ExitStack()
        self.addCleanup(stack.close)
        temporary = stack.enter_context(tempfile.TemporaryDirectory())
        root = Path(temporary)
        config = root / "profile.json"
        config.write_text(json.dumps(profile()))
        config.chmod(0o600)
        state = root / "owned.json"
        state.write_text("{}")
        original_lstat = Path.lstat

        def metadata(path):
            result = original_lstat(path)
            if path == config:
                return SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=0, st_size=result.st_size)
            return result

        stack.enter_context(patch.object(guest.Path, "lstat", metadata))
        stack.enter_context(patch.object(guest, "STATE_PATH", state))
        stack.enter_context(patch.object(guest, "environment_preflight"))
        stack.enter_context(patch.object(guest, "validate_profile", return_value=profile()))
        stack.enter_context(patch.object(guest.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=1001, pw_gid=1001)))
        stack.enter_context(patch.object(guest, "read_owned_state", return_value={"uid": 1001, "gid": 1001, "phase": "ready_for_omp"}))
        account = stack.enter_context(patch.object(guest, "verify_account", return_value=SimpleNamespace(pw_uid=1001, pw_gid=1001)))
        ssh = stack.enter_context(patch.object(guest, "verify_ssh", return_value={"host_key_fingerprint": "SHA256:existing-host"}))
        stack.enter_context(patch.object(guest, "guest_addresses", return_value=["192.168.1.182"]))
        stack.enter_context(patch.object(guest, "ssh_banner"))
        stack.enter_context(patch.object(guest, "verify_store", return_value={"create_read_rename_delete_as_voice": True}))
        stack.enter_context(patch.object(guest, "verify_gpu", side_effect=failure, return_value={"render_open_as_voice": True}))
        report = stack.enter_context(patch.object(guest, "write_handoff"))
        stack.enter_context(patch.object(guest, "event"))
        run = stack.enter_context(patch.object(guest, "run", return_value=subprocess.CompletedProcess([], 0, stdout="uid=1001(omp)")))
        mutations = [stack.enter_context(patch.object(guest, name)) for name in ("atomic_text", "ensure_account", "configure_ssh")]
        return config, account, ssh, report, run, mutations

    def test_refresh_checks_readiness_without_installing_packages_or_rewriting_access(self):
        config, account, ssh, report, run, mutations = self.fixture()
        guest.main(["--config", str(config), "--verify-only"])
        account.assert_called_once()
        ssh.assert_called_once()
        run.assert_called_once_with(["id", "omp"])
        for mutation in mutations:
            mutation.assert_not_called()
        refreshed = report.call_args.args[0]
        self.assertEqual(refreshed["status"], "ready_for_omp")
        self.assertEqual(refreshed["ipv4"], ["192.168.1.182"])
        self.assertEqual(refreshed["checks"]["ssh_client_login"], "pending")

    def test_gpu_failure_refresh_writes_partial_report_and_propagates_failure(self):
        config, _, _, report, _, mutations = self.fixture(RuntimeError("No physical Radeon"))
        with self.assertRaisesRegex(RuntimeError, "No physical Radeon"):
            guest.main(["--config", str(config), "--verify-only"])
        partial = report.call_args.args[0]
        self.assertEqual(partial["status"], "failed")
        self.assertEqual(partial["failed_stage"], "physical_gpu_access")
        self.assertEqual(partial["checks"]["ssh_configuration_and_service"], "passed")
        self.assertEqual(partial["ssh"]["host_key_fingerprint"], "SHA256:existing-host")
        for mutation in mutations:
            mutation.assert_not_called()


if __name__ == "__main__":
    unittest.main()
