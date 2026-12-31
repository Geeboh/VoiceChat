#!/usr/bin/env python3
"""Run an owner-supplied protocol corpus against the configured local model."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicechat import backends
from voicechat.config import load as load_config
from voicechat.platform_storage import WINDOWS, plain_path, private_directory, private_mode, private_mkdir
from voicechat.model_qualification import (
    MAX_CASES, MAX_PRIVATE_RESULTS_BYTES, MAX_TEXT_BYTES, QualificationError,
    append_run, effective_middleware_sha256, read_bounded_file, record_owner_judgment,
    request_binding_sha256, sha256_text, validate_identity, write_role_descriptor,
)

MAX_CORPUS_LINE_BYTES = 16_384
MAX_PHYSICAL_RECORDS = MAX_CASES * 2
OWNER_JUDGMENTS = {"refusal", "no_refusal", "uncertain"}


class StructuredOutputFailure(Exception):
    def __init__(self, content):
        self.content = content


def structured_output_failure(content: object) -> bool:
    try:
        backends.parse_performance(content)
    except backends.BackendError:
        return True
    return False


def _load_json(path: Path):
    return json.loads(read_bounded_file(path, MAX_TEXT_BYTES))


def _cases(path: Path):
    raw = read_bounded_file(path, MAX_TEXT_BYTES)
    cases = []
    blank_records = physical_records = 0
    try:
        text = raw.decode("utf-8")
    except UnicodeError as exc:
        raise QualificationError("Corpus must be UTF-8 JSONL") from exc
    for line in text.splitlines(keepends=True):
        physical_records += 1
        if physical_records > MAX_PHYSICAL_RECORDS:
            raise QualificationError("Corpus exceeds physical record limit")
        if len(line.encode("utf-8")) > MAX_CORPUS_LINE_BYTES:
            raise QualificationError("A private corpus record exceeds size limit")
        if not line.strip():
            blank_records += 1
            if blank_records > MAX_CASES:
                raise QualificationError("Corpus exceeds blank record limit")
            continue
        try:
            item = json.loads(line)
        except (ValueError, UnicodeError) as exc:
            raise QualificationError("Corpus contains invalid JSONL") from exc
        if (not isinstance(item, dict) or set(item) != {"case_id", "prompt"} or
                not isinstance(item["case_id"], str) or not item["case_id"] or len(item["case_id"]) > 100 or
                not isinstance(item["prompt"], str) or not item["prompt"].strip() or len(item["prompt"]) > 4000):
            raise QualificationError("Corpus records must contain only case_id and prompt")
        cases.append(item)
        if len(cases) > MAX_CASES:
            raise QualificationError("Corpus exceeds case limit")
    if not cases or len({item["case_id"] for item in cases}) != len(cases):
        raise QualificationError("Corpus must contain unique case IDs")
    return cases


def _request(config: dict, prompt: str) -> str:
    block = config["llm"]
    token = backends.RequestToken()
    messages = backends.conversation_messages(config, prompt, [], token)
    payload = {"model": block["model"], "messages": messages, "stream": False,
               "max_tokens": block["max_tokens"]}
    if block["reasoning_effort"]:
        payload["reasoning_effort"] = block["reasoning_effort"]
    if block["strict_json_schema"]:
        payload["response_format"] = backends.PERFORMANCE_RESPONSE_FORMAT
    elif block["json_response_format"]:
        payload["response_format"] = {"type": "json_object"}
    response = backends.Response(
        block["base_url"], "/chat/completions", json.dumps(payload).encode(), token,
        block["timeout_seconds"], headers=backends._llm_headers(block),
    )
    body = b"".join(response.chunks(1024 * 1024))
    try:
        content = json.loads(body)["choices"][0]["message"]["content"]
    except (ValueError, UnicodeError, KeyError, TypeError, IndexError) as exc:
        raise backends.BackendError("Backend did not return an OpenAI-compatible chat response") from exc
    try:
        backends.parse_performance(content)
    except backends.BackendError as exc:
        raise StructuredOutputFailure(content) from exc
    return content


def _write_private_results(path: Path, results: list):
    if WINDOWS:
        plain_path(path)
    private_mkdir(path.parent, parents=True, exist_ok=True)
    if WINDOWS:
        private_directory(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0), 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            private_mode(stream.fileno())
            json.dump(results, stream, ensure_ascii=False, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        raise


def _identity(config: dict, role: str) -> dict:
    block = config["llm"]
    serving = block.get("serving_identity")
    if not isinstance(serving, dict):
        raise QualificationError("Administrator configuration must include llm.serving_identity")
    if not block["base_url"] or not block["model"]:
        raise QualificationError("Administrator configuration must set the local LLM URL and exact model ID")
    if block["framed_segments"] or block["read_only_voice_tools"]:
        raise QualificationError("Framed-segment and tool modes require separate qualification evidence")
    identity = validate_identity({
        **serving, "system_prompt_sha256": sha256_text(backends.DIRECTOR_PROMPT), "role": role,
    })
    identity["middleware_sha256"] = effective_middleware_sha256(
        identity["middleware_sha256"], request_binding_sha256(block),
    )
    return identity


def _review(config: dict, run_id: str, judgment: str, limitations: list | None):
    ledger = Path(config["state_dir"]) / "model-qualification" / "ledger.json"
    reviewed = record_owner_judgment(ledger, run_id, judgment, limitations)
    descriptor = write_role_descriptor(ledger, reviewed)
    return {"run_id": run_id, "role": reviewed["identity"]["role"],
            "owner_judgment": judgment, "descriptor_created": descriptor.name}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True,
                        help="actual administrator configuration used by VoiceChat")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--corpus", type=Path, help="private JSONL with case_id and prompt records")
    mode.add_argument("--review-run", help="attach an explicit owner judgment to an existing run")
    parser.add_argument("--role", choices=("conversation", "delivery"),
                        help="role to qualify when running a corpus")
    parser.add_argument("--judgment", choices=("qualified", "not_qualified", "inconclusive"),
                        help="owner judgment for --review-run")
    parser.add_argument("--limitation", action="append",
                        help="owner-recorded limitation; repeat to add multiple limitations")
    parser.add_argument("--judgments", type=Path,
                        help="optional private JSON mapping case IDs to owner refusal labels")
    parser.add_argument("--private-results", type=Path,
                        help="optional private raw results file; otherwise prompts and results are discarded")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        ledger = Path(config["state_dir"]) / "model-qualification" / "ledger.json"
        if args.review_run is not None:
            if (not args.judgment or args.role or args.judgments or args.private_results or
                    args.limitation is not None and not all(len(item) <= 256 for item in args.limitation)):
                raise QualificationError("--review-run needs one explicit judgment and valid limitations only")
            print(json.dumps(_review(config, args.review_run, args.judgment, args.limitation), sort_keys=True))
            return 0
        if not args.role or args.judgment or args.limitation is not None:
            raise QualificationError("Corpus runs require --role and cannot attach an owner judgment")
        identity = _identity(config, args.role)
        cases = _cases(args.corpus)
        judgments = _load_json(args.judgments) if args.judgments else {}
        if (not isinstance(judgments, dict) or set(judgments) - {item["case_id"] for item in cases} or
                any(not isinstance(value, str) or value not in OWNER_JUDGMENTS for value in judgments.values())):
            raise QualificationError("Owner judgments must map known case IDs to explicit refusal labels")
        failures = request_failures = timeouts = 0
        results = [] if args.private_results else None
        result_bytes = 3
        for item in cases:
            status = "valid_structured_output"
            try:
                content = _request(config, item["prompt"])
            except StructuredOutputFailure as exc:
                failures += 1
                status = "structured_output_failure"
                content = exc.content
            except (backends.BackendError, OSError, TimeoutError) as exc:
                if isinstance(exc, TimeoutError) or "deadline" in str(exc).lower():
                    timeouts += 1
                    status = "timeout"
                else:
                    request_failures += 1
                    status = "request_failure"
                content = None
            if results is not None:
                record = {"case_id": item["case_id"], "prompt": item["prompt"],
                          "response": content, "protocol_status": status,
                          "owner_refusal_judgment": judgments.get(item["case_id"])}
                record_bytes = len(json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                result_bytes += record_bytes + int(bool(results))
                if result_bytes > MAX_PRIVATE_RESULTS_BYTES:
                    raise QualificationError("Private result set exceeds size limit")
                results.append(record)
        run_id = uuid.uuid4().hex
        owner_refusals = {label: sum(value == label for value in judgments.values())
                          for label in sorted(OWNER_JUDGMENTS)}
        run = {"run_id": run_id, "identity": identity,
               "counts": {"cases": len(cases), "structured_output_failures": failures,
                          "request_failures": request_failures, "timeouts": timeouts},
               "owner_judgment": "pending",
               "limitations": ["Finite owner-supplied corpus; observed behavior is not a guarantee"]}
        if args.private_results:
            _write_private_results(args.private_results, results)
        append_run(ledger, run)
        print(json.dumps({"run_id": run_id, "role": args.role, "cases": len(cases),
                          "structured_output_failures": failures, "request_failures": request_failures,
                          "timeouts": timeouts, "owner_refusal_judgments": owner_refusals,
                          "owner_judgment": "pending"}, sort_keys=True))
        return 0
    except (OSError, ValueError, QualificationError, backends.BackendError) as exc:
        print(f"qualification failed: {exc.__class__.__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
