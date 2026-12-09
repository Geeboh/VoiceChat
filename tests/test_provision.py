"""Host provisioning guards: no real Proxmox or host mutations are performed."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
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
