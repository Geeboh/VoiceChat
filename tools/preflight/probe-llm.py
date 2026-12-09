#!/usr/bin/env python3
"""Bounded, standard-library-only local LLM streaming probe.

Exit codes: 0 = incremental answer observed; 2 = local/configuration error;
3 = answer completed but incremental delivery not demonstrated;
4 = HTTP/network/protocol failure or no answer; 5 = time/size/event limit;
130 = interrupted. No response text, reasoning text, or API key is logged.
"""
from __future__ import annotations

import argparse
import datetime as dt
import http.client
import json
import multiprocessing as mp
import os
from pathlib import Path
import re
import socket
import ssl
import sys
import time
from urllib.parse import urlsplit
import uuid

VERSION = "0.1.0"
MAX_TOKENS = 80
MAX_EVENTS = 4096
LOG_EVENTS = 160
ARRIVAL_SEPARATION_MS = 10.0
PROMPT = (
    "Explain the difference between a microphone and a speaker in two short "
    "sentences. Answer directly in fewer than 45 words."
)


class ProbeError(Exception):
    pass


def text_length(value) -> int:
    if isinstance(value, str):
        return len(value) if value.strip() else 0
    if isinstance(value, list):
        return sum(len(part["text"]) for part in value
                   if isinstance(part, dict) and isinstance(part.get("text"), str) and part["text"].strip()
                   and part.get("type", "text") in {"text", "output_text"})
    return 0


def probe_worker(pipe, config: dict) -> None:
    """Network work stays in a disposable process, bounding even stalled DNS."""
    started = time.monotonic()
    connection = None
    events = 0
    byte_count = 0
    batch = 0
    completed = False
    format_used = "sse" if config["protocol"] == "openai" else "ndjson"

    def emit(kind: str, **fields):
        nonlocal events
        events += 1
        if events > MAX_EVENTS and kind != "result":
            raise ProbeError("event_limit")
        pipe.send({"event": kind, "elapsed_ms": round((time.monotonic() - started) * 1000, 3), **fields})

    def parse_payload(raw: bytes, nonstream: bool = False) -> bool:
        nonlocal format_used
        if config["protocol"] == "openai" and raw.strip() == b"[DONE]":
            emit("completion", marker="done_sentinel")
            return True
        try:
            obj = json.loads(raw)
        except (ValueError, UnicodeError):
            raise ProbeError("invalid_json") from None
        if not isinstance(obj, dict):
            raise ProbeError("unexpected_json_shape")
        if obj.get("error") is not None:
            raise ProbeError("server_error_object")
        if config["protocol"] == "openai":
            choices = obj.get("choices", [])
            if not isinstance(choices, list):
                raise ProbeError("unexpected_json_shape")
            if not choices:
                return False  # Usage-only or other empty chunks are not answer text.
            choice = choices[0]
            if not isinstance(choice, dict):
                raise ProbeError("unexpected_json_shape")
            delta = choice.get("delta")
            if not isinstance(delta, dict):
                delta = choice.get("message", {})
                nonstream = isinstance(delta, dict) and bool(delta)
            if not isinstance(delta, dict):
                raise ProbeError("unexpected_json_shape")
            answer = text_length(delta.get("content"))
            reasoning = text_length(delta.get("reasoning_content") or delta.get("reasoning"))
            done = choice.get("finish_reason") is not None or nonstream
        else:
            message = obj.get("message", {})
            if not isinstance(message, dict):
                raise ProbeError("unexpected_json_shape")
            answer = text_length(message.get("content"))
            reasoning = text_length(message.get("thinking"))
            done = obj.get("done") is True
        if nonstream:
            format_used = "single_json_response"
        if answer or reasoning:
            emit("content", batch=batch, answer_characters=answer, reasoning_characters=reasoning)
        if done:
            emit("completion", marker="response_complete" if nonstream else "finish_field")
        return done

    try:
        if config["protocol"] == "openai":
            payload = {"model": config["model"], "messages": [{"role": "user", "content": PROMPT}],
                       "stream": True, "max_tokens": MAX_TOKENS, "temperature": 0}
        else:
            payload = {"model": config["model"], "messages": [{"role": "user", "content": PROMPT}],
                       "stream": True, "options": {"num_predict": MAX_TOKENS, "temperature": 0}}
        headers = {"Content-Type": "application/json", "Accept-Encoding": "identity",
                   "Accept": "text/event-stream" if config["protocol"] == "openai" else "application/x-ndjson"}
        if config["api_key"]:
            headers["Authorization"] = "Bearer " + config["api_key"]
        if config["scheme"] == "https":
            connection = http.client.HTTPSConnection(config["host"], config["port"],
                timeout=config["timeout_seconds"], context=ssl.create_default_context())
        else:
            connection = http.client.HTTPConnection(config["host"], config["port"], timeout=config["timeout_seconds"])
        # http.client connects directly: no ambient HTTP proxy, redirect following,
        # .netrc credentials, or disabled certificate verification.
        started = time.monotonic()
        emit("request_started")
        connection.request("POST", config["path"], body=json.dumps(payload).encode("utf-8"), headers=headers)
        response = connection.getresponse()
        content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type not in {"text/event-stream", "application/json", "application/x-ndjson", "application/ndjson"}:
            content_type = "other_or_absent"
        emit("headers", status=response.status, content_type=content_type)
        if response.status != 200:
            raise ProbeError("http_status")
        if response.getheader("Content-Encoding", "identity").lower() not in {"", "identity"}:
            raise ProbeError("unexpected_content_encoding")
        pending = b""
        sse_data: list[bytes] = []
        all_body = bytearray()
        sse_seen = False
        first_line = True
        while not completed:
            room = config["max_bytes"] - byte_count
            if room <= 0:
                raise ProbeError("byte_limit")
            chunk = response.read1(min(4096, room))
            if not chunk:
                if config["protocol"] == "openai":
                    if pending.startswith(b"data:"):
                        sse_seen = True
                        sse_data.append(pending[5:].lstrip(b" "))
                    if sse_data:
                        completed = parse_payload(b"\n".join(sse_data))
                    elif not sse_seen and all_body.strip():
                        completed = parse_payload(bytes(all_body), nonstream=True)
                elif pending.strip():
                    completed = parse_payload(pending)
                if not completed:
                    raise ProbeError("stream_ended_without_completion")
                break
            byte_count += len(chunk)
            batch += 1
            emit("body_read", bytes_received=byte_count, batch=batch)
            all_body.extend(chunk)
            pending += chunk
            while b"\n" in pending and not completed:
                line, pending = pending.split(b"\n", 1)
                line = line.rstrip(b"\r")
                if first_line:
                    line = line.removeprefix(b"\xef\xbb\xbf")
                    first_line = False
                if config["protocol"] == "ollama":
                    if line.strip():
                        completed = parse_payload(line)
                elif line.startswith(b"data:"):
                    sse_seen = True
                    value = line[5:]
                    sse_data.append(value[1:] if value.startswith(b" ") else value)
                elif not line and sse_data:
                    completed = parse_payload(b"\n".join(sse_data))
                    sse_data.clear()
        emit("result", outcome="completed", format=format_used, bytes_received=byte_count)
    except ProbeError as exc:
        emit("result", outcome="error", error_code=str(exc), bytes_received=byte_count, format=format_used)
    except ssl.SSLCertVerificationError:
        emit("result", outcome="error", error_code="tls_certificate_verification_failed", bytes_received=byte_count)
    except ssl.SSLError:
        emit("result", outcome="error", error_code="tls_error", bytes_received=byte_count)
    except (TimeoutError, socket.timeout):
        emit("result", outcome="error", error_code="time_limit", bytes_received=byte_count)
    except (OSError, http.client.HTTPException, ValueError, UnicodeError):
        # Exception strings and error bodies can contain credentials echoed by a
        # server. Report a category only; never serialize request headers.
        emit("result", outcome="error", error_code="network_or_http_protocol_error", bytes_received=byte_count)
    finally:
        if connection is not None:
            connection.close()
        pipe.close()


def configuration(args, parser) -> tuple[dict, dict]:
    if not 1 <= args.timeout_seconds <= 300:
        parser.error("--timeout-seconds must be between 1 and 300")
    if not 1024 <= args.max_bytes <= 1_048_576:
        parser.error("--max-bytes must be between 1024 and 1048576")
    if not args.model.strip() or len(args.model) > 512:
        parser.error("--model must be a nonempty model identifier of at most 512 characters")
    raw_url = args.base_url
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in raw_url):
        parser.error("--base-url must not contain whitespace or control characters")
    try:
        url = urlsplit(raw_url)
        port = url.port
    except ValueError:
        parser.error("--base-url is not a valid HTTP(S) URL")
    if url.scheme not in {"http", "https"} or not url.hostname:
        parser.error("--base-url must be an absolute http:// or https:// URL")
    if url.username is not None or url.password is not None or "@" in url.netloc:
        parser.error("URL credentials are forbidden; use --api-key-env instead")
    if "?" in raw_url or "#" in raw_url:
        parser.error("URL query strings and fragments are forbidden")
    try:
        url.path.encode("ascii")
    except UnicodeError:
        parser.error("Percent-encode non-ASCII characters in the URL path")
    key = None
    if args.api_key_env:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", args.api_key_env):
            parser.error("--api-key-env must name an environment variable, not contain the key")
        key = os.environ.get(args.api_key_env)
        if not key:
            parser.error("The API key environment variable is unset or empty")
        if len(key) > 8192 or any(ord(char) < 33 or ord(char) > 126 for char in key):
            parser.error("The API key must contain only printable ASCII characters without spaces")
    suffix = "/chat/completions" if args.protocol == "openai" else "/api/chat"
    config = {"protocol": args.protocol, "model": args.model, "scheme": url.scheme,
              "host": url.hostname, "port": port, "path": url.path.rstrip("/") + suffix,
              "api_key": key, "timeout_seconds": args.timeout_seconds, "max_bytes": args.max_bytes}
    # Paths may themselves contain tokens. Retain the origin and known route only.
    metadata = {"protocol": args.protocol, "model": args.model,
                "endpoint": f"{url.scheme}://{url.netloc}/<base-path-redacted>{suffix}",
                "authentication": "bearer_from_environment" if key else "none",
                "timeout_seconds": args.timeout_seconds, "max_response_bytes": args.max_bytes,
                "max_output_tokens_requested": MAX_TOKENS, "prompt": PROMPT}
    return config, metadata


def run_probe(config: dict) -> tuple[dict, list[dict], int]:
    ctx = mp.get_context("spawn")
    reader, writer = ctx.Pipe(duplex=False)
    process = ctx.Process(target=probe_worker, args=(writer, config), daemon=True)
    stats = {"first_body_ms": None, "first_reasoning_content_ms": None,
             "first_answer_content_ms": None, "last_answer_content_ms": None,
             "answer_fragments": 0, "answer_characters": 0, "reasoning_characters": 0,
             "answer_read_batches": 0, "body_read_batches": 0, "bytes_received": 0}
    logs = []
    answer_batches = set()
    terminal = None
    started = time.monotonic()
    try:
        process.start()
        writer.close()
        while terminal is None:
            remaining = config["timeout_seconds"] - (time.monotonic() - started)
            if remaining <= 0:
                terminal = {"outcome": "error", "error_code": "time_limit"}
                break
            if not reader.poll(min(0.2, remaining)):
                if not process.is_alive():
                    terminal = {"outcome": "error", "error_code": "worker_ended_without_result"}
                continue
            try:
                event = reader.recv()
            except EOFError:
                terminal = {"outcome": "error", "error_code": "worker_ended_without_result"}
                break
            kind, timestamp = event["event"], event["elapsed_ms"]
            if kind != "body_read" and len(logs) < LOG_EVENTS:
                logs.append(event)
            if kind == "headers":
                stats.update(http_status=event["status"], content_type=event["content_type"], headers_ms=timestamp)
            elif kind == "body_read":
                if stats["first_body_ms"] is None:
                    stats["first_body_ms"] = timestamp
                    if len(logs) < LOG_EVENTS:
                        logs.append({**event, "event": "first_body"})
                stats.update(bytes_received=event["bytes_received"], body_read_batches=event["batch"])
            elif kind == "content":
                stats["reasoning_characters"] += event["reasoning_characters"]
                if event["reasoning_characters"] and stats["first_reasoning_content_ms"] is None:
                    stats["first_reasoning_content_ms"] = timestamp
                if event["answer_characters"]:
                    if stats["first_answer_content_ms"] is None:
                        stats["first_answer_content_ms"] = timestamp
                    stats["last_answer_content_ms"] = timestamp
                    stats["answer_fragments"] += 1
                    stats["answer_characters"] += event["answer_characters"]
                    answer_batches.add(event["batch"])
            elif kind == "result":
                terminal = event
    except KeyboardInterrupt:
        terminal = {"outcome": "error", "error_code": "interrupted"}
    except (OSError, RuntimeError):
        terminal = {"outcome": "error", "error_code": "worker_start_failed"}
    finally:
        if process.pid is not None:
            if process.is_alive():
                process.terminate()
            process.join(timeout=0.5)
            if process.is_alive():
                process.kill()
                process.join(timeout=0.5)
        reader.close()
        writer.close()
    stats["wall_duration_ms"] = round((time.monotonic() - started) * 1000, 3)
    stats["answer_read_batches"] = len(answer_batches)
    first, last = stats["first_answer_content_ms"], stats["last_answer_content_ms"]
    span = round(last - first, 3) if first is not None and last is not None else 0.0
    stats["answer_arrival_span_ms"] = span
    stats["incremental_observed"] = (stats["answer_fragments"] >= 2 and len(answer_batches) >= 2
                                     and span >= ARRIVAL_SEPARATION_MS)
    stats["incremental_observation_min_span_ms"] = ARRIVAL_SEPARATION_MS
    stats["completed"] = terminal.get("outcome") == "completed"
    stats["stream_format"] = terminal.get("format")
    code = terminal.get("error_code")
    if code:
        status = code
        exit_code = 130 if code == "interrupted" else (5 if code.endswith("_limit") else 4)
        if code == "worker_start_failed":
            exit_code = 2
    elif not stats["answer_characters"]:
        status, exit_code = "completed_without_answer_content", 4
    elif stats["incremental_observed"] and stats["stream_format"] != "single_json_response":
        status, exit_code = "incremental_answer_observed", 0
    else:
        status, exit_code = "answer_completed_incremental_delivery_not_demonstrated", 3
    stats.update(status=status, exit_code=exit_code)
    return stats, logs, exit_code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--protocol", required=True, choices=("openai", "ollama"))
    parser.add_argument("--base-url", required=True, help="OpenAI API base including /v1, or Ollama root; never include credentials/query strings")
    parser.add_argument("--model", required=True, help="Exact existing model identifier; no discovery or model download is performed")
    parser.add_argument("--api-key-env", help="Name of an existing environment variable containing a bearer API key")
    parser.add_argument("--output-dir", default="/var/lib/voice-preflight/reports")
    parser.add_argument("--timeout-seconds", type=float, default=60.0, help="Whole-probe wall deadline, 1–300 seconds (default: 60)")
    parser.add_argument("--max-bytes", type=int, default=262144, help="Maximum received response-body bytes, 1024–1048576")
    args = parser.parse_args()
    config, metadata = configuration(args, parser)
    os.umask(0o077)
    created = dt.datetime.now(dt.timezone.utc)
    directory = Path(args.output_dir) / ("llm-probe-" + created.strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:6])
    try:
        directory.mkdir(parents=True, mode=0o700)
    except OSError:
        print("Cannot create the report directory; choose a writable --output-dir.", file=sys.stderr)
        return 2
    stats, events, exit_code = run_probe(config)
    notes = [
        "Timings are milliseconds from the worker's HTTP request start, except wall_duration_ms, which includes worker startup and cleanup.",
        "First body bytes may be a role, reasoning, or empty event; they are not first answer content. Empty and whitespace-only content fragments are ignored.",
        "Incremental observation requires at least two answer fragments in distinct body reads spanning at least 10 ms. A fast or short answer may be inconclusive.",
        "Read batches are application observations, not packet timestamps or proof of when the model generated tokens.",
        "Reasoning is recognized only in OpenAI reasoning_content/reasoning or Ollama message.thinking fields. Hidden reasoning or reasoning embedded in content is not identified.",
        "This single request does not establish warm/cold behavior, browser audio, end-of-speech latency, TTS speed, or sustained conversation performance.",
        "No response text, reasoning text, raw headers, error bodies, or API key is stored. The URL base path is redacted.",
    ]
    report = {"schema_version": VERSION, "created_utc": created.isoformat(), "request": metadata,
              "measurements": stats, "notes": notes, "logged_event_count": len(events)}
    summary = ["Local LLM streaming preflight", f"Status: {stats['status']}", f"Exit code: {exit_code}",
               f"Endpoint: {metadata['endpoint']}", f"Protocol: {args.protocol}",
               "Model: " + json.dumps(args.model), "", "Measurements (milliseconds unless stated otherwise):"]
    summary.extend(f"  {key}: {value}" for key, value in stats.items())
    summary.extend(["", *notes])
    try:
        (directory / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        (directory / "report.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
        (directory / "events.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
    except OSError:
        print("Could not finish writing the report files.", file=sys.stderr)
        return 2
    print(f"Status: {stats['status']} (exit {exit_code})")
    print(f"First answer content: {stats['first_answer_content_ms']} ms; answer span: {stats['answer_arrival_span_ms']} ms")
    print(f"Reports: {directory}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
