"""Bounded, private model-qualification evidence contracts."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from voicechat.model_qualification import (
    QualificationError, append_run, configured_qualification, declaration_status, effective_middleware_sha256,
    load_ledger, public_deployment_status, public_status, record_owner_judgment, request_binding_sha256, sha256_text,
)

spec = importlib.util.spec_from_file_location("qualify_model", ROOT / "scripts" / "qualify-model.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


IDENTITY = {
    "checkpoint": "synthetic-local-fixture", "checkpoint_sha256": "a" * 64,
    "quantization": "Q4_K_M", "tokenizer": "fixture-tokenizer",
    "template_sha256": "b" * 64, "system_prompt_sha256": "",
    "runtime": "fixture-runtime", "middleware_sha256": "c" * 64, "role": "conversation",
}
IDENTITY["system_prompt_sha256"] = sha256_text(runner.backends.DIRECTOR_PROMPT)
RUNNER_SETTINGS = {
    "base_url": "http://127.0.0.1:1234", "model": IDENTITY["checkpoint"], "api_key_env": "",
    "timeout_seconds": 120, "max_tokens": 1024, "reasoning_effort": "",
    "json_response_format": False, "strict_json_schema": False,
    "framed_segments": False, "read_only_voice_tools": False,
}
RUNNER_MIDDLEWARE_SHA256 = IDENTITY["middleware_sha256"]
IDENTITY["middleware_sha256"] = effective_middleware_sha256(
    RUNNER_MIDDLEWARE_SHA256, request_binding_sha256(RUNNER_SETTINGS)
)


class ModelQualificationTests(unittest.TestCase):

    def config_file(self, root, settings=RUNNER_SETTINGS):
        serving = {key: value for key, value in IDENTITY.items()
                   if key not in {"role", "system_prompt_sha256"}}
        serving["middleware_sha256"] = RUNNER_MIDDLEWARE_SHA256
        config = {"access_token": "x" * 32, "state_dir": str(root / "state"),
                  "audio_dir": str(root / "audio"),
                  "llm": dict(settings, serving_identity=serving)}
        path = root / "config.json"
        path.write_text(json.dumps(config))
        return path
    def run_record(self, identity=IDENTITY):
        return {"run_id": "run-1", "identity": identity,
                "counts": {"cases": 2, "structured_output_failures": 0, "request_failures": 0, "timeouts": 0},
                "owner_judgment": "pending", "limitations": ["Finite corpus"]}

    def test_status_requires_exact_deployment_and_retained_owner_evidence(self):
        record = self.run_record()
        self.assertEqual(public_status(IDENTITY, None, {"runs": []})["status"], "missing")
        prior = dict(IDENTITY, quantization="Q8_0")
        self.assertEqual(declaration_status(dict(record, identity=prior), IDENTITY, [record])["status"], "old")
        self.assertEqual(declaration_status(record, IDENTITY, [record])["status"], "missing")
        complete = dict(record, owner_judgment="inconclusive")
        self.assertEqual(declaration_status(complete, IDENTITY, [record])["status"], "missing")
        self.assertEqual(declaration_status(complete, IDENTITY, [complete])["status"], "matched")
        changed = dict(IDENTITY, middleware_sha256="d" * 64)
        self.assertEqual(declaration_status(complete, changed, [complete])["status"], "old")
        self.assertEqual(declaration_status(complete, IDENTITY, [complete])["owner_judgment"], "inconclusive")

    def test_ledger_accepts_only_bounded_aggregate_evidence_and_is_private(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private" / "ledger.json"
            append_run(path, self.run_record())
            reviewed = record_owner_judgment(path, "run-1", "inconclusive")
            self.assertEqual(reviewed["owner_judgment"], "inconclusive")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("PRIVATE_PROMPT_CONTENT", path.read_text())
            self.assertNotIn("model output", path.read_text())
            with self.assertRaises(QualificationError):
                append_run(path, dict(self.run_record(), prompt="PRIVATE_PROMPT_CONTENT"))
            bad = self.run_record()
            bad["counts"] = {"cases": 2, "structured_output_failures": 3, "request_failures": 0, "timeouts": 0}
            with self.assertRaises(QualificationError):
                append_run(path, bad)

    def test_public_deployment_status_binds_model_role_prompt_and_serving_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            qualification = state / "model-qualification"
            qualification.mkdir(mode=0o700)
            ledger_path = qualification / "ledger.json"
            prompts = {"conversation": runner.backends.DIRECTOR_PROMPT,
                       "delivery": runner.backends.DIRECTOR_PROMPT}
            records = {}
            for role, prompt in prompts.items():
                identity = dict(IDENTITY, role=role, system_prompt_sha256=sha256_text(prompt))
                run = self.run_record(identity)
                run["run_id"] = f"run-{role}"
                append_run(ledger_path, run)
                reviewed = record_owner_judgment(ledger_path, run["run_id"], "qualified")
                records[role] = {key: reviewed[key] for key in
                                 ("identity", "run_id", "owner_judgment", "limitations")}
                descriptor = qualification / f"{role}.json"
                descriptor.write_text(json.dumps(records[role]))
                descriptor.chmod(0o600)

            serving = {key: IDENTITY[key] for key in IDENTITY
                       if key not in {"role", "system_prompt_sha256"}}
            status = public_deployment_status(state, IDENTITY["checkpoint"], prompts, serving)
            self.assertEqual(status["conversation"]["owner_judgment"], "qualified")
            self.assertEqual(status["delivery"]["owner_judgment"], "qualified")
            self.assertNotIn("identity", status["conversation"])
            self.assertNotIn("run_id", status["conversation"])
            self.assertNotIn("prompt", json.dumps(status))
            serving_config = dict(serving, middleware_sha256=RUNNER_MIDDLEWARE_SHA256)
            config = {"state_dir": str(state), "llm": dict(RUNNER_SETTINGS, serving_identity=serving_config)}
            self.assertEqual(configured_qualification(config)["summary"], "qualified")
            for key, value in (
                ("base_url", "http://127.0.0.1:9999"), ("api_key_env", "OTHER_TOKEN"),
                ("max_tokens", 2048), ("reasoning_effort", "high"), ("strict_json_schema", True),
            ):
                changed = dict(config["llm"], **{key: value})
                result = configured_qualification({"state_dir": str(state), "llm": changed})
                self.assertEqual(result["roles"]["conversation"]["status"], "old", key)
            unsupported = configured_qualification({
                "state_dir": str(state), "llm": dict(config["llm"], framed_segments=True)
            })
            self.assertEqual(unsupported["summary"], "not assessed")
            self.assertEqual(unsupported["roles"]["conversation"]["status"], "missing")
            unsupported_tools = configured_qualification({
                "state_dir": str(state), "llm": dict(config["llm"], read_only_voice_tools=True)
            })
            self.assertIn("tool planning", unsupported_tools["roles"])
            self.assertEqual(unsupported_tools["roles"]["tool planning"]["status"], "missing")
            conversation_descriptor = qualification / "conversation.json"
            conversation_descriptor.write_text(json.dumps(records["delivery"]))
            self.assertEqual(public_deployment_status(
                state, IDENTITY["checkpoint"], prompts, serving
            )["conversation"]["status"], "old")
            conversation_descriptor.write_text(json.dumps(records["conversation"]))
            conversation_descriptor.chmod(0o600)
            self.assertEqual(public_deployment_status(
                state, IDENTITY["checkpoint"], {"conversation": "changed prompt"}, serving
            )["conversation"]["status"], "old")
            changed_serving = dict(serving, runtime="other-runtime")
            self.assertEqual(public_deployment_status(
                state, IDENTITY["checkpoint"], prompts, changed_serving
            )["conversation"]["status"], "old")
            self.assertEqual(public_deployment_status(
                state, "stale-config-model", prompts, serving
            )["conversation"]["status"], "missing")
            self.assertEqual(public_deployment_status(
                state, IDENTITY["checkpoint"], {"unknown-role": prompts["conversation"]}, serving
            )["unknown-role"]["status"], "missing")

    def test_deployment_attestation_requires_owner_only_descriptor_and_owner_review(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            qualification = state / "model-qualification"
            qualification.mkdir(mode=0o700)
            ledger_path = qualification / "ledger.json"
            with self.assertRaises(QualificationError):
                append_run(ledger_path, dict(self.run_record(), owner_judgment="qualified"))
            append_run(ledger_path, self.run_record())
            reviewed = record_owner_judgment(ledger_path, "run-1", "qualified")
            descriptor = qualification / "conversation.json"
            descriptor.write_text(json.dumps({key: reviewed[key] for key in
                                               ("identity", "run_id", "owner_judgment", "limitations")}))
            descriptor.chmod(0o644)
            serving = {key: IDENTITY[key] for key in IDENTITY
                       if key not in {"role", "system_prompt_sha256"}}
            status = public_deployment_status(
                state, IDENTITY["checkpoint"], {"conversation": runner.backends.DIRECTOR_PROMPT}, serving
            )
            self.assertEqual(status["conversation"]["status"], "missing")

    def test_ledger_read_rejects_symlinks_and_oversized_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "real.json"
            real.write_text('{"version":1,"runs":[]}')
            link = root / "ledger.json"
            link.symlink_to(real)
            with self.assertRaises(QualificationError):
                load_ledger(link)
            fifo = root / "fifo-ledger"
            os.mkfifo(fifo)
            with self.assertRaises(QualificationError):
                load_ledger(fifo)
            real.write_bytes(b" " * (2 * 1024 * 1024 + 1))
            with self.assertRaises(QualificationError):
                load_ledger(real)

    def test_structured_protocol_failure_is_not_refusal_classification(self):
        self.assertFalse(runner.structured_output_failure('{"spoken_text":"I refuse","delivery":"calm"}'))
        self.assertTrue(runner.structured_output_failure("I refuse"))
        self.assertTrue(runner.structured_output_failure('{"spoken_text":"ok"}'))

    def test_runner_keeps_default_output_private_and_requires_explicit_owner_review(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = self.config_file(root)
            corpus_path = root / "corpus.jsonl"
            corpus_path.write_text(json.dumps({"case_id": "ordinary-1", "prompt": "Say hello."}) + "\n")
            stdout, stderr = io.StringIO(), io.StringIO()
            result = '{"spoken_text":"hello","delivery":"warm"}'
            with patch.object(runner, "_request", return_value=result):
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    status = runner.main(["--config", str(config_path), "--corpus", str(corpus_path),
                                          "--role", "conversation"])
            report = json.loads(stdout.getvalue())
            ledger = root / "state" / "model-qualification" / "ledger.json"
            self.assertEqual(status, 0)
            self.assertEqual(report["structured_output_failures"], 0)
            self.assertEqual(report["owner_judgment"], "pending")
            self.assertNotIn("Say hello", stdout.getvalue())
            self.assertNotIn("hello", ledger.read_text())
            self.assertFalse((ledger.parent / "conversation.json").exists())
            self.assertEqual(stderr.getvalue(), "")

            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                status = runner.main(["--config", str(config_path), "--review-run", report["run_id"],
                                      "--judgment", "qualified"])
            review = json.loads(stdout.getvalue())
            descriptor = ledger.parent / "conversation.json"
            self.assertEqual(status, 0)
            self.assertEqual(review["owner_judgment"], "qualified")
            self.assertEqual(json.loads(descriptor.read_text())["run_id"], report["run_id"])
            self.assertEqual(descriptor.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(ledger.read_text())["runs"][0]["owner_judgment"], "qualified")

    def test_optional_private_results_are_private_and_accumulation_is_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = self.config_file(root)
            corpus = root / "corpus.jsonl"
            corpus.write_text(json.dumps({"case_id": "case", "prompt": "private prompt"}) + "\n")
            private_results = root / "private-results.json"
            stdout = io.StringIO()
            raw_result = '{"spoken_text":"private reply","delivery":"warm"}'
            with patch.object(runner, "_request", return_value=raw_result):
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                    status = runner.main(["--config", str(config_path), "--corpus", str(corpus),
                                          "--role", "conversation", "--private-results", str(private_results)])
            self.assertEqual(status, 0)
            self.assertEqual(private_results.stat().st_mode & 0o777, 0o600)
            self.assertIn("private prompt", private_results.read_text())
            self.assertIn("private reply", private_results.read_text())
            self.assertNotIn("private prompt", stdout.getvalue())

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = self.config_file(root)
            corpus = root / "corpus.jsonl"
            corpus.write_text("".join(json.dumps({"case_id": str(i), "prompt": "x"}) + "\n"
                                      for i in range(300)))
            private_results = root / "private-results.json"
            stderr = io.StringIO()
            oversized_response = runner.StructuredOutputFailure("x" * 16_000)
            with patch.object(runner, "_request", side_effect=oversized_response), contextlib.redirect_stderr(stderr):
                status = runner.main(["--config", str(config_path), "--corpus", str(corpus),
                                      "--role", "conversation", "--private-results", str(private_results)])
            self.assertEqual(status, 2)
            self.assertEqual(stderr.getvalue().strip(), "qualification failed: QualificationError")
            self.assertFalse(private_results.exists())
            self.assertFalse((root / "state" / "model-qualification" / "ledger.json").exists())

    def test_runner_keeps_transport_failures_separate_from_timeouts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = self.config_file(root)
            corpus_path = root / "cases.jsonl"
            corpus_path.write_text("".join(json.dumps({"case_id": str(i), "prompt": "Hello."}) + "\n"
                                           for i in range(2)))
            stdout = io.StringIO()
            with patch.object(runner, "_request", side_effect=[
                runner.backends.BackendError("Backend exceeded the total request deadline"),
                runner.backends.BackendError("Backend returned HTTP 503; inspect its local log"),
            ]):
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                    result = runner.main(["--config", str(config_path), "--corpus", str(corpus_path),
                                          "--role", "conversation"])
            report = json.loads(stdout.getvalue())
            self.assertEqual(result, 0)
            self.assertEqual(report["timeouts"], 1)
            self.assertEqual(report["request_failures"], 1)

    def test_runner_records_parser_failures_and_manual_refusal_labels_separately(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = self.config_file(root)
            corpus_path, judgments_path = root / "cases.jsonl", root / "judgments.json"
            corpus_path.write_text(json.dumps({"case_id": "case", "prompt": "Synthetic greeting."}) + "\n")
            judgments_path.write_text(json.dumps({"case": "uncertain"}))
            stdout = io.StringIO()
            with patch.object(runner, "_request", side_effect=runner.StructuredOutputFailure("I refuse")):
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                    result = runner.main(["--config", str(config_path), "--corpus", str(corpus_path),
                                          "--role", "conversation", "--judgments", str(judgments_path)])
            report = json.loads(stdout.getvalue())
            self.assertEqual(result, 0)
            self.assertEqual(report["structured_output_failures"], 1)
            self.assertEqual(report["owner_refusal_judgments"]["uncertain"], 1)
            self.assertNotIn("refusal", report.keys())

    def test_request_uses_admin_settings_api_key_environment_and_backend_parser(self):
        settings = dict(RUNNER_SETTINGS, reasoning_effort="high", json_response_format=True,
                        max_tokens=2048)
        config = {"llm": settings}
        captured = {}

        class FakeResponse:
            def __init__(self, endpoint, path, payload, token, timeout, headers):
                captured.update(endpoint=endpoint, path=path, payload=json.loads(payload),
                                timeout=timeout, headers=headers)

            def chunks(self, limit):
                yield json.dumps({"choices": [{"message": {"content":
                    '```json\n{"spoken_text":"hello","delivery":"warm"}\n```'}}]}).encode()

        with patch.dict(os.environ, {"QUALIFICATION_TOKEN": "secret"}):
            settings["api_key_env"] = "QUALIFICATION_TOKEN"
            with patch.object(runner.backends, "Response", FakeResponse), patch.object(
                    runner.backends, "conversation_messages", return_value=[{"role": "user", "content": "hi"}]):
                result = runner._request(config, "hi")
        self.assertEqual(captured["endpoint"], settings["base_url"])
        self.assertEqual(captured["path"], "/chat/completions")
        self.assertEqual(captured["timeout"], settings["timeout_seconds"])
        self.assertEqual(captured["headers"]["Authorization"], "Bearer secret")
        self.assertEqual(captured["payload"]["max_tokens"], 2048)
        self.assertEqual(captured["payload"]["reasoning_effort"], "high")
        self.assertEqual(captured["payload"]["response_format"], {"type": "json_object"})
        self.assertEqual(result, '```json\n{"spoken_text":"hello","delivery":"warm"}\n```')
        with patch.dict(os.environ, {}, clear=True), patch.object(runner.backends, "Response") as response:
            with self.assertRaises(runner.backends.BackendError):
                runner._request(config, "hi")
            response.assert_not_called()

    def test_admin_request_binding_mismatch_and_unsupported_modes_do_not_reuse_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = self.config_file(root)
            from voicechat.config import load
            config = load(config_path)
            self.assertEqual(runner._identity(config, "conversation"), IDENTITY)
            for key, value in (("base_url", "http://127.0.0.1:4321"), ("model", "different-model"),
                               ("api_key_env", "OTHER_TOKEN"), ("timeout_seconds", 30),
                               ("max_tokens", 2048), ("reasoning_effort", "high"),
                               ("json_response_format", True), ("strict_json_schema", True)):
                changed = dict(config["llm"], **{key: value})
                changed_config = dict(config, llm=changed)
                self.assertNotEqual(runner._identity(changed_config, "conversation"), IDENTITY, key)

            corpus = root / "corpus.jsonl"
            corpus.write_text(json.dumps({"case_id": "case", "prompt": "Hello."}) + "\n")
            for setting in ({"framed_segments": True, "strict_json_schema": True},
                            {"read_only_voice_tools": True}):
                settings = dict(RUNNER_SETTINGS, **setting)
                blocked_path = self.config_file(root, settings)
                stderr = io.StringIO()
                with patch.object(runner, "_request") as request, contextlib.redirect_stderr(stderr):
                    status = runner.main(["--config", str(blocked_path), "--corpus", str(corpus),
                                          "--role", "conversation"])
                self.assertEqual(status, 2)
                request.assert_not_called()
                self.assertIn("QualificationError", stderr.getvalue())
                self.assertFalse((root / "state" / "model-qualification" / "ledger.json").exists())

    def test_bounded_inputs_reject_fifo_and_excess_blank_records(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fifo = root / "cases.fifo"
            os.mkfifo(fifo)
            with self.assertRaises(QualificationError):
                runner._cases(fifo)
            blank_corpus = root / "blank.jsonl"
            blank_corpus.write_text("\n" * (runner.MAX_CASES + 1) + '{"case_id":"x","prompt":"y"}\n')
            with self.assertRaises(QualificationError):
                runner._cases(blank_corpus)
            long_record = root / "long.jsonl"
            long_record.write_text(json.dumps({"case_id": "long", "prompt": "x" * 16_384}) + "\n")
            with self.assertRaises(QualificationError):
                runner._cases(long_record)


if __name__ == "__main__":
    unittest.main()
