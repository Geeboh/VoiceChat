#!/usr/bin/env python3
"""Run the owned CPU recognizer and check readiness without exposing it to LAN."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sys

sys.dont_write_bytecode = True
import tempfile
import time
import urllib.error
import urllib.request
import wave

from runtime_prepare import hash_file, trusted_file, trusted_root_directory

SOURCE_REV = "45acbbae461c975622bdb6093176b6ddabd1b9ff"
MODEL_REV = "5359861c739e955e79d9a303bcbc70fb988958b1"
MODELS = {
    "base.en": ("ggml-base.en.bin", 147964211, "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002"),
    "small.en": ("ggml-small.en.bin", 487614201, "c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d"),
}


def validate_config(cfg, *, full_hash=False,
                    runtime_root=Path("/opt/voicechat-runtimes/whisper"),
                    model_root=Path("/opt/models/voice-chat/stt/whisper")):
    if cfg.get("managed_by") != "Geeboh/VoiceChat" or cfg.get("schema_version") != 1:
        raise ValueError("Unrecognized STT runtime manifest")
    if cfg.get("source_commit") != SOURCE_REV or cfg.get("model_revision") != MODEL_REV:
        raise ValueError("STT revision differs from pinned profile")
    binary = Path(cfg["binary"])
    if binary != runtime_root / SOURCE_REV / "whisper-server" or binary.resolve() != binary or not binary.is_file():
        raise ValueError("Unexpected STT executable path")
    if hash_file(binary) != cfg["binary_sha256"]:
        raise ValueError("STT executable checksum changed")
    if cfg.get("device") != "CPU" or cfg.get("host") != "127.0.0.1" or cfg.get("port") != 8081:
        raise ValueError("The STT baseline requires CPU on loopback port 8081")
    if type(cfg.get("threads")) is not int or not 1 <= cfg["threads"] <= 32:
        raise ValueError("Invalid STT thread count")
    filename, size, sha = MODELS[cfg["model_name"]]
    path = Path(cfg["model"])
    if path != model_root / MODEL_REV / filename or path.resolve() != path or not path.is_file():
        raise ValueError("STT model path differs from pinned cache")
    if (cfg["model_size"], cfg["model_sha256"]) != (size, sha) or path.stat().st_size != size:
        raise ValueError("STT model size or manifest changed")
    if full_hash and hash_file(path) != sha:
        raise ValueError("STT model checksum mismatch")
    return binary


def command(cfg):
    # The pinned source defaults no_context=true but does not parse the stale
    # README's --no-context flag. --convert deliberately stays disabled.
    return [cfg["binary"], "--model", cfg["model"], "--no-gpu", "--host", "127.0.0.1",
            "--port", "8081", "--threads", str(cfg["threads"]), "--language", "en"]


def silent_probe_request():
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x00\x00" * 17600)
    boundary = "VoiceChatSTTWarmup"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"silence.wav\"\r\n"
            "Content-Type: audio/wav\r\n\r\n").encode() + output.getvalue()
    body += (f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"response_format\"\r\n\r\njson\r\n"
             f"--{boundary}--\r\n").encode()
    return urllib.request.Request("http://127.0.0.1:8081/inference", data=body,
                                  headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})


def ready(cfg):
    deadline = time.monotonic() + 90
    while True:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8081/health", timeout=2) as response:
                if json.load(response).get("status") == "ok":
                    break
        except (OSError, ValueError, urllib.error.URLError):
            pass
        if time.monotonic() > deadline:
            raise RuntimeError("STT did not become healthy")
        time.sleep(1)
    started = time.monotonic()
    with urllib.request.urlopen(silent_probe_request(), timeout=120) as response:
        data = response.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise RuntimeError("STT readiness response is unexpectedly large")
        result = json.loads(data)
        if not isinstance(result, dict) or not isinstance(result.get("text"), str):
            raise RuntimeError("STT did not return its expected JSON text field")
    report = {"status": "protocol_ready", "epoch": time.time(), "model": cfg["model_name"],
              "source_commit": SOURCE_REV, "binary_sha256": cfg["binary_sha256"],
              "silent_probe_seconds": round(time.monotonic() - started, 3),
              "scope": "Silence exercises decode and HTTP schema; this is not a recognition accuracy benchmark."}
    path = Path("/var/lib/voicechat/stt-ready.json")
    if path.is_symlink():
        raise RuntimeError("STT readiness file must not be linked")
    fd, staged = tempfile.mkstemp(prefix=".stt-ready-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(report, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, path)
    finally:
        Path(staged).unlink(missing_ok=True)
    print(json.dumps(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--ready", action="store_true")
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error("Use the voice account through the systemd unit, not root")
    if args.preflight:
        Path("/var/lib/voicechat/stt-ready.json").unlink(missing_ok=True)
    path = Path("/etc/voicechat/stt-runtime.json")
    trusted_root_directory(path.parent)
    trusted_file(path)
    cfg = json.loads(path.read_text())
    binary = validate_config(cfg, full_hash=args.preflight)
    trusted_root_directory(binary.parent)
    trusted_file(binary)
    if args.preflight:
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", 8081))
        return
    if args.ready:
        ready(cfg)
        return
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GGML_", "WHISPER_ARG_"))}
    os.chdir("/var/lib/voicechat")
    os.execve(binary, command(cfg), env)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        raise SystemExit(f"STT startup refused: {exc}")
