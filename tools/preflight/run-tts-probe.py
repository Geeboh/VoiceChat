#!/usr/bin/env python3
"""Bounded PCM benchmark for a resident local qwentts server.

Uses standard-library HTTP and saves lossless FLAC through ffmpeg by default.
Optional Opus is lossy; explicit WAV output uses Python's wave module.

First PCM measures receipt of the first nonempty HTTP audio body read. It is
not browser playback latency, acoustic onset, STT latency, or LLM latency.
"""
from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import wave
from datetime import datetime, timezone
from pathlib import Path

SAMPLE_RATE = 24000
CHANNELS = 1
SAMPLE_WIDTH = 2
BYTES_PER_SECOND = SAMPLE_RATE * CHANNELS * SAMPLE_WIDTH
SHORT_TEXT = "I wasn't expecting that. Come in, take a seat, and tell me what happened."
LONG_TEXT = (
    "Let's work through this at a comfortable pace. First, choose one small thing you want to finish. "
    "Put everything else to one side for the moment. You do not need to solve the entire problem in one go. "
    "Read the next step, give it your attention, and notice what changes when you try it. "
    "If something is unclear, we can pause and look at it together. When you are ready, tell me what you found, "
    "and we will decide where to go next."
)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path: Path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def audio_encoder_info(audio_format: str):
    if audio_format == "wav":
        return {"format": "wav", "codec": "pcm_s16le", "lossless": True, "encoder": "Python wave module"}
    binary = shutil.which("ffmpeg")
    if binary is None:
        raise RuntimeError("ffmpeg is required for FLAC/Opus output; run the preparation helper or select --audio-format wav")
    encoder = "flac" if audio_format == "flac" else "libopus"
    available = subprocess.run([binary, "-hide_banner", "-encoders"], capture_output=True,
                               text=True, timeout=10, check=False)
    names = {parts[1] for line in available.stdout.splitlines() if len(parts := line.split()) >= 2}
    if available.returncode != 0 or encoder not in names:
        raise RuntimeError(f"Installed ffmpeg does not advertise the required {encoder} encoder")
    version = subprocess.run([binary, "-hide_banner", "-version"], capture_output=True,
                             text=True, timeout=10, check=False)
    if version.returncode != 0:
        raise RuntimeError("Unable to read the ffmpeg version")
    info = {"format": audio_format, "codec": encoder, "lossless": audio_format == "flac",
            "encoder": binary, "encoder_version": version.stdout.splitlines()[0] if version.stdout else "unknown"}
    if audio_format == "flac":
        info.update({"compression_level": 8, "stored_sample_rate": SAMPLE_RATE,
                     "stored_channels": CHANNELS, "stored_bits_per_sample": SAMPLE_WIDTH * 8})
    else:
        info.update({"target_bitrate_bps": 48000, "vbr": True, "application": "audio",
                     "stored_channels": CHANNELS, "decoded_sample_rate": 48000,
                     "note": "Opus is lossy; FLAC is the default for fidelity comparisons. Timing still uses the original 24 kHz PCM."})
    return info


def encode_audio(pcm: bytes, path: Path, audio_format: str, timeout: float, encoder):
    """Export after measurement; never include compression in synthesis timing."""
    temporary = path.with_suffix(path.suffix + ".encoding")
    try:
        if audio_format == "wav":
            with wave.open(str(temporary), "wb") as wav:
                wav.setnchannels(CHANNELS)
                wav.setsampwidth(SAMPLE_WIDTH)
                wav.setframerate(SAMPLE_RATE)
                wav.writeframes(pcm)
        else:
            command = [encoder["encoder"], "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                       "-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS), "-i", "pipe:0",
                       "-map_metadata", "-1"]
            if audio_format == "flac":
                command += ["-c:a", "flac", "-compression_level", "8", "-sample_fmt", "s16",
                            "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS), "-f", "flac"]
            else:
                command += ["-c:a", "libopus", "-b:a", "48k", "-vbr", "on", "-application", "audio", "-f", "opus"]
            command.append(str(temporary))
            process = subprocess.run(command, input=pcm, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, timeout=timeout, check=False)
            if process.returncode != 0:
                message = process.stderr.decode("utf-8", errors="replace")[-2000:]
                raise RuntimeError(f"ffmpeg export failed (exit {process.returncode}): {message}")
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError("Audio export did not produce a nonempty file")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def gpu_sysfs_path(override: Path | None, host_manifest: Path):
    if override is not None:
        return override, "explicit --gpu-sysfs"
    pci, source = "0000:83:00.0", "fallback PCI address from supplied hardware information"
    try:
        document = json.loads(host_manifest.read_text(encoding="utf-8"))
        candidate = document.get("gpu", {}).get("pci_address", "")
        if isinstance(candidate, str) and re.fullmatch(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]", candidate):
            pci, source = candidate.lower(), str(host_manifest)
    except (OSError, ValueError, AttributeError):
        pass
    return Path("/sys/bus/pci/devices") / pci, source


def resolve_voice(metadata, requested: str):
    """Use the server's advertised identifier, after case-insensitive matching."""
    records = metadata.get("voices", []) if isinstance(metadata, dict) else []
    if not isinstance(records, list):
        raise ValueError("Voice metadata did not contain the expected voices list")
    names = sorted({item["name"] for item in records if isinstance(item, dict) and
                    isinstance(item.get("name"), str) and item["name"]})
    matches = [name for name in names if name.casefold() == requested.casefold()]
    if len(matches) != 1:
        available = ", ".join(names) or "none"
        raise ValueError(f"Voice {requested!r} was not uniquely advertised by this server. Available voices: {available}")
    return matches[0]


def parse_origin(value: str, allow_remote: bool):
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Base URL must be an http:// or https:// origin.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise ValueError("Use an origin only, without credentials, query, fragment, or path.")
    try:
        loopback = ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        loopback = parsed.hostname.lower() == "localhost"
    if not loopback and not allow_remote:
        raise ValueError("Remote hosts require --allow-remote; the default probe uses loopback only.")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return parsed.scheme, parsed.hostname, port


def connection(origin, timeout):
    scheme, host, port = origin
    cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    return cls(host, port, timeout=timeout)


def get_json(origin, path: str, timeout=10.0):
    conn = connection(origin, timeout)
    deadline = time.monotonic() + timeout
    response = None
    try:
        conn.request("GET", path, headers={"Connection": "close"})
        response_socket = conn.sock
        if response_socket:
            response_socket.settimeout(max(0.001, deadline - time.monotonic()))
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Metadata HTTP {response.status}")
        payload = bytearray()
        while True:
            if response.isclosed():
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Metadata request deadline reached")
            if response_socket:
                response_socket.settimeout(remaining)
            block = response.read1(4096)
            if not block:
                break
            payload.extend(block)
            if len(payload) > 65536:
                raise RuntimeError("Metadata response exceeded 64 KiB")
        return json.loads(payload)
    finally:
        if response is not None:
            response.close()
        conn.close()


class MemorySampler:
    """Read optional GPU-wide sysfs counters, never write GPU settings."""
    def __init__(self, directory: Path):
        self.directory = directory
        self.samples = []
        self.stop_event = threading.Event()
        self.thread = None

    def sample(self):
        item = {"monotonic": time.monotonic()}
        for name in ("mem_info_vram_total", "mem_info_vram_used", "mem_info_gtt_used"):
            try:
                item[name] = int((self.directory / name).read_text().strip())
            except (OSError, ValueError):
                pass
        if len(item) > 1:
            self.samples.append(item)

    def start(self):
        self.sample()
        if not self.samples:
            return
        def poll():
            while not self.stop_event.wait(0.2):
                self.sample()
        self.thread = threading.Thread(target=poll, daemon=True)
        self.thread.start()

    def finish(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=1)
        self.sample()
        result = {"scope": "whole GPU, including other processes", "poll_interval_ms": 200,
                  "available": bool(self.samples), "sysfs_path": str(self.directory)}
        if self.samples:
            result["samples"] = len(self.samples)
            for key in ("mem_info_vram_total", "mem_info_vram_used", "mem_info_gtt_used"):
                values = [s[key] for s in self.samples if key in s]
                if values:
                    result[key] = {"first_bytes": values[0], "last_bytes": values[-1], "peak_observed_bytes": max(values)}
        return result


def request_pcm(origin, payload, args, output_dir: Path, label: str, cancel_after=None):
    conn = connection(origin, min(15.0, args.request_timeout))
    sampler = MemorySampler(args.gpu_sysfs)
    audio_format = getattr(args, "audio_format", "flac")
    result = {"label": label, "started_utc": utc_now(), "request": payload,
              "status": "failed", "complete": False, "read_size_bytes": args.read_size,
              "audio_format": {"scope": "HTTP transport", "encoding": "pcm_s16le", "sample_rate": SAMPLE_RATE,
                               "channels": CHANNELS, "sample_width_bytes": SAMPLE_WIDTH},
              "audio_encoding": {"format": audio_format, "status": "not_attempted"},
              "human_ratings": {"naturalness_1_to_5": None, "direction_following_1_to_5": None,
                                "voice_consistency_1_to_5": None, "notes": None}}
    pcm = bytearray()
    first_pcm = None
    events = []
    sampler.start()
    started = time.monotonic()
    deadline = started + args.request_timeout
    response = None
    try:
        body = json.dumps(payload).encode("utf-8")
        conn.request("POST", "/v1/audio/speech", body=body,
                     headers={"Content-Type": "application/json", "Accept": "audio/pcm", "Connection": "close"})
        # HTTPConnection may detach its socket for a Connection: close reply.
        # Keep the reference while HTTPResponse owns the socket's file object
        # so every blocking read receives the remaining absolute deadline.
        response_socket = conn.sock
        if response_socket:
            response_socket.settimeout(max(0.001, min(args.read_timeout, deadline - time.monotonic())))
        response = conn.getresponse()
        result["headers_received_ms"] = round((time.monotonic() - started) * 1000, 3)
        result["http_status"] = response.status
        result["content_type"] = response.getheader("Content-Type", "")
        content_length = response.getheader("Content-Length")
        expected_bytes = int(content_length) if content_length is not None else None
        if expected_bytes is not None and not 0 <= expected_bytes <= args.max_audio_seconds * BYTES_PER_SECOND:
            raise RuntimeError("Advertised audio size exceeds the configured byte limit")
        if response.status != 200:
            if response_socket:
                response_socket.settimeout(max(0.001, min(args.read_timeout, deadline - time.monotonic())))
            error_body = response.read1(2048).decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {response.status}: {error_body[:1000]}")
        if result["content_type"].split(";", 1)[0].strip().lower() not in ("audio/pcm", "application/octet-stream"):
            raise RuntimeError("Server did not return raw PCM; refusing to measure another format as PCM")
        while True:
            if response.isclosed():
                result["status"] = "completed"
                result["complete"] = True
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Total request deadline reached")
            if response_socket:
                response_socket.settimeout(min(args.read_timeout, remaining))
            chunk = response.read1(args.read_size)
            received = time.monotonic()
            if received > deadline:
                raise TimeoutError("Total request deadline reached")
            if not chunk:
                result["status"] = "completed"
                result["complete"] = True
                break
            if first_pcm is None:
                first_pcm = received
            if len(pcm) + len(chunk) > args.max_audio_seconds * BYTES_PER_SECOND:
                raise RuntimeError("Audio byte limit reached")
            pcm.extend(chunk)
            events.append({"elapsed_ms": round((received - started) * 1000, 3), "bytes": len(chunk)})
            if cancel_after is not None and received - first_pcm >= cancel_after:
                result["status"] = "client_disconnected"
                result["disconnect_after_first_pcm_ms"] = round((received - first_pcm) * 1000, 3)
                result["cancellation_interpretation"] = "Client closed its HTTP response/socket; server-side compute cancellation is not proven by this event."
                break
        if not pcm:
            raise RuntimeError("Empty PCM response")
        if result["complete"] and expected_bytes is not None and len(pcm) != expected_bytes:
            raise RuntimeError("Response ended before its advertised Content-Length")
        if result["complete"] and len(pcm) % SAMPLE_WIDTH:
            raise RuntimeError("Completed response contains an incomplete PCM sample")
        if cancel_after is not None and result["complete"]:
            result["status"] = "completed_before_disconnect"
            result["cancellation_interpretation"] = "Inconclusive: the response ended before the requested disconnect time."
    except (OSError, ValueError, RuntimeError, http.client.HTTPException) as exc:
        result["status"] = "failed"
        result["complete"] = False
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if response is not None:
            response.close()
        conn.close()
        completed = time.monotonic()
        result["gpu_memory"] = sampler.finish()
    elapsed = completed - started
    duration = len(pcm) / BYTES_PER_SECOND
    result.update({"time_to_first_pcm_ms": round((first_pcm - started) * 1000, 3) if first_pcm is not None else None,
                   "total_request_seconds": round(elapsed, 6), "audio_bytes": len(pcm),
                   "audio_seconds": round(duration, 6),
                   "rtf": round(elapsed / duration, 6) if duration and result["complete"] else None,
                   "chunks_received": len(events), "chunk_events": events,
                   "largest_inter_chunk_gap_ms": round(max((b["elapsed_ms"] - a["elapsed_ms"] for a, b in zip(events, events[1:])), default=0), 3)})
    result["synthesis_status"] = result["status"]
    if pcm:
        suffix = ("." if result["complete"] else ".partial.") + audio_format
        audio_path = output_dir / (label + suffix)
        encoding_started = time.monotonic()
        try:
            encoder = getattr(args, "audio_encoder", None) or audio_encoder_info(audio_format)
            encoded_pcm = bytes(pcm[:len(pcm) - len(pcm) % SAMPLE_WIDTH])
            encode_audio(encoded_pcm, audio_path, audio_format, getattr(args, "encode_timeout", 120.0), encoder)
            result["audio_file"] = str(audio_path)
            result["audio_encoding"] = {**encoder, "status": "completed", "file_bytes": audio_path.stat().st_size,
                                        "encoded_pcm_bytes": len(encoded_pcm), "excluded_from_synthesis_timing": True,
                                        "elapsed_seconds": round(time.monotonic() - encoding_started, 6)}
            if audio_format == "wav":
                result["wav_file"] = str(audio_path)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            result["status"] = "failed"
            result["audio_encoding"] = {"format": audio_format, "status": "failed",
                                        "error": f"{type(exc).__name__}: {exc}", "excluded_from_synthesis_timing": True,
                                        "elapsed_seconds": round(time.monotonic() - encoding_started, 6)}
            result["error"] = f"Audio export failed: {type(exc).__name__}: {exc}"
    atomic_json(output_dir / (label + ".json"), result)
    return result


def cases(args):
    baseline = "Speak naturally in a relaxed conversational tone."
    planned = [("first_request", SHORT_TEXT, baseline)]
    planned += [(f"warm_{index + 1:02d}", SHORT_TEXT, baseline) for index in range(args.warm_runs)]
    if args.suite == "standard":
        planned += [
            ("style_amused", SHORT_TEXT, "Warm and quietly amused, with gentle playfulness and a natural conversational pace."),
            ("style_firm", SHORT_TEXT, "Serious and decisive. Use firm sentence endings, clear articulation, and deliberate emphasis without shouting."),
            ("style_subdued", SHORT_TEXT, "Sad but restrained, with subdued energy, soft volume, and an unhurried pace."),
            ("long_reply", LONG_TEXT, "Calm and reassuring, with even pacing, clear words, and natural pauses between thoughts."),
        ]
    return planned


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Exit codes: 0 success; 1 request failure; 2 invocation/preflight failure; 3 cancellation test inconclusive; 130 interrupted.\nThe first request is only truly cold after a fresh server start; this probe never restarts the server.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--allow-remote", action="store_true", help="Allow a non-loopback origin; credentials in URLs remain forbidden")
    parser.add_argument("--voice", default="ryan")
    parser.add_argument("--suite", choices=("smoke", "standard"), default="standard")
    parser.add_argument("--warm-runs", type=int, default=2)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--temperature", type=float, default=0.8)
    parser.add_argument("--max-new-tokens", type=int, default=750)
    parser.add_argument("--request-timeout", type=float, default=120.0)
    parser.add_argument("--read-timeout", type=float, default=30.0)
    parser.add_argument("--max-audio-seconds", type=float, default=90.0)
    parser.add_argument("--read-size", type=int, default=3840, help="Maximum bytes in each read1 call; default is 80 ms of PCM")
    parser.add_argument("--audio-format", choices=("flac", "opus", "wav"), default="flac",
                        help="Saved audio format: lossless FLAC (default), lossy 48 kbps Opus, or uncompressed WAV")
    parser.add_argument("--encode-timeout", type=float, default=120.0, help="Audio export deadline, excluded from synthesis timing")
    parser.add_argument("--test-cancel", action="store_true")
    parser.add_argument("--cancel-after-seconds", type=float, default=1.0)
    parser.add_argument("--output-dir", type=Path, default=Path("/var/lib/voice-preflight/results"))
    parser.add_argument("--gpu-sysfs", type=Path, help="Override GPU sysfs directory; otherwise use the host manifest's PCI address")
    parser.add_argument("--host-manifest", type=Path, default=Path("/etc/voice-preflight/host-provenance.json"))
    parser.add_argument("--runtime-manifest", type=Path, default=Path("/var/lib/voice-preflight/runtime-manifest.json"))
    args = parser.parse_args(argv)
    if not 0 <= args.warm_runs <= 20:
        parser.error("--warm-runs must be 0 to 20")
    for name in ("request_timeout", "read_timeout", "max_audio_seconds", "cancel_after_seconds", "encode_timeout"):
        if not 0 < getattr(args, name) <= 600:
            parser.error(f"--{name.replace('_', '-')} must be greater than 0 and at most 600")
    if not 1 <= args.read_size <= 65536 or not 1 <= args.max_new_tokens <= 4096:
        parser.error("--read-size must be 1..65536 and --max-new-tokens must be 1..4096")
    if not 0 <= args.temperature <= 2 or not 0 <= args.seed < 2**63:
        parser.error("Use temperature 0..2 and a nonnegative 64-bit seed")
    output = None
    stage = "validate-origin"
    requested_voice = args.voice
    args.gpu_sysfs, gpu_source = gpu_sysfs_path(args.gpu_sysfs, args.host_manifest)
    health = None
    voices = None
    try:
        origin = parse_origin(args.base_url, args.allow_remote)
        stage = "create-output-directory"
        args.output_dir.mkdir(parents=True, exist_ok=True)
        output = args.output_dir / datetime.now(timezone.utc).strftime("tts-%Y%m%dT%H%M%S-%fZ")
        output.mkdir()
        stage = "audio-encoder-check"
        args.audio_encoder = audio_encoder_info(args.audio_format)
        stage = "server-health"
        health = get_json(origin, "/health")
        stage = "voice-discovery"
        voices = get_json(origin, "/v1/audio/voices")
        args.voice = resolve_voice(voices, requested_voice)
    except (OSError, ValueError, RuntimeError, http.client.HTTPException, subprocess.SubprocessError) as exc:
        print(f"Preflight failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        if output is not None and output.is_dir():
            failure = {"probe_version": "0.2.0", "recorded_utc": utc_now(), "stage": stage, "exit_code": 2,
                       "origin": args.base_url.rstrip("/"), "requested_voice": requested_voice,
                       "requested_audio_format": args.audio_format,
                       "error_type": type(exc).__name__, "error": str(exc),
                       "health_at_start": health, "server_voices": voices,
                       "gpu_sysfs_path": str(args.gpu_sysfs), "gpu_sysfs_source": gpu_source}
            try:
                atomic_json(output / "preflight-error.json", failure)
                print(f"Failure report: {output / 'preflight-error.json'}", file=sys.stderr)
            except OSError as write_error:
                print(f"Could not save the failure report: {write_error}", file=sys.stderr)
        return 2
    manifest = {"probe_version": "0.2.0", "started_utc": utc_now(), "origin": args.base_url.rstrip("/"), "voice": args.voice,
                "requested_voice": requested_voice, "server_voices": voices,
                "audio_export": args.audio_encoder,
                "gpu_sysfs_path": str(args.gpu_sysfs), "gpu_sysfs_source": gpu_source,
                "suite": args.suite, "python": platform.python_version(), "health_at_start": health,
                "notes": [
                    "First PCM is the first nonempty body read, including client/network read granularity; it excludes playback and does not detect initial silence.",
                    "RTF is full request wall time divided by returned audio duration. Lower than 1 means this completed request generated faster than playback on average.",
                    "A low average RTF does not guarantee no streaming gaps; inspect chunk timings and listen.",
                    "first_request is only cold after a fresh server start; model loading time is excluded because the server is resident.",
                    "Identical short text, voice, seed, and temperature isolate delivery changes for listening, but do not prove perceptual quality.",
                    "GPU memory counters are optional, GPU-wide observations; 200 ms polling may miss brief peaks.",
                    "These tests supply complete text per request. They do not measure streamed LLM text input or end-to-end voice chat.",
                    "Audio encoding runs only after request timing and GPU sampling stop; audio_bytes and audio_seconds describe raw received PCM, not compressed files.",
                ], "listen_for": ["Exact words, without omitted or added speech", "Instructions are performed rather than spoken",
                                     "Same recognizable speaker across styles", "Audible difference in requested delivery",
                                     "Natural transitions, no clicks, unexplained silence, or drift"],
                "results": []}
    try:
        manifest["runtime_provenance"] = json.loads(args.runtime_manifest.read_text())
    except (OSError, ValueError):
        manifest["runtime_provenance"] = None
    for path, key in (("/v1/models", "server_models"),):
        try:
            manifest[key] = get_json(origin, path)
        except (OSError, ValueError, RuntimeError, http.client.HTTPException) as exc:
            manifest[key] = {"unavailable": type(exc).__name__}
    summary = output / "summary.json"
    atomic_json(summary, manifest)

    def perform(label, text, direction, cancel_after=None):
        payload = {"input": text, "voice": args.voice, "language": "English",
                   "instructions": direction, "response_format": "pcm", "seed": args.seed,
                   "temperature": args.temperature, "max_new_tokens": args.max_new_tokens}
        result = request_pcm(origin, payload, args, output, label, cancel_after)
        manifest["results"].append(result)
        atomic_json(summary, manifest)
        print(f"{label}: {result['status']}; first PCM={result['time_to_first_pcm_ms']} ms; "
              f"audio={result['audio_seconds']:.2f} s; RTF={result['rtf']}", flush=True)
        return result

    exit_code = 0
    try:
        for label, text, direction in cases(args):
            result = perform(label, text, direction)
            if result["status"] == "failed":
                # Continuing with a stuck, invalid, or memory-starved backend
                # obscures the first failure; retain partial artifacts and stop.
                exit_code = 1
                break
        if args.test_cancel and exit_code == 0:
            cancelled = perform("cancel_request", LONG_TEXT + " " + LONG_TEXT,
                                "Speak slowly and clearly in a calm conversational voice.", args.cancel_after_seconds)
            try:
                manifest["health_after_disconnect"] = get_json(origin, "/health", timeout=5)
            except (OSError, ValueError, RuntimeError, http.client.HTTPException) as exc:
                manifest["health_after_disconnect"] = {"error": type(exc).__name__}
            recovery = perform("after_disconnect", "Thank you. I am ready for the next question.",
                               "Speak naturally in a relaxed conversational tone.")
            if cancelled["status"] == "failed" or recovery["status"] == "failed":
                exit_code = 1
            elif cancelled["status"] == "completed_before_disconnect":
                exit_code = 3
            manifest["cancellation_note"] = "Recovery timing is evidence about the next request. Client disconnect and a successful health check alone do not prove immediate backend cancellation."
    except KeyboardInterrupt:
        manifest["interrupted"] = True
        exit_code = 130
    finally:
        manifest["finished_utc"] = utc_now()
        manifest["exit_code"] = exit_code
        atomic_json(summary, manifest)
    print(f"Results: {output}")
    print(f"Listen to the {args.audio_format.upper()} files and record the human ratings in the per-case JSON; no automatic voice-quality score was inferred.")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
