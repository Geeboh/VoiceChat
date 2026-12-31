"""Platform-neutral lifecycle fixtures plus Windows-only native handle tests."""
from argparse import Namespace
from contextlib import contextmanager
import threading
import http.client
import hashlib
import io
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "windows"))
sys.path.insert(0, str(ROOT / "src"))
import voicechat_windows as win
from voicechat.assets import Assets, AssetError, open_regular

@contextmanager
def private_temp():
    with tempfile.TemporaryDirectory() as work:
        if os.name == "nt":
            # Use the same owner/SYSTEM/Administrators trust domain as the launcher.
            script = r"""
$ErrorActionPreference = 'Stop'
$owner = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
$security = [System.Security.AccessControl.DirectorySecurity]::new()
$security.SetAccessRuleProtection($true, $false)
$security.SetOwner($owner)
foreach ($sid in @($owner.Value,'S-1-5-18','S-1-5-32-544')) {
    $rule = [System.Security.AccessControl.FileSystemAccessRule]::new(
        [System.Security.Principal.SecurityIdentifier]::new($sid),
        [System.Security.AccessControl.FileSystemRights]::FullControl,
        [System.Security.AccessControl.InheritanceFlags]3,
        [System.Security.AccessControl.PropagationFlags]::None,
        [System.Security.AccessControl.AccessControlType]::Allow)
    $security.AddAccessRule($rule)
}
Set-Acl -LiteralPath $env:VOICECHAT_TEST_TEMP -AclObject $security
"""
            # A pwsh parent exports a PSModulePath that can point Windows
            # PowerShell 5.1 at incompatible PowerShell 7 Security assemblies.
            # Use the available native shell with its own default module paths.
            shell = shutil.which("pwsh.exe") or shutil.which("powershell.exe")
            assert shell, "Native PowerShell required for ACL fixture"
            env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
            subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                           env={**env, "VOICECHAT_TEST_TEMP": work}, check=True)
        yield Path(work)


class FakeResponse(io.BytesIO):
    def __init__(self, body, status=200, headers=None):
        super().__init__(body)
        self.status, self.headers = status, headers or {}

    def geturl(self):
        return "https://model.example/file"


class WindowsPortableTests(unittest.TestCase):
    # Minimal signatures from the exact pinned upstream CLI source. The
    # executable's argv[0] may include spaces and Windows path separators.
    QWEN_HELP = ("qwentts.cpp fixture\n\n"
                 "Usage: C:\\Program Files\\VoiceChat\\tts-server.exe --model <gguf> --codec <gguf> [options]\n\n"
                 "  --device <name>\n  --host <ip>\n  --port <n>\n")
    WHISPER_HELP = ("\nusage: whisper-server.exe [options] \n\n"
                    "  --help\n  --threads\n  --model\n  --host\n  --port\n")

    def test_cli_probe_accepts_exact_pinned_exit_and_usage(self):
        for role, code, output in (("tts", 1, self.QWEN_HELP),
                                    ("stt", 0, self.WHISPER_HELP)):
            with self.subTest(role=role), patch.object(win.subprocess, "run",
                         return_value=subprocess.CompletedProcess([], code, output)) as run:
                binary = Path("runtime") / ("tts-server.exe" if role == "tts" else "whisper-server.exe")
                win.probe_runtime_cli(binary, role)
                self.assertEqual(run.call_args.args[0], [str(binary), "--help"])
                self.assertEqual(run.call_args.kwargs["cwd"], binary.parent)
                self.assertEqual(run.call_args.kwargs["stderr"], subprocess.STDOUT)
                self.assertEqual(run.call_args.kwargs["timeout"], 30)
                self.assertFalse(run.call_args.kwargs["check"])

    def test_cli_probe_rejects_missing_help_wrong_exit_and_loader_failure(self):
        cases = (
            ("tts", 1, "DLL not found"),
            ("tts", 1, "Usage: other [options]"),
            ("tts", 0, self.QWEN_HELP),
            ("tts", 3221225781, ""),
            ("tts", 1, self.WHISPER_HELP),
            ("tts", 1, self.QWEN_HELP.replace("--device <name>", "")),
            ("stt", 1, self.WHISPER_HELP),
            ("stt", 0, "unexpected output"),
        )
        for role, code, output in cases:
            with self.subTest(role=role, code=code, output=output), patch.object(
                    win.subprocess, "run", return_value=subprocess.CompletedProcess([], code, output)):
                with self.assertRaisesRegex(RuntimeError, f"exit {code};"):
                    win.probe_runtime_cli(Path("runtime/server.exe"), role)
        for error in (OSError("loader unavailable"), subprocess.TimeoutExpired(["server"], 30)):
            with patch.object(win.subprocess, "run", side_effect=error):
                with self.assertRaisesRegex(RuntimeError, "CLI probe could not run"):
                    win.probe_runtime_cli(Path("runtime/server.exe"), "tts")

    def test_interrupted_runtime_promotion_reuses_identical_bytes_and_cache(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            build = root / "build" / "tts" / (win.QWEN_REV + "-Vulkan")
            binary = build / "Release" / "tts-server.exe"
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b"native runtime fixture")
            (build / "CMakeCache.txt").write_text("already configured")
            source = root / "sources" / "pinned"
            digest = win.sha(binary)
            base = root / "runtimes" / "tts" / (win.QWEN_REV + "-Vulkan")
            promoted = base / digest / binary.name
            record = base / "receipt.json"
            with patch.object(win, "get_source", return_value=source), \
                 patch.object(win, "command") as cmake, \
                 patch.object(win, "probe_runtime_cli", side_effect=RuntimeError("bad help")):
                with self.assertRaisesRegex(RuntimeError, "bad help"):
                    win.build_runtime(root, "tts", "Vulkan", 6)
            self.assertFalse(record.exists())
            self.assertEqual(promoted.read_bytes(), binary.read_bytes())
            before = promoted.stat().st_mtime_ns
            with patch.object(win, "get_source", return_value=source), \
                 patch.object(win, "command") as cmake, \
                 patch.object(win, "probe_runtime_cli") as probe:
                runtime = win.build_runtime(root, "tts", "Vulkan", 6)
                # Keep the pinned source and incremental CMake validation;
                # no --clean-first, deletion, or re-copy of verified bytes.
                self.assertEqual(cmake.call_count, 2)
                self.assertIn("--build", cmake.call_args.args[0])
                self.assertNotIn("--clean-first", cmake.call_args.args[0])
                probe.assert_called_once_with(promoted, "tts")
            self.assertEqual(promoted.stat().st_mtime_ns, before)
            self.assertEqual(win.read_json(record), runtime)
            self.assertEqual(runtime["sha256"], digest)
            self.assertEqual(win.verify_runtime(root, runtime, "tts"), promoted)

    def test_corrupt_staged_runtime_never_receives_receipt(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            binary = root / "build" / "tts" / (win.QWEN_REV + "-Vulkan") / "Release" / "tts-server.exe"
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b"good")
            base = root / "runtimes" / "tts" / (win.QWEN_REV + "-Vulkan")
            staged = base / win.sha(binary) / binary.name
            staged.parent.mkdir(parents=True)
            staged.write_bytes(b"bad")
            with patch.object(win, "get_source", return_value=root / "source"), \
                 patch.object(win, "command"), patch.object(win, "probe_runtime_cli") as probe:
                with self.assertRaisesRegex(RuntimeError, "Existing runtime bytes changed"):
                    win.build_runtime(root, "tts", "Vulkan", 6)
                probe.assert_not_called()
            self.assertFalse((base / "receipt.json").exists())
            self.assertEqual(staged.read_bytes(), b"bad")

    def test_model_pins_reuse_shared_baseline(self):
        pins = win.model_specs()
        self.assertEqual(len(pins), 3)
        self.assertEqual(pins[0][2], "b7ee2e8c7459c3bea99da23e3d178125a7d1713c")
        self.assertEqual(pins[2][3], "ggml-base.en.bin")
        self.assertTrue(all(len(item[-1]) == 64 for item in pins))
        full = win.model_specs(True)
        self.assertEqual(len(full), 4)
        self.assertEqual(len({item[3] for item in full}), 4)
        self.assertIn(win.BASE_MODEL, [item[3:] for item in full])
        self.assertEqual([item for item in full if "tokenizer" in item[3]],
                         [item for item in pins if "tokenizer" in item[3]])

    def test_resume_download_verifies_exact_range_and_digest(self):
        body = b"voicedata"
        digest = hashlib.sha256(body).hexdigest()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "model.gguf"
            partial = path.with_suffix(".gguf.partial")
            partial.write_bytes(body[:3])
            with patch("urllib.request.urlopen", return_value=FakeResponse(body[3:], 206,
                       {"Content-Range": f"bytes 3-{len(body)-1}/{len(body)}"})) as fetch:
                win.download("https://model.example/file", path, len(body), digest)
                self.assertEqual(fetch.call_args.args[0].get_header("Range"), "bytes=3-")
            self.assertEqual(path.read_bytes(), body)
            self.assertFalse(partial.exists())
            with patch("urllib.request.urlopen", side_effect=AssertionError("network reused")):
                win.download("https://model.example/file", path, len(body), digest)

    def test_refuse_range_ignored_and_preserve_partial(self):
        body = b"voicedata"
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "model.gguf"
            partial = path.with_suffix(".gguf.partial")
            partial.write_bytes(body[:3])
            with patch("urllib.request.urlopen", return_value=FakeResponse(body)):
                with self.assertRaises(RuntimeError):
                    win.download("https://model.example/file", path, len(body), hashlib.sha256(body).hexdigest())
            self.assertEqual(partial.read_bytes(), body[:3])
            self.assertFalse(path.exists())

    def test_bad_digest_remains_partial_never_active(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "model.gguf"
            with patch("urllib.request.urlopen", return_value=FakeResponse(b"xxxxxxxx")):
                with self.assertRaises(RuntimeError):
                    win.download("https://model.example/file", path, 8, hashlib.sha256(b"original").hexdigest())
            self.assertFalse(path.exists())
            self.assertEqual(path.with_suffix(".gguf.partial").read_bytes(), b"xxxxxxxx")

    def test_polystrata_discovery_uses_exact_model_not_guessed(self):
        cfg = {"llm": {"api_key_env": ""}}
        args = Namespace(polystrata=True, llm_url=None, llm_model=None, llm_key_env=None)
        with patch.object(win, "local_get", return_value={"data": [{"id": "psw-aggressive"}]}):
            win.configure_llm(cfg, args)
        self.assertEqual(cfg["llm"]["model"], "psw-aggressive")
        self.assertEqual(cfg["llm"]["base_url"], win.POLYSTRATA)
        with patch.object(win, "local_get", return_value={"data": [{"id": "a"}, {"id": "b"}]}):
            with self.assertRaises(RuntimeError):
                win.configure_llm(cfg, args)

    def test_listener_must_be_exact_owned_loopback(self):
        sample = "  TCP 127.0.0.1:8080 0.0.0.0:0 LISTENING 42"
        with patch.object(win.subprocess, "check_output", return_value=sample):
            self.assertTrue(win.owned_listener(8080, 42))
            self.assertFalse(win.owned_listener(8080, 43))
        with patch.object(win.subprocess, "check_output", return_value=sample+"\n  TCP 0.0.0.0:8080 0.0.0.0:0 LISTENING 99"):
            self.assertFalse(win.owned_listener(8080, 42))

    def test_config_pointer_refuses_path_traversal(self):
        with self.assertRaises(RuntimeError):
            win.config_path(Path.cwd(), {"config_id": "../outside"})

    def test_failed_install_leaves_active_receipt_untouched(self):
        args = Namespace(app_only=True, polystrata=False, llm_url=None, llm_model=None, llm_key_env=None,
                         tts_url=None, stt_url=None, backend="Vulkan", jobs=6, stt_threads=4)
        with private_temp() as work:
            root, vault = Path(work) / "root", Path(work) / "vault"
            root.mkdir(); vault.mkdir()
            cfg = win.load(require_token=False)
            cfg.update(access_token="fixture-" + "x" * 48, state_dir=str(root / "state"), audio_dir=str(vault / "assets"))
            previous = {"release": "a"*64, "config_id": win.stage_config(root, cfg), "runtime": None}
            win.atomic_json(root / "active.json", previous)
            before = (root / "active.json").read_bytes()
            with patch.object(win, "tools_available"), patch.object(win, "port_free"), \
                 patch.object(win, "stage_release", return_value=("b"*64, ROOT)), \
                 patch.object(win, "command"), patch.object(win, "start", side_effect=RuntimeError("failed readiness")), \
                 patch.object(win.shutil, "disk_usage", return_value=Namespace(free=20*win.GIB)), \
                 patch.dict(os.environ), patch.object(tempfile, "tempdir", tempfile.tempdir):
                with self.assertRaisesRegex(RuntimeError, "failed readiness"):
                    win.install(args, root, vault)
            self.assertEqual((root / "active.json").read_bytes(), before)
            self.assertFalse((root / "previous.json").exists())

    def test_successful_install_switches_single_pointer_after_probe(self):
        args = Namespace(app_only=True, polystrata=False, llm_url=None, llm_model=None, llm_key_env=None,
                         tts_url=None, stt_url=None, backend="Vulkan", jobs=6, stt_threads=4)
        with private_temp() as work:
            root, vault = Path(work) / "root", Path(work) / "vault"
            root.mkdir(); vault.mkdir()
            cfg = win.load(require_token=False)
            cfg.update(access_token="fixture-" + "x" * 48, state_dir=str(root / "state"), audio_dir=str(vault / "assets"))
            old = {"release": "a"*64, "config_id": win.stage_config(root, cfg), "runtime": None}
            win.atomic_json(root / "active.json", old)
            def probe(*_, **kw):
                self.assertEqual(win.read_json(root / "active.json"), old)
                self.assertTrue(kw["probe_only"])
            with patch.object(win, "tools_available"), patch.object(win, "port_free"), \
                 patch.object(win, "stage_release", return_value=("b"*64, ROOT)), \
                 patch.object(win, "command"), patch.object(win, "start", side_effect=probe), \
                 patch.object(win.shutil, "disk_usage", return_value=Namespace(free=20*win.GIB)), \
                 patch.dict(os.environ), patch.object(tempfile, "tempdir", tempfile.tempdir):
                win.install(args, root, vault)
            self.assertEqual(win.read_json(root / "previous.json"), old)
            new = win.read_json(root / "active.json")
            self.assertEqual(new["release"], "b"*64)
            self.assertEqual(win.load(win.config_path(root, new))["access_token"], cfg["access_token"])


    def test_native_clone_install_keeps_pinned_runtime_config(self):
        args = Namespace(app_only=False, polystrata=False, llm_url=None, llm_model=None,
                         llm_key_env=None, tts_url=None, stt_url=None, backend="Vulkan",
                         enable_cloning=True, clone_backend="CPU", jobs=6, stt_threads=4)
        with private_temp() as work:
            root, vault = work / "root", work / "vault"
            root.mkdir(); vault.mkdir()
            def build(_root, role, backend, jobs):
                return {"role": role, "backend": backend}
            with patch.object(win, "native_prerequisites"), patch.object(win, "port_free") as port, \
                 patch.object(win, "stage_release", return_value=("b"*64, ROOT)), \
                 patch.object(win, "command"), patch.object(win, "start"), \
                 patch.object(win, "model_paths") as models, patch.object(win, "build_runtime", side_effect=build), \
                 patch.object(win.shutil, "disk_usage", return_value=Namespace(free=20*win.GIB)), \
                 patch.dict(os.environ), patch.object(tempfile, "tempdir", tempfile.tempdir):
                win.install(args, root, vault)
            config = win.load(win.config_path(root, win.read_json(root / "active.json")))
            active = win.read_json(root / "active.json")
            self.assertEqual(active["runtime"]["clone"]["backend"], "CPU")
            self.assertEqual(active["runtime"]["tts"]["backend"], "Vulkan")
            self.assertTrue(config["clone_studio"]["enabled"])
            self.assertEqual(config["clone_studio"]["model_id"], "qwen3-tts-base")
            self.assertTrue(config["tts"]["runtime_id"].endswith(win.QWEN_REV))
            models.assert_called_once_with(vault, acquire=True, include_clone=True)
            self.assertIn(unittest.mock.call(8082), port.call_args_list)

    def test_integrated_backend_private_stores_and_http(self):
        from voicechat.server import Application, Server
        from voicechat.pronunciation_lexicon import PronunciationLexicon
        from voicechat.profiles import ProfileStore
        from voicechat.personas import PersonaStore
        with private_temp() as work:
            config = win.load(require_token=False)
            state, assets = work / "state", work / "assets"
            state.mkdir()
            config.update(access_token="x"*48, audio_dir=str(assets), state_dir=str(state))
            config["tts"].update(runtime_id="fixture-runtime", model_revision="fixture-model")
            config["clone_studio"].update(enabled=True, model_id="qwen3-tts-base")
            app = Application(config)
            self.assertEqual(app.clone_studio.protected_source_ids(), set())
            lexicon = app.lexicon
            lexicon.add("example", "ex ample", 0)
            self.assertEqual(PronunciationLexicon(state / "pronunciation.json").get()["revision"], 1)
            profile = app.profiles.create("Aster", "Saved voice", ["Aster"])
            persona = app.personas.create(profile["item_id"], profile["revision"], "Rowan",
                                           personality="Friendly")
            profiles = ProfileStore(state / "voice-profiles.json", runtime_id="fixture-runtime",
                                    model_revision="fixture-model")
            self.assertEqual(PersonaStore(state / "personas.json", profiles)
                             .get(persona["persona_id"])["personality"], "Friendly")
            conv = app.conversations.create("local-owner", {"turns": [{"role": "user", "text": "Hi"}]})
            self.assertEqual(app.conversations.list("local-owner")["conversations"][0]["conversation_id"],
                             conv["conversation_id"])
            srv = Server(("127.0.0.1", 0), app)
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:
                for route in ("/api/status", "/api/assets", "/api/conversations", "/api/pronunciation",
                              "/api/vocal-palette", "/api/studio", "/api/clone-studio/status", "/api/voice-personas"):
                    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
                    try:
                        conn.request("GET", route, headers={"Authorization": "Bearer " + config["access_token"]})
                        response = conn.getresponse()
                        self.assertEqual(response.status, 200, (route, response.read()))
                    finally:
                        conn.close()
            finally:
                srv.shutdown(); srv.server_close(); thread.join(10)


@unittest.skipUnless(os.name == "nt", "requires actual Windows kernel")
class NativeWindowsTests(unittest.TestCase):
    def test_open_regular_native_handle(self):
        with private_temp() as work:
            path = Path(work) / "file"
            path.write_bytes(b"private")
            with open_regular(path) as file:
                self.assertEqual(file.read(), b"private")
            with self.assertRaises((OSError, AssetError)):
                open_regular(Path(work))

    def test_junction_rejected_and_outside_preserved(self):
        with private_temp() as work:
            root = Path(work)
            outside = root / "outside"; outside.mkdir()
            marker = outside / "keep"; marker.write_bytes(b"keep")
            junction = root / "junction"
            result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(outside)],
                                    capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            try:
                from voicechat.platform_storage import canonical_plain_path, UnsafeFileError
                with self.assertRaises(UnsafeFileError):
                    canonical_plain_path(junction / "new-assets")
                with self.assertRaises(AssetError):
                    Assets(junction / "new-assets")
                self.assertFalse((outside / "new-assets").exists())
                self.assertEqual(marker.read_bytes(), b"keep")
            finally:
                junction.rmdir()

    def test_plain_ntfs_alias_and_new_suffix(self):
        from voicechat.platform_storage import canonical_plain_path
        with private_temp() as work:
            # Windows runner TEMP may use a short (8.3) name. This is not
            # a symlink, and an as-yet nonexistent child must remain safe.
            root = canonical_plain_path(work)
            self.assertTrue(os.path.samefile(work, root))
            child = canonical_plain_path(work / "new-child")
            self.assertEqual(child, root / "new-child")
            self.assertFalse(child.exists())

    def test_purge_fails_closed(self):
        with private_temp() as work:
            assets = Assets(Path(work) / "assets")
            self.assertFalse(assets.permanent_removal_supported)
            with self.assertRaises(AssetError):
                assets.preview_purge(["a"*32])
            with self.assertRaises(AssetError):
                assets.purge("a"*32, "PURGE")

    def test_untrusted_acl_refused(self):
        from voicechat.platform_storage import private_directory, private_mkdir, UnsafeFileError
        with private_temp() as root:
            child = root / "acl-test"
            private_mkdir(child)
            private_directory(child)
            # Explicitly grant Everyone read permission on a disposable fixture.
            subprocess.run(["icacls.exe", str(child), "/grant", "*S-1-1-0:(R)"],
                           check=True, capture_output=True)
            with self.assertRaises(UnsafeFileError):
                private_directory(child)
            with self.assertRaises(UnsafeFileError):
                private_mkdir(child / "must-not-create")
            self.assertFalse((child / "must-not-create").exists())

    def test_owned_job_closes_child(self):
        from windows_job import Job
        with Job() as job:
            proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
            try:
                job.assign(proc)
            except BaseException:
                proc.terminate()
                proc.wait(timeout=10)
                raise
        self.assertIsNotNone(proc.wait(timeout=10))


if __name__ == "__main__":
    unittest.main()
