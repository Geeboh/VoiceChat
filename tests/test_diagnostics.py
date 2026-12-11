import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile


ROOT = Path(__file__).resolve().parents[1]


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / filename)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


collector = module("diagnostic_collector", "collect-diagnostics.py")
analyzer = module("benchmark_analyzer", "analyze-benchmark.py")


def measurement(label="warm_01", status="completed", complete=True):
    return {"label": label, "started_utc": "2026-12-03T06:00:00Z", "status": status, "complete": complete,
            "time_to_first_pcm_ms": 55.0, "total_request_seconds": 1.2, "audio_seconds": 5.76,
            "rtf": 1.2 / 5.76, "request": {"input": "PRIVATE WORDS", "instructions": "PRIVATE DIRECTION"},
            "human_ratings": {"naturalness_1_to_5": None, "direction_following_1_to_5": None,
                              "voice_consistency_1_to_5": None, "notes": "PRIVATE NOTE"}}


class CollectorTests(unittest.TestCase):
    def test_configuration_projection_excludes_tokens_urls_and_environment_names(self):
        config = {"access_token": "SECRET-TOKEN-" * 8, "allowed_origins": ["https://private-server.example"],
                  "llm": {"base_url": "http://private-llm:8080/v1", "model": "PRIVATE_MODEL", "api_key_env": "PRIVATE_ENV_NAME"},
                  "tts": {"base_url": "http://private-tts:8080", "supports_instructions": True}}
        text = json.dumps(collector.safe_config(config))
        for private in ("SECRET-TOKEN", "private-server", "private-llm", "PRIVATE_MODEL", "PRIVATE_ENV_NAME"):
            self.assertNotIn(private, text)
        self.assertIn('"token_configured": true', text)

    def test_runtime_manifest_is_whitelist_only(self):
        result = collector.safe_runtime({"source_commit": "a" * 40, "model": "/private/path/secret.gguf",
                                         "access_token": "SECRET", "cmake_options": ["-DSECRET=secret"],
                                         "model_files": [{"filename": "model.gguf", "bytes": 123, "sha256": "b" * 64}]})
        self.assertEqual(result["source_commit"], "a" * 40)
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("SECRET", json.dumps(result))
        self.assertFalse(result["model_bytes_rehashed"])

    def test_known_credentials_and_authorization_patterns_are_redacted(self):
        secret = "some-long-secret-token"
        text = collector.redact('Authorization: Bearer abcdefghijklmnop\n{"access_token":"another-secret"}\n' + secret, [secret])
        self.assertNotIn(secret, text)
        self.assertNotIn("abcdefghijklmnop", text)
        self.assertNotIn("another-secret", text)

    def test_bounded_command_does_not_capture_unlimited_logs(self):
        result = collector.bounded_command([sys.executable, "-c", "print('x' * 100000)"], limit=1024)
        self.assertTrue(result["truncated"])
        self.assertLessEqual(len(result["output"]), 1024)

    def test_application_capability_projection_includes_voice_tool_and_turn_flags(self):
        class Response:
            status = 200

            def __init__(self, payload):
                self.payload = json.dumps(payload).encode()

            def read(self, _limit):
                return self.payload

        class Connection:
            def __init__(self, payload):
                self.payload = payload

            def request(self, *_args, **_kwargs):
                pass

            def getresponse(self):
                return Response(self.payload)

            def close(self):
                pass

        connections = iter((Connection({"application": "voicechat", "status": "ok", "version": "1.0"}),
                            Connection({"llm": {"qualification": "not assessed", "limitations": ["private corpus note"],
                                                "configured_model": "private-model"},
                                        "capabilities": {"read_only_voice_tools": True,
                                                          "automatic_turn_detection": True,
                                                          "unrecognized_private_flag": True}})))
        with patch.object(collector.http.client, "HTTPConnection", side_effect=lambda *_args, **_kwargs: next(connections)):
            result = collector.local_app({"listen_port": 8765, "access_token": "x" * 32})
        self.assertEqual(result["declared_capabilities"], {
            "read_only_voice_tools": True, "automatic_turn_detection": True})
        self.assertEqual(result["declared_model_qualification"], "not assessed")
        self.assertNotIn("private corpus note", json.dumps(result))
        self.assertNotIn("private-model", json.dumps(result))


    def test_diagnostic_bundle_analysis_returns_redacted_findings(self):
        report = {"schema_version": 1, "tool_version": "0.1.0", "created_utc": "2026-12-10T00:00:00Z",
                  "configuration": {"backends": {name: {"endpoint_configured": name != "stt"}
                                                   for name in ("llm", "tts", "stt")}},
                  "application": {"status": "ok", "application_liveness": True},
                  "completeness": {"acceptance_status": "NOT_EVALUATED",
                                   "missing_evidence": ["tts_benchmark", "private text"]},
                  "facts": {}, "services": {}}
        raw = json.dumps(report).encode()
        manifest = {"schema_version": 1, "files": [{"path": "report.json", "bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest()}], "audio_included": False,
                    "raw_configuration_included": False}
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "diagnostics.zip"
            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("report.json", raw)
                archive.writestr("bundle-manifest.json", json.dumps(manifest))
            result = collector.analyze_bundle(path)
        self.assertEqual(result["health"], "healthy")
        self.assertEqual(result["missing_backends"], ["stt"])
        self.assertEqual(result["missing_evidence"], ["tts_benchmark", "vulkan_enumeration"])
        self.assertEqual(result["unrecognized_evidence_gap_count"], 1)
        self.assertEqual(result["capture_evidence"], {"facts": True, "services": True,
            "runtime_provenance": False, "commands": False, "application": True, "vulkan": False, "logs": False})
        self.assertEqual(result["acceptance_status"], "NOT_EVALUATED")
        self.assertNotIn("private text", json.dumps(result))

    def test_unreadable_configuration_and_vulkan_outcomes_survive_archive_roundtrip(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for probe, captured in (({"status": "not_requested"}, False),
                                    ({"status": "collected", "exit_code": 1, "output": "error"}, False),
                                    ({"status": "collected", "exit_code": 0, "output": ""}, False),
                                    ({"status": "collected", "exit_code": 0, "output": "device listing"}, True)):
                with self.subTest(probe=probe), patch.object(collector, "host_facts", return_value={}), \
                     patch.object(collector, "local_app", return_value={"status": "unavailable"}), \
                     patch.object(collector.os, "geteuid", return_value=1000), \
                     patch.object(collector, "bounded_command", return_value={**probe, "output": probe.get("output", "")}):
                    report = collector.collect(root / "absent", include_vulkan=probe["status"] != "not_requested")
                    result = collector.analyze_bundle(collector.write_bundle(report, root)["archive"])
                    self.assertIsNone(result["missing_backends"])
                    self.assertIn("configuration_readability", result["missing_evidence"])
                    self.assertEqual(result["capture_evidence"]["vulkan"], captured)
                    self.assertEqual("vulkan_enumeration" in result["missing_evidence"], not captured)
                    self.assertEqual(result["acceptance_status"], "NOT_EVALUATED")

    def test_diagnostic_bundle_analysis_rejects_checksum_mismatch_extra_entries_and_symlinks(self):
        report = {"schema_version": 1, "tool_version": "0.1.0", "created_utc": "2026-12-10T00:00:00Z",
                  "configuration": {"backends": {name: {"endpoint_configured": True}
                                                   for name in ("llm", "tts", "stt")}},
                  "application": {"status": "unavailable"},
                  "completeness": {"acceptance_status": "NOT_EVALUATED", "missing_evidence": []}}
        raw = json.dumps(report).encode()
        manifest = {"schema_version": 1, "files": [{"path": "report.json", "bytes": len(raw),
                    "sha256": "0" * 64}], "audio_included": False, "raw_configuration_included": False}
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "bad.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("report.json", raw)
                archive.writestr("bundle-manifest.json", json.dumps(manifest))
            with self.assertRaises(ValueError):
                collector.analyze_bundle(path)
            manifest["files"][0]["sha256"] = hashlib.sha256(raw).hexdigest()
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("report.json", raw)
                archive.writestr("bundle-manifest.json", json.dumps(manifest))
                archive.writestr("unexpected.txt", "data")
            with self.assertRaises(ValueError):
                collector.analyze_bundle(path)
            with zipfile.ZipFile(path, "w") as archive:
                link = zipfile.ZipInfo("report.json")
                link.create_system = 3
                link.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(link, "target")
                archive.writestr("bundle-manifest.json", json.dumps(manifest))
            with self.assertRaises(ValueError):
                collector.analyze_bundle(path)
    def test_bundle_is_private_atomic_and_declares_missing_evidence(self):
        with tempfile.TemporaryDirectory() as work:
            config_path = Path(work) / "config.json"
            config_path.write_text(json.dumps({"access_token": "a" * 64, "llm": {"api_key_env": "PRIVATE_NAME"}}))
            with patch.object(collector, "host_facts", return_value={"machine": "fixture"}), \
                 patch.object(collector, "bounded_command", return_value={"status": "unavailable", "output": ""}), \
                 patch.object(collector, "local_app", return_value={"status": "unavailable"}):
                report = collector.collect(config_path)
            self.assertEqual(report["completeness"]["acceptance_status"], "NOT_EVALUATED")
            self.assertIn("human_listening_ratings", report["completeness"]["missing_evidence"])
            self.assertIn("production_model_qualification", report["completeness"]["missing_evidence"])
            result = collector.write_bundle(report, Path(work) / "output")
            self.assertEqual(stat.S_IMODE(Path(result["archive"]).stat().st_mode), 0o600)
            with zipfile.ZipFile(result["archive"]) as archive:
                self.assertEqual(set(archive.namelist()), {"report.json", "bundle-manifest.json"})
                raw = archive.read("report.json")
                self.assertNotIn(b"a" * 64, raw)
                self.assertNotIn(b"PRIVATE_NAME", raw)
                manifest = json.loads(archive.read("bundle-manifest.json"))
                self.assertEqual(manifest["files"][0]["sha256"], hashlib.sha256(raw).hexdigest())


    def test_fifo_configuration_cannot_hang_read(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "config.json"
            os.mkfifo(path)
            with self.assertRaises(ValueError):
                collector.read_json(path)


class AnalyzerTests(unittest.TestCase):
    def analyze_path(self, path):
        documents, info = analyzer.load_input(path)
        return analyzer.analyze(documents, info)

    def test_vram_and_gtt_peaks_are_independent_optional_observations(self):
        row = measurement()
        for vram, gtt, expected in ((1024, 8192, (1024, 8192)), (0, None, (0, None)),
                                    (10 ** 500, 4096, (None, 4096)), (None, False, (None, None))):
            with self.subTest(expected=expected):
                row["gpu_memory"] = {f"mem_info_{pool}_used": {"peak_observed_bytes": peak}
                                     for pool, peak in (("vram", vram), ("gtt", gtt)) if peak is not None}
                record = analyzer.analyze([("probe.json", 0, row)], {"warnings": []})["records"][0]
                self.assertEqual((record["whole_gpu_peak_vram_bytes"], record["whole_gpu_peak_gtt_bytes"]), expected)

    def test_summary_and_individual_records_are_deduplicated(self):
        row = measurement()
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "benchmark.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("run/warm_01.json", json.dumps(row))
                archive.writestr("run/summary.json", json.dumps({"results": [row]}))
                archive.writestr("run/audition.flac", b"not-read")
            result = self.analyze_path(path)
        self.assertEqual(result["counts"]["completed"], 1)
        self.assertEqual(result["counts"]["duplicate_records_removed"], 1)
        self.assertEqual(result["groups"]["explicitly_labelled_warm"]["first_pcm_ms"]["median"], 55)
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertFalse(result["input"]["audio_read"])
        self.assertIn("human_listening_ratings", result["completeness"]["missing_evidence"])

    def test_cancelled_partial_output_is_not_throughput_success(self):
        row = measurement("cancel_request", "client_disconnected", False)
        result = analyzer.analyze([("cancel.json", 0, row)], {"warnings": []})
        self.assertEqual(result["counts"]["cancelled"], 1)
        self.assertEqual(result["counts"]["completed"], 0)
        self.assertIsNone(result["records"][0]["rtf"])

    def test_incomplete_diagnostic_bundle_cannot_be_a_benchmark_pass(self):
        result = analyzer.analyze([("report.json", 0, {"configuration": {"readable": True}})], {"warnings": []})
        self.assertFalse(result["completeness"]["benchmark_metrics_present"])
        self.assertEqual(result["completeness"]["acceptance_status"], "NOT_EVALUATED")
        self.assertIn("completed_tts_request", result["completeness"]["missing_evidence"])

    def test_unlabelled_idle_metrics_do_not_invent_completion_or_warmth(self):
        row = {"first_audio_ms": 50, "generation_seconds": 1, "audio_seconds": 5, "rtf": 0.2, "idle_seconds": 10}
        result = analyzer.analyze([("idle.jsonl", 0, row)], {"warnings": []})
        self.assertEqual(result["counts"]["completion_unspecified"], 1)
        self.assertEqual(result["groups"]["explicitly_labelled_warm"]["requests"], 0)

    def test_unsafe_archive_paths_and_duplicate_members_are_refused(self):
        bad_names = ("../escape.json", "/absolute.json", "C:\\secret.json", "folder/../escape.json")
        with tempfile.TemporaryDirectory() as work:
            for index, name in enumerate(bad_names):
                path = Path(work) / f"bad-{index}.zip"
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr(name, "{}")
                with self.subTest(name=name), self.assertRaises(analyzer.InputError):
                    analyzer.load_input(path)
            path = Path(work) / "duplicate.zip"
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("same.json", "{}")
                    archive.writestr("same.json", "{}")
            with self.assertRaises(analyzer.InputError):
                analyzer.load_input(path)

    def test_zip_symlinks_and_high_ratio_json_are_refused(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "symlink.zip"
            entry = zipfile.ZipInfo("link.json")
            entry.create_system = 3
            entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(entry, "elsewhere")
            with self.assertRaises(analyzer.InputError):
                analyzer.load_input(path)
            path = Path(work) / "ratio.zip"
            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("large.json", json.dumps({"padding": "x" * (1024 * 1024 + 1)}))
            with self.assertRaises(analyzer.InputError):
                analyzer.load_input(path)

    def test_selected_json_hash_mismatch_refused(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "wrong-hash.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("warm.json", json.dumps(measurement()))
                archive.writestr("bundle-manifest.json", json.dumps({"files": [{"path": "warm.json", "sha256": "0" * 64}]}))
            with self.assertRaises(analyzer.InputError):
                analyzer.load_input(path)

    def test_missing_declared_json_is_reported(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "missing.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("bundle-manifest.json", json.dumps({"files": [{"path": "missing.json", "sha256": "0" * 64}]}))
            result = self.analyze_path(path)
        self.assertIn("complete_bundle_manifest", result["completeness"]["missing_evidence"])

    def test_fifo_input_does_not_block(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "data.json"
            os.mkfifo(path)
            with self.assertRaises(analyzer.InputError):
                analyzer.load_input(path)


if __name__ == "__main__":
    unittest.main()
