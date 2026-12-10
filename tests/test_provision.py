"""Host provisioning guards: no real Proxmox or host mutations are performed."""
import copy
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("provision", Path(__file__).parents[1] / "scripts/proxmox_create.py")
provision = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(provision)


class ProvisionTests(unittest.TestCase):
    def setUp(self):
        self.plan = {"ctid": 900, "cores": 4, "memory_mib": 16384, "disk_gib": 48,
                     "storage": "local-zfs", "bridge": "vmbr0", "models_host": "/array/models",
                     "source_revision": "a" * 40}
        self.state = {"schema_version": 1, "plan": self.plan, "identity": "b" * 32, "completed": ["template", "create"]}
        self.text = "\n".join(("arch: amd64", "ostype: ubuntu", "unprivileged: 1", "hostname: voicechat-900",
            "cores: 4", "memory: 16384", "swap: 0", "onboot: 1", "features: keyctl=1,nesting=1",
            "rootfs: local-zfs:subvol-900-disk-0,size=48G", "net0: name=eth0,bridge=vmbr0,hwaddr=BC:24:11:23:27:E5,ip=dhcp,type=veth",
            "description: VoiceChat bootstrap " + self.state["identity"]))
        self.render = Path("/dev/dri/renderD128")

    def test_expected_fresh_config_accepted(self):
        provision.validate_config(self.text, self.state, self.render)

    def test_shared_mount_and_managed_device_accepted(self):
        self.state["render_gid"] = 993
        self.state["completed"].extend(["shared-group-and-mount", "managed-render-device"])
        text = self.text + "\n" + "\n".join(provision.IDMAP) + "\nmp0: /array/models,mp=/opt/models,acl=1,replicate=0\ndev0: /dev/dri/renderD128,uid=0,gid=993,mode=0660\n"
        provision.validate_config(text, self.state, self.render)

    def test_conflicting_config_never_adopted(self):
        bad = [self.text.replace("memory: 16384", "memory: 8192"), self.text.replace("unprivileged: 1", "unprivileged: 0"),
               self.text.replace("disk-0,size=48G", "disk-0,size=96G"), self.text.replace("subvol-900", "subvol-580"),
               self.text.replace("bridge=vmbr0", "bridge=vmbr1"), self.text + "\nmp0: /array/models-other,mp=/opt/models,acl=1,replicate=0",
               self.text + "\nmp0: /array/models,mp=/somewhere-else,acl=1,replicate=0", self.text + "\nmp1: /other,mp=/other",
               self.text + "\nlxc.mount.entry: /etc etc none bind 0 0", self.text + "\nhookscript: local:snippets/shell.sh",
               self.text + "\n[pending]\n", self.text + "\nlock: backup"]
        for value in bad:
            with self.subTest(value=value), self.assertRaises((ValueError, RuntimeError)):
                provision.validate_config(value, self.state, self.render)

    def test_completed_mapping_requires_actual_map_and_mount(self):
        self.state["completed"].append("shared-group-and-mount")
        with self.assertRaisesRegex(RuntimeError, "completed storage"):
            provision.validate_config(self.text, self.state, self.render)

    def test_completed_device_requires_actual_attachment(self):
        self.state["completed"].append("managed-render-device")
        with self.assertRaisesRegex(RuntimeError, "completed render"):
            provision.validate_config(self.text, self.state, self.render)

    def test_unknown_render_ownership_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "render-device"):
            provision.validate_config(self.text + "\ndev0: /dev/dri/renderD128,gid=999,mode=0666", self.state, self.render)

    def test_early_template_failure_can_resume_without_ct(self):
        self.state["completed"] = []
        self.assertEqual(provision.check_resume(self.state, self.plan, None), "before-create")

    def test_ambiguous_partial_creation_requires_inspection(self):
        self.state["completed"] = ["template"]
        with self.assertRaisesRegex(RuntimeError, "ambiguous partial"):
            provision.check_resume(self.state, self.plan, self.text)

    def test_missing_previously_created_ct_not_recreated(self):
        with self.assertRaisesRegex(RuntimeError, "automatic recreation"):
            provision.check_resume(self.state, self.plan, None)

    def test_changed_source_or_plan_cannot_resume(self):
        changed = dict(self.plan, source_revision="c" * 40)
        with self.assertRaisesRegex(RuntimeError, "identical plan"):
            provision.check_resume(self.state, changed, self.text)

    def test_changed_ssh_key_or_user_cannot_resume(self):
        self.plan["ssh"] = {"user": "omp", "public_key_sha256": "d" * 64,
                            "guest_sudo": "passwordless-root-in-guest"}
        for change in ({"public_key_sha256": "e" * 64}, {"user": "another"},
                       {"guest_sudo": "different"}):
            changed = copy.deepcopy(self.plan)
            changed["ssh"].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(RuntimeError, "identical plan"):
                provision.check_resume(self.state, changed, self.text)

    def test_no_ssh_opt_in_does_not_load_helper(self):
        with patch.object(provision, "load_gpu_test_helper") as helper:
            self.assertIsNone(provision.ssh_request(None, None))
        helper.assert_not_called()

    def test_ssh_user_requires_explicit_public_key_before_host_operations(self):
        with patch.object(provision, "command") as command, patch.object(provision, "state_write") as write:
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                provision.main(["--ctid", "900", "--apply", "--ssh-user", "omp"])
        self.assertEqual(error.exception.code, 2)
        command.assert_not_called()
        write.assert_not_called()

    def test_private_key_rejected_before_source_or_proxmox_operations(self):
        with tempfile.TemporaryDirectory() as temp:
            key = Path(temp) / "mistaken-private-key"
            key.write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nprivate-material-must-not-be-logged\n")
            stderr = io.StringIO()
            with patch.object(provision, "command") as command, patch.object(provision, "state_write") as write:
                with redirect_stderr(stderr), self.assertRaises(SystemExit) as error:
                    provision.main(["--ctid", "900", "--apply", "--ssh-public-key", str(key)])
            self.assertEqual(error.exception.code, 2)
            self.assertNotIn("private-material-must-not-be-logged", stderr.getvalue())
            command.assert_not_called()
            write.assert_not_called()

    def test_handoff_must_match_saved_identity_revision_and_client_key(self):
        self.plan["ssh"] = {"user": "omp", "public_key_sha256": "d" * 64,
                            "guest_sudo": "passwordless-root-in-guest"}
        report = {"schema_version": 1, "identity": self.state["identity"], "ctid": 900,
                  "source_revision": "a" * 40, "ssh_user": "omp", "public_key_sha256": "d" * 64,
                  "status": "ready_for_omp"}
        provision.validate_handoff(report, self.state)
        provision.validate_handoff(dict(report, status="failed"), self.state)
        for change in ({"identity": "e" * 32}, {"ctid": 901}, {"ctid": "900"},
                       {"source_revision": "b" * 40}, {"ssh_user": "root"},
                       {"public_key_sha256": "f" * 64}, {"status": "passed-everything"}):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                provision.validate_handoff(dict(report, **change), self.state)

    def test_failed_stage_records_failure_and_remains_resumable(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "ct.conf"
            config.write_text(self.text)
            state_file = root / "state.json"
            event_file = root / "events.jsonl"
            def fail():
                raise RuntimeError("fixture startup failure")
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, "startup failure"):
                provision.run_stage("gpu-test-ssh-handoff", fail, self.state, state_file, event_file,
                                    config, self.render)
            saved = json.loads(state_file.read_text())
            self.assertEqual(saved["last_status"], "failed")
            self.assertNotIn("gpu-test-ssh-handoff", saved["completed"])
            events = [json.loads(line) for line in event_file.read_text().splitlines()]
            self.assertEqual([item["event"] for item in events], ["stage_started", "stage_failed"])
            self.assertGreaterEqual(events[-1]["elapsed_seconds"], 0)
            self.assertEqual(event_file.stat().st_mode & 0o777, 0o600)
            self.assertEqual(provision.check_resume(saved, self.plan, self.text), "configured")

    def test_completed_stage_revalidates_config_before_skipping(self):
        self.state["completed"].append("gpu-test-ssh-handoff")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "ct.conf"
            config.write_text(self.text.replace("unprivileged: 1", "unprivileged: 0"))
            called = []
            with self.assertRaisesRegex(RuntimeError, "unprivileged"):
                provision.run_stage("gpu-test-ssh-handoff", lambda: called.append(True), self.state,
                                    root / "state.json", root / "events.jsonl", config, self.render)
            self.assertEqual(called, [])
            self.assertFalse((root / "events.jsonl").exists())

    def test_transient_readiness_refresh_executes_again_without_saved_completion(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "ct.conf"
            config.write_text(self.text)
            called = []
            for _ in range(2):
                with redirect_stdout(io.StringIO()):
                    provision.run_stage("ssh-readiness-refresh", lambda: called.append(True), self.state,
                                        root / "state.json", root / "events.jsonl", config, self.render,
                                        remember=False)
            self.assertEqual(called, [True, True])
            self.assertNotIn("ssh-readiness-refresh", self.state["completed"])
            events = [json.loads(line)["event"] for line in (root / "events.jsonl").read_text().splitlines()]
            self.assertEqual(events, ["stage_started", "stage_completed"] * 2)

    def test_handoff_pull_rejects_other_guest_report_and_preserves_existing_copy(self):
        self.plan["ssh"] = {"user": "omp", "public_key_sha256": "d" * 64,
                            "guest_sudo": "passwordless-root-in-guest"}
        wrong = {"schema_version": 1, "identity": "f" * 32, "ctid": 900,
                 "source_revision": "a" * 40, "ssh_user": "omp", "public_key_sha256": "d" * 64,
                 "status": "ready_for_omp"}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            existing = root / "900-handoff.json"
            existing.write_text("keep previous report")
            def fake_pull(args, **kwargs):
                self.assertEqual(args[:3], ["pct", "exec", 900])
                self.assertTrue(kwargs["capture"])
                self.assertTrue(str(args[-1]).startswith("/etc/voicechat/"))
                return json.dumps(wrong) if str(args[-1]).endswith(".json") else "Wrong guest"
            with patch.object(provision, "STATE_DIR", root), patch.object(provision, "command", side_effect=fake_pull):
                with self.assertRaisesRegex(RuntimeError, "identity"):
                    provision.pull_handoff(self.state)
            self.assertEqual(existing.read_text(), "keep previous report")

    def test_event_log_does_not_follow_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            victim = root / "untouched"
            victim.write_text("keep")
            event = root / "events.jsonl"
            event.symlink_to(victim)
            with self.assertRaises(OSError):
                provision.log_event(event, self.state, "stage_started", stage="fixture")
            self.assertEqual(victim.read_text(), "keep")

    def managed_client_fixture(self):
        request = {"public_key_sha256": "d" * 64, "client_key_fingerprints": ["SHA256:" + "A" * 43]}
        receipt = {"schema_version": 1, "client_ctid": 580, "client_user": "root", "target_ctid": 900,
                   "private_key_path": "/root/.ssh/voicechat/ct-900/id_ed25519", "public_key_sha256": "d" * 64,
                   "client_key_fingerprints": list(request["client_key_fingerprints"]),
                   "public_key_path": "/var/lib/voicechat-provision/omp-client-580-900.pub"}
        return request, receipt

    def test_matching_managed_client_receipt_keeps_frozen_plan_unchanged(self):
        request, receipt = self.managed_client_fixture()
        self.plan["ssh"] = {"user": "omp", "public_key_sha256": request["public_key_sha256"],
                            "guest_sudo": "passwordless-root-in-guest"}
        before = copy.deepcopy(self.plan)
        validated = provision.validate_ssh_client_receipt(receipt, request, 900, receipt["public_key_path"])
        provision.remember_ssh_client(self.state, validated, request)
        provision.remember_ssh_client(self.state, validated, request)
        self.assertEqual(self.state["ssh_client"], receipt)
        self.assertEqual(self.plan, before)
        self.assertNotIn("ssh_client", self.plan)

    def test_managed_client_receipt_rejects_wrong_identity_types_key_and_source(self):
        request, receipt = self.managed_client_fixture()
        changes = [{"schema_version": True}, {"schema_version": 2}, {"client_ctid": "580"},
                   {"client_ctid": 900}, {"target_ctid": 901}, {"client_user": "voice"},
                   {"private_key_path": "/root/.ssh/id_ed25519"}, {"public_key_sha256": "e" * 64},
                   {"client_key_fingerprints": ["SHA256:" + "B" * 43]},
                   {"client_key_fingerprints": "not-a-list"}, {"public_key_path": "/tmp/another.pub"},
                   {"extra_identity": "unverified"}]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                provision.validate_ssh_client_receipt(dict(receipt, **change), request, 900, receipt["public_key_path"])

    def test_client_receipt_private_file_guards(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "receipt.json"
            path.write_text("{}")
            path.chmod(0o600)
            directory = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0)
            cases = [SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_uid=0, st_size=2),
                     SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=1000, st_size=2),
                     SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=0, st_size=20000),
                     SimpleNamespace(st_mode=stat.S_IFIFO | 0o600, st_uid=0, st_size=0)]
            for info in cases:
                with self.subTest(info=info), patch.object(provision.Path, "lstat", return_value=directory):
                    with patch.object(provision.os, "fstat", return_value=info), self.assertRaises(ValueError):
                        provision.read_root_private_file(path)
            linked = root / "linked.json"
            linked.symlink_to(path)
            with self.assertRaisesRegex(ValueError, "symlinks"):
                provision.read_root_private_file(linked)
            unsafe_parent = SimpleNamespace(st_mode=stat.S_IFDIR | 0o777, st_uid=0)
            with patch.object(provision.Path, "lstat", return_value=unsafe_parent), self.assertRaisesRegex(ValueError, "parents"):
                provision.read_root_private_file(path)

    def test_client_receipt_requires_key_and_does_not_replace_saved_client(self):
        request, receipt = self.managed_client_fixture()
        with patch.object(provision, "read_root_private_file") as reader:
            with self.assertRaisesRegex(ValueError, "requires --ssh-public-key"):
                provision.load_ssh_client_receipt(Path("/root/receipt.json"), None, 900, None)
            reader.assert_not_called()
        self.plan["ssh"] = {"user": "omp", "public_key_sha256": request["public_key_sha256"],
                            "guest_sudo": "passwordless-root-in-guest"}
        self.state["ssh_client"] = copy.deepcopy(receipt)
        with self.assertRaisesRegex(RuntimeError, "not replaced"):
            provision.remember_ssh_client(self.state, dict(receipt, client_ctid=579), request)
        self.assertEqual(self.state["ssh_client"], receipt)

    def test_partial_handoff_uses_exact_managed_client_path_and_rechecks_frozen_key(self):
        request, receipt = self.managed_client_fixture()
        self.plan["ssh"] = {"user": "omp", "public_key_sha256": request["public_key_sha256"],
                            "guest_sudo": "passwordless-root-in-guest"}
        self.state["ssh_client"] = receipt
        report = {"status": "failed", "ipv4": ["192.168.1.200"],
                  "client_key_fingerprints": request["client_key_fingerprints"]}
        markdown = "Use /path/to/OMP_PRIVATE_KEY with /path/to/voicechat-900-known_hosts."
        enriched, text = provision.add_client_handoff(report, markdown, self.state)
        self.assertEqual(enriched["status"], "failed")
        self.assertEqual(enriched["ssh_client"], receipt)
        self.assertIn("ssh -i /root/.ssh/voicechat/ct-900/id_ed25519", enriched["ssh_client_command"])
        self.assertIn("omp@192.168.1.200", enriched["ssh_client_command"])
        self.assertIn("StrictHostKeyChecking=yes", enriched["ssh_client_command"])
        self.assertNotIn("/path/to/", text)
        self.assertIn("CT `580`", text)
        self.assertEqual(enriched["ssh_client_known_hosts"]["status"], "preparation_pending")
        self.assertNotIn("ssh_client", report)
        self.plan["ssh"]["public_key_sha256"] = "f" * 64
        with self.assertRaisesRegex(ValueError, "digest"):
            provision.add_client_handoff(report, markdown, self.state)

    def test_duplicate_existing_subgid_grants_are_recognized(self):
        text = "root:1000:1\nroot:1000:1\nroot:100000:65536\n"
        self.assertTrue(provision.mapped_grant(text, 1000, 1))
        self.assertTrue(provision.mapped_grant(text, 100000, 65536))
        self.assertFalse(provision.mapped_grant(text, 999, 2))

    def test_ctid_must_be_explicit(self):
        with self.assertRaises(SystemExit) as error:
            provision.main([])
        self.assertEqual(error.exception.code, 2)

    def test_pct_child_sets_scoped_public_umask(self):
        with patch.object(provision.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout="")) as run:
            provision.command(["pct", "status", "900"])
        child = run.call_args.kwargs["preexec_fn"]
        with patch.object(provision.os, "umask") as umask:
            child()
        umask.assert_called_once_with(0o022)

    def test_payload_ignores_unlisted_files_and_rejects_changed_files(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp)
            expected = ["scripts/lifecycle.py", "bootstrap.sh", "config/config.example.json"]
            for name in expected:
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture")
            (source / "MANIFEST.sha256").write_text("".join(hashlib.sha256((source / name).read_bytes()).hexdigest() + "  " + name + "\n" for name in expected))
            (source / "private.txt").write_text("must never enter payload")
            self.assertEqual(provision.payload_files(source), expected + ["MANIFEST.sha256"])
            (source / expected[0]).write_text("changed")
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                provision.payload_files(source)

    def test_atomic_state_cannot_follow_symlink(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            victim = root / "untouched"
            victim.write_text("keep")
            state = root / "state.json"
            state.symlink_to(victim)
            with self.assertRaisesRegex(RuntimeError, "symlink"):
                provision.state_write(state, self.state)
            self.assertEqual(victim.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
