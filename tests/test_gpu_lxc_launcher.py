"""Interactive launcher contracts; run only inside the isolated test VM.

The production target-selection functions run in Bash with a real pseudo-terminal.
Only pvesh is replaced. No Proxmox files, guests, keys or network services are used.
"""
import errno
import fcntl
import os
from pathlib import Path
import pty
import select
import subprocess
import tempfile
import termios
import time
import unittest


LAUNCHER = Path(__file__).parents[1] / "create-voicechat-gpu-lxc.sh"


class LauncherTargetTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="voicechat-ctid-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.calls = self.root / "pvesh-calls"
        fake = self.root / "pvesh"
        fake.write_text("#!/bin/sh\n"
                        "printf '%s\\n' \"$*\" >> \"$VOICECHAT_TEST_PVESH_CALLS\"\n"
                        "printf '%s' \"$VOICECHAT_TEST_NEXTID\"\n"
                        "exit \"$VOICECHAT_TEST_PVESH_EXIT\"\n")
        fake.chmod(0o755)
        self.environment = dict(os.environ,
                                PATH=str(self.root) + os.pathsep + os.environ.get("PATH", ""),
                                VOICECHAT_TEST_PVESH_CALLS=str(self.calls),
                                VOICECHAT_TEST_NEXTID="583\n", VOICECHAT_TEST_PVESH_EXIT="0")
        self.source = LAUNCHER.read_text()
        # Execute the actual helpers without entering the host-only installer.
        # The launcher has no production switch that bypasses host verification.
        self.functions = self.source[self.source.index("fail() {"):self.source.index("while (($#)); do")]
        self.program = ("set -Eeuo pipefail\n" + self.functions
                        + '\nchosen=$(select_target_ctid "$1" "$2")\n'
                        + 'printf "SELECTED=%s\\n" "$chosen"\n')

    def without_terminal(self, requested="", resume=False):
        return subprocess.run(["bash", "-c", self.program, "voicechat-ctid-test", requested, str(int(resume))],
                              env=self.environment, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=10, start_new_session=True)

    def with_terminal(self, answers, requested="", resume=False):
        master, slave = pty.openpty()

        def session():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        child = subprocess.Popen(["bash", "-c", self.program, "voicechat-ctid-test", requested, str(int(resume))],
                                 env=self.environment, stdin=slave, stdout=slave, stderr=slave,
                                 preexec_fn=session, close_fds=True)
        os.close(slave)
        output = bytearray()
        try:
            if answers:
                os.write(master, answers.encode())
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                ready, _, _ = select.select([master], [], [], 0.1)
                if ready:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError as error:
                        if error.errno == errno.EIO:
                            break
                        raise
                    if not chunk:
                        break
                    output.extend(chunk)
                elif child.poll() is not None:
                    break
            else:
                self.fail("Target-selection fixture exceeded its deadline: " + output.decode(errors="replace"))
            return child.wait(timeout=2), output.decode(errors="replace")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=2)
            os.close(master)

    def test_enter_uses_proxmox_cluster_default_and_exact_read_only_api(self):
        code, output = self.with_terminal("\n")
        self.assertEqual(code, 0, output)
        self.assertIn("New LXC container number [583]:", output)
        self.assertIn("SELECTED=583", output)
        self.assertEqual(self.calls.read_text(), "get /cluster/nextid --output-format json\n")

    def test_older_pvesh_json_string_is_accepted(self):
        self.environment["VOICECHAT_TEST_NEXTID"] = '"800"\n'
        code, output = self.with_terminal("\n")
        self.assertEqual(code, 0, output)
        self.assertIn("SELECTED=800", output)

    def test_user_can_override_default(self):
        code, output = self.with_terminal("921\n")
        self.assertEqual(code, 0, output)
        self.assertIn("SELECTED=921", output)

    def test_invalid_interactive_inputs_are_reprompted_without_new_lookup(self):
        code, output = self.with_terminal("abc\n99\n1000000000\n000583\n934\n")
        self.assertEqual(code, 0, output)
        self.assertIn("SELECTED=934", output)
        self.assertEqual(output.count("Enter an integer from 100 to 999999999"), 4)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)

    def test_explicit_ctid_works_without_terminal_or_lookup(self):
        result = self.without_terminal("924")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "SELECTED=924\n")
        self.assertFalse(self.calls.exists())

    def test_headless_omission_refuses_instead_of_silently_allocating(self):
        result = self.without_terminal()
        self.assertEqual(result.returncode, 2)
        self.assertIn("Supply --ctid ID explicitly", result.stderr)
        self.assertFalse(self.calls.exists())

    def test_resume_requires_explicit_saved_id_even_with_terminal(self):
        code, output = self.with_terminal("\n", resume=True)
        self.assertEqual(code, 2, output)
        self.assertIn("--resume requires --ctid ID", output)
        self.assertFalse(self.calls.exists())
        result = self.without_terminal("582", resume=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "SELECTED=582\n")

    def test_explicit_invalid_ctids_fail_before_lookup(self):
        for value in ("99", "1000000000", "0582", "-1", "582;touch nowhere", "5.82e2", "True"):
            with self.subTest(value=value):
                result = self.without_terminal(value)
                self.assertEqual(result.returncode, 2)
                self.assertIn("CTID must be an integer", result.stderr)
                self.assertFalse(self.calls.exists())

    def test_api_failure_does_not_guess_an_id(self):
        self.environment["VOICECHAT_TEST_PVESH_EXIT"] = "255"
        code, output = self.with_terminal("\n")
        self.assertEqual(code, 2, output)
        self.assertIn("Next-ID lookup failed", output)
        self.assertNotIn("SELECTED=", output)
        self.assertNotIn("New LXC container number", output)

    def test_invalid_api_payloads_fail_closed(self):
        for value in ("", "true", "null", "{}", "[583]", "583.0", "99", "1000000000", '"0583"', "x" * 1025):
            with self.subTest(value=value[:30]):
                self.environment["VOICECHAT_TEST_NEXTID"] = value
                code, output = self.with_terminal("\n")
                self.assertEqual(code, 2, output)
                self.assertIn("invalid next guest ID", output)
                self.assertNotIn("SELECTED=", output)

    def test_terminal_eof_cancels_without_default_acceptance(self):
        code, output = self.with_terminal("\x04")
        self.assertEqual(code, 2, output)
        self.assertIn("Container selection cancelled", output)
        self.assertNotIn("SELECTED=", output)

    def test_target_selection_precedes_all_target_paths_and_mutations(self):
        selected = self.source.index('ctid=$(select_target_ctid "$ctid" "$resume")')
        for target in ('ssh_public_key="/var/lib/voicechat-provision/${ctid}',
                       'run_dir=$(mktemp -d "/var/tmp/voicechat-gpu-lxc-${ctid}',
                       'stage=prepare-client-key'):
            self.assertLess(selected, self.source.index(target))
        self.assertNotIn("ctid=582\n", self.source)

    def test_upgrade_flag_requires_explicit_reviewed_ref_and_resume(self):
        # Exercise the production argument parser and cross-option guards, stopping
        # before root/Proxmox checks. This fixture does not edit the launcher.
        before_host = self.source[:self.source.index('[[ $EUID -eq 0 && -d /etc/pve/lxc ]]')]
        for arguments in (("--upgrade-provisioner",),
                          ("--upgrade-provisioner", "--apply", "--resume", "--ctid", "582"),
                          ("--upgrade-provisioner", "--apply", "--resume", "--ref", "reviewed-ref"),
                          ("--upgrade-provisioner", "--apply", "--ctid", "582", "--ref", "reviewed-ref")):
            with self.subTest(arguments=arguments):
                result = subprocess.run(["bash", "-c", before_host, "voicechat-arguments", *arguments],
                                        env=self.environment, capture_output=True, text=True, timeout=10,
                                        start_new_session=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--upgrade-provisioner requires", result.stderr)
        program = before_host + '\nprintf "UPGRADE=%s REF=%s TARGET=%s\\n" "$upgrade_provisioner" "$source_ref" "$ctid"\n'
        result = subprocess.run(["bash", "-c", program, "voicechat-arguments", "--upgrade-provisioner",
                                 "--apply", "--resume", "--ctid", "582", "--ref", "reviewed-ref"],
                                env=self.environment, capture_output=True, text=True, timeout=10,
                                start_new_session=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "UPGRADE=1 REF=reviewed-ref TARGET=582\n")
        self.assertIn('(( !upgrade_provisioner )) || args+=(--upgrade-provisioner)', self.source)

    def test_retry_and_preview_guidance_keep_the_selected_target_explicit(self):
        self.assertIn('with --ctid %s --apply --resume.\\n\' "$ctid"', self.source)
        self.assertIn('plus --ctid $ctid --ref $revision --apply', self.source)


if __name__ == "__main__":
    unittest.main()
