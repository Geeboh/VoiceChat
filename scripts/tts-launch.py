#!/usr/bin/env python3
"""Launch exactly the owned pinned TTS runtime, or perform its startup checks."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys

# Root-invoked help/preparation must not add bytecode to an immutable release.
sys.dont_write_bytecode = True

from runtime_prepare import (MODEL_FILES, MODEL_REV, SOURCE_REV, GGML_REV,
                             trusted_file, trusted_root_directory,
                             verify_model, verify_vulkan_summary)


def validate_runtime(cfg, *, verify_hashes=False,
                     runtime_root=Path("/opt/voicechat-runtimes/qwentts"),
                     model_root=Path("/opt/models/voice-chat/tts/qwen3-tts")):
    if cfg.get("managed_by") != "Geeboh/VoiceChat" or cfg.get("schema_version") != 1:
        raise ValueError("Unexpected runtime ownership or schema")
    if (cfg.get("source_commit") != SOURCE_REV or cfg.get("ggml_commit") != GGML_REV
            or cfg.get("model_revision") != MODEL_REV):
        raise ValueError("Runtime revisions differ from this launcher profile")
    binary = Path(cfg["binary"])
    expected_binary = runtime_root / SOURCE_REV / "tts-server"
    if binary != expected_binary or binary.resolve() != binary or not binary.is_file():
        raise ValueError("Unexpected runtime binary path")
    if hashlib.sha256(binary.read_bytes()).hexdigest() != cfg["binary_sha256"]:
        raise ValueError("Runtime binary checksum differs from prepared version")
    if cfg["host"] != "127.0.0.1" or cfg["port"] != 8080 or cfg["device"] != "Vulkan0":
        raise ValueError("This baseline service requires loopback:8080 and Vulkan0")
    if cfg["mesa_device_select"] != "1002:731f!":
        raise ValueError("This baseline service requires the Radeon 1002:731f selector")
    for key in ("memory_priority", "allow_graphics_queue"):
        if type(cfg.get(key, False)) is not bool:
            raise ValueError(f"{key} must be a boolean")
    entries = {entry["filename"]: entry for entry in cfg["model_files"]}
    if len(cfg["model_files"]) != 2 or len(entries) != 2 or set(entries) != set(MODEL_FILES):
        raise ValueError("Unexpected model manifest entries")
    filenames = {"model": "qwen-talker-1.7b-customvoice-Q8_0.gguf",
                 "codec": "qwen-tokenizer-12hz-Q8_0.gguf"}
    for key, filename in filenames.items():
        path = Path(cfg[key])
        if path != model_root / MODEL_REV / filename or path.resolve() != path:
            raise ValueError("Model path is outside the exact pinned shared cache")
        entry = entries[filename]
        size, sha = MODEL_FILES[filename]
        if (entry["bytes"], entry["sha256"]) != (size, sha):
            raise ValueError("Model manifest differs from the pinned profile")
        if (not path.is_file() or path.stat().st_size != size
                or not os.access(path, os.R_OK)):
            raise ValueError("Model size or permissions changed; rerun preparation")
        if verify_hashes:
            verify_model(path, size, sha)
    return binary


def environment(cfg):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GGML_VK_")}
    env["MESA_VK_DEVICE_SELECT"] = cfg["mesa_device_select"]
    env["XDG_RUNTIME_DIR"] = "/run/voicechat-tts"
    if cfg.get("memory_priority") is True:
        env["GGML_VK_ENABLE_MEMORY_PRIORITY"] = "1"
    if cfg.get("allow_graphics_queue") is True:
        env["GGML_VK_ALLOW_GRAPHICS_QUEUE"] = "1"
    return env


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error("Launch as voice through the systemd unit, never as root")
    if args.preflight:
        Path("/var/lib/voicechat/tts-ready.json").unlink(missing_ok=True)
    config_path = Path("/etc/voicechat/tts-runtime.json")
    trusted_root_directory(config_path.parent)
    trusted_file(config_path)
    cfg = json.loads(config_path.read_text())
    binary = validate_runtime(cfg, verify_hashes=args.preflight)
    trusted_root_directory(binary.parent)
    trusted_file(binary)
    env = environment(cfg)
    if args.preflight:
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", 8080))
        fd = os.open("/dev/dri/renderD128", os.O_RDWR | os.O_NOFOLLOW)
        try:
            if not stat.S_ISCHR(os.fstat(fd).st_mode):
                raise ValueError("The GPU render device is not a character device")
        finally:
            os.close(fd)
        result = subprocess.run(["vulkaninfo", "--summary"], env=env, check=True,
                                text=True, capture_output=True, timeout=30, cwd="/")
        verify_vulkan_summary(result.stdout)
        return
    os.chdir(binary.parent)
    os.execve(binary, [str(binary), "--model", cfg["model"], "--codec", cfg["codec"],
                      "--device", "Vulkan0", "--alias", "qwen3-tts-customvoice", "--lang", "English",
                      "--host", "127.0.0.1", "--port", "8080", "--max-batch", "1"], env)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, StopIteration, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"TTS startup refused: {exc}", file=sys.stderr)
        sys.exit(1)
