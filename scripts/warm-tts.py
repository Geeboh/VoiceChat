#!/usr/bin/env python3
"""Bounded silent warm-up: discard PCM, retain HTTP first-byte measurements."""
import json
import os
from pathlib import Path
import tempfile
import time
import urllib.error
import urllib.request

TRIALS = [
    ("Hello. What would you like to talk about?", "A relaxed conversational greeting."),
    ("I understand. Take your time.", "Warm, quiet reassurance with an unhurried cadence."),
    ("That was unexpected. Tell me more.", "Curious and lightly amused, without exaggerated laughter."),
]


def wait_healthy(base, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(base + "/health", timeout=2) as response:
                if json.load(response).get("status") == "ok":
                    with urllib.request.urlopen(base + "/v1/models", timeout=2) as models:
                        ids = {entry.get("id") for entry in json.load(models).get("data", [])}
                    if "qwen3-tts-customvoice" not in ids:
                        raise RuntimeError("Port 8080 does not identify the expected Qwen server")
                    return
        except (OSError, ValueError, urllib.error.URLError):
            pass
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    raise RuntimeError("TTS never became healthy during warm-up")


def warm_trial(base, sentence, direction, *, timeout=120):
    payload = json.dumps({"input": sentence, "voice": "ryan", "language": "English",
                          "instructions": direction, "response_format": "pcm",
                          "max_new_tokens": 300, "seed": 42}).encode()
    request = urllib.request.Request(base + "/v1/audio/speech", data=payload,
                                     headers={"Content-Type": "application/json"})
    started = time.monotonic()
    deadline = started + timeout
    first = None
    size = 0
    with urllib.request.urlopen(request, timeout=min(timeout, 30)) as response:
        if response.headers.get_content_type() != "audio/pcm":
            raise RuntimeError("Warm-up returned a non-PCM response")
        # read1 gives available bytes; read(n) could wait to fill n and skew TTFA.
        while chunk := response.read1(3840):
            now = time.monotonic()
            if now > deadline:
                raise RuntimeError("Warm-up exceeded its wall-clock limit")
            if first is None:
                first = (now - started) * 1000
            size += len(chunk)
            if size > 24_000 * 2 * 120:
                raise RuntimeError("Warm-up exceeded its audio limit")
    if not size or size % 2:
        raise RuntimeError("Warm-up did not return complete PCM16 samples")
    return {"first_pcm_ms": round(first, 3), "seconds": round(time.monotonic() - started, 3),
            "audio_seconds": size / 48000}


def write_report(path, report):
    path = Path(path)
    if path.is_symlink():
        raise RuntimeError("Readiness report must not be a symlink")
    fd, staged = tempfile.mkstemp(prefix=".tts-ready-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(report, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, path)
    finally:
        Path(staged).unlink(missing_ok=True)


def main():
    base = "http://127.0.0.1:8080"
    wait_healthy(base)
    trials = [warm_trial(base, sentence, direction) for sentence, direction in TRIALS]
    config = json.loads(Path("/etc/voicechat/tts-runtime.json").read_text())
    report = {"status": "warmed", "epoch": time.time(),
              "measurement": "HTTP PCM bytes; not audible onset",
              "source_commit": config["source_commit"],
              "binary_sha256": config["binary_sha256"], "model_revision": config["model_revision"],
              "trials": trials}
    write_report("/var/lib/voicechat/tts-ready.json", report)
    print(json.dumps(report))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        raise SystemExit(f"TTS warm-up failed: {exc}")
