#!/usr/bin/env python3
"""Prepare the pinned Qwen Base clone server without starting inference."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import urllib.request

sys.dont_write_bytecode = True

from lifecycle import install_lock
from runtime_prepare import (GGML_REV, MODEL_REV, SOURCE_REV, hash_file,
                             port_available, real_directory, run, trusted_file,
                             trusted_root_directory, verify_model, verify_vulkan_summary,
                             write_json_atomic)

REPO = Path(__file__).resolve().parents[1]
MODEL_FILES = {
    "qwen-talker-1.7b-base-Q8_0.gguf":
        (2079448256, "4b9a33a236908dd9435a42f7a396e38038329d053b704342a6413c08544c4fda"),
    "qwen-tokenizer-12hz-Q8_0.gguf":
        (291150624, "1883beeed99348fc35e23dd225e9082f93f6f8c109330a33d935baa8acdbfd94"),
}
MODEL_DIR = Path("/opt/models/voice-chat/tts/qwen3-tts") / MODEL_REV
RUNTIME_DIR = Path("/opt/voicechat-runtimes/qwentts") / SOURCE_REV
BINARY = RUNTIME_DIR / "tts-server"
SOURCE_CONFIG = Path("/etc/voicechat/tts-runtime.json")
CONFIG = Path("/etc/voicechat/tts-base-runtime.json")
RECEIPT = Path("/etc/voicechat/tts-base-runtime-receipt.json")
UNIT = Path("/etc/systemd/system/voicechat-tts-base.service")
PORT = 8082
MARKER = "# Managed by Geeboh/VoiceChat"


def verify_binary():
    trusted_root_directory(RUNTIME_DIR)
    trusted_file(BINARY)
    trusted_root_directory(SOURCE_CONFIG.parent)
    trusted_file(SOURCE_CONFIG)
    config = json.loads(SOURCE_CONFIG.read_text())
    if (config.get("managed_by") != "Geeboh/VoiceChat"
            or config.get("source_commit") != SOURCE_REV
            or config.get("ggml_commit") != GGML_REV
            or config.get("model_revision") != MODEL_REV
            or Path(config.get("binary", "")) != BINARY
            or config.get("cmake_options", []).count("-DGGML_VULKAN=ON") != 1):
        raise RuntimeError("No matching validated pinned Vulkan runtime is installed")
    info = BINARY.stat()
    digest = hash_file(BINARY)
    if info.st_size == 0 or info.st_size > 536870912 or digest != config.get("binary_sha256"):
        raise RuntimeError("Pinned runtime binary size or checksum differs from its validated config")
    return {"path": str(BINARY), "bytes": info.st_size, "sha256": digest}


def download_models():
    """Verify cached Base/codec files, downloading only missing artifacts."""
    if os.geteuid() == 0:
        raise RuntimeError("Model downloads must run as the unprivileged voice account")
    real_directory(MODEL_DIR)
    lock_fd = os.open(MODEL_DIR / ".voicechat-download.lock",
                      os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o660)
    with os.fdopen(lock_fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for name, (size, sha) in MODEL_FILES.items():
            dest = MODEL_DIR / name
            if dest.exists() or dest.is_symlink():
                verify_model(dest, size, sha)
                print(f"Verified cached model: {name}", flush=True)
                continue
            url = f"https://huggingface.co/Serveurperso/Qwen3-TTS-GGUF/resolve/{MODEL_REV}/{name}"
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(prefix=f".{name}.", dir=MODEL_DIR,
                                                 delete=False) as output:
                    temporary = Path(output.name)
                    request = urllib.request.Request(
                        url, headers={"User-Agent": "VoiceChat/bootstrap-0.1"})
                    count = 0
                    with urllib.request.urlopen(request, timeout=90) as response:
                        while block := response.read(min(4 * 1024 * 1024, size - count + 1)):
                            count += len(block)
                            if count > size:
                                raise RuntimeError("Download exceeds the pinned model size")
                            output.write(block)
                    output.flush()
                    os.fsync(output.fileno())
                verify_model(temporary, size, sha)
                os.chmod(temporary, 0o660)
                os.link(temporary, dest)
                print(f"Downloaded and verified: {name}", flush=True)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)


def artifact_receipts():
    artifacts = []
    for filename, (size, sha) in MODEL_FILES.items():
        path = MODEL_DIR / filename
        verify_model(path, size, sha)
        info = path.stat()
        if info.st_gid != 1000 or not info.st_mode & 0o040:
            raise RuntimeError(f"Model is not readable through the voice account's shared group: {path}")
        artifacts.append({"filename": filename, "path": str(path),
                          "bytes": size, "sha256": sha})
    return artifacts


def runtime_config(binary, artifacts):
    by_name = {entry["filename"]: entry["path"] for entry in artifacts}
    return {
        "schema_version": 1,
        "managed_by": "Geeboh/VoiceChat",
        "runtime": "qwentts.cpp-base-clone",
        "source_commit": SOURCE_REV,
        "ggml_commit": GGML_REV,
        "model_revision": MODEL_REV,
        "binary": binary["path"],
        "binary_bytes": binary["bytes"],
        "binary_sha256": binary["sha256"],
        "model": by_name["qwen-talker-1.7b-base-Q8_0.gguf"],
        "codec": by_name["qwen-tokenizer-12hz-Q8_0.gguf"],
        "model_files": artifacts,
        "host": "127.0.0.1",
        "port": PORT,
        "device": "Vulkan0",
        "mesa_device_select": "1002:731f!",
        "alias": "qwen3-tts-base",
    }


def validate_config(config):
    if (config.get("managed_by") != "Geeboh/VoiceChat"
            or config.get("schema_version") != 1
            or config.get("runtime") != "qwentts.cpp-base-clone"
            or config.get("source_commit") != SOURCE_REV
            or config.get("ggml_commit") != GGML_REV
            or config.get("model_revision") != MODEL_REV
            or config.get("host") != "127.0.0.1" or config.get("port") != PORT
            or config.get("device") != "Vulkan0"
            or config.get("mesa_device_select") != "1002:731f!"
            or config.get("alias") != "qwen3-tts-base"):
        raise ValueError("Unexpected Base runtime ownership, version, or loopback endpoint")
    binary = verify_binary()
    if (config.get("binary") != binary["path"]
            or config.get("binary_bytes") != binary["bytes"]
            or config.get("binary_sha256") != binary["sha256"]):
        raise ValueError("Base runtime binary receipt does not match the installed binary")
    records = config.get("model_files")
    if not isinstance(records, list) or len(records) != len(MODEL_FILES):
        raise ValueError("Unexpected Base model manifest")
    entries = {item.get("filename"): item for item in records if isinstance(item, dict)}
    if len(entries) != len(MODEL_FILES) or set(entries) != set(MODEL_FILES):
        raise ValueError("Unexpected Base model manifest entries")
    for filename, (size, sha) in MODEL_FILES.items():
        expected = MODEL_DIR / filename
        record = entries[filename]
        if (record.get("path") != str(expected) or record.get("bytes") != size
                or record.get("sha256") != sha or config.get(
                    "model" if filename.startswith("qwen-talker") else "codec") != str(expected)):
            raise ValueError("Base model receipt differs from the pinned artifact manifest")
        verify_model(expected, size, sha)
        info = expected.stat()
        if info.st_gid != 1000 or not info.st_mode & 0o040:
            raise ValueError(f"Model is not readable through the voice account's shared group: {expected}")
    return binary


def install_unit():
    trusted_root_directory(UNIT.parent)
    if UNIT.is_symlink() or (UNIT.exists() and MARKER not in UNIT.read_text()):
        raise RuntimeError("Existing Base TTS unit is not owned by this installer")
    if UNIT.exists():
        trusted_file(UNIT)
    text = (REPO / "deploy/systemd/voicechat-tts-base.service").read_text()
    fd, staged = tempfile.mkstemp(prefix=".voicechat-tts-base-", dir=UNIT.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(staged, 0o644)
        os.replace(staged, UNIT)
    finally:
        Path(staged).unlink(missing_ok=True)
    run(["systemctl", "daemon-reload"], timeout=60)


def prepare(args):
    if os.geteuid() != 0 or Path("/etc/pve").exists():
        raise RuntimeError("Run as root inside the Ubuntu guest, never on the Proxmox host")
    release = Path("/etc/os-release").read_text()
    if 'ID=ubuntu' not in release or 'VERSION_ID="24.04"' not in release:
        raise RuntimeError("This preparation profile targets Ubuntu 24.04")
    if not os.path.ismount("/opt/models"):
        raise RuntimeError("/opt/models must be the mounted model store")
    with install_lock(Path("/run/lock/voicechat-lifecycle.lock")):
        account = pwd.getpwnam("voice")
        if account.pw_uid == 0 or 1000 not in os.getgrouplist("voice", account.pw_gid):
            raise RuntimeError("voice must be unprivileged and belong to passed-through GID 1000")
        if not port_available(PORT):
            raise RuntimeError("127.0.0.1:8082 is occupied; inspect its owner. No service was stopped")
        trusted_root_directory(SOURCE_CONFIG.parent)
        trusted_file(SOURCE_CONFIG)
        binary = verify_binary()
        real_directory(Path("/opt/models"))
        for path in (Path("/opt/models/voice-chat"), Path("/opt/models/voice-chat/tts"),
                     MODEL_DIR):
            real_directory(path, create=True, uid=account.pw_uid, gid=1000, mode=0o2770)
            if path.stat().st_gid != 1000:
                raise RuntimeError(f"Existing shared directory has the wrong GID; it was not changed: {path}")
        run([sys.executable, __file__, "--download-only"], user=True, timeout=7200)
        artifacts = artifact_receipts()
        config = runtime_config(binary, artifacts)
        if CONFIG.exists():
            trusted_file(CONFIG)
            if json.loads(CONFIG.read_text()).get("managed_by") != "Geeboh/VoiceChat":
                raise RuntimeError("Base runtime config is not owned by this installer")
        write_json_atomic(CONFIG, config, account.pw_gid)
        receipt = {
            "schema_version": 1,
            "managed_by": "Geeboh/VoiceChat",
            "status": "prepared_not_started",
            "inference_tested": False,
            "listening": False,
            "endpoint": "http://127.0.0.1:8082",
            "source_commit": SOURCE_REV,
            "ggml_commit": GGML_REV,
            "model_revision": MODEL_REV,
            "binary": binary,
            "artifacts": artifacts,
        }
        if RECEIPT.exists():
            trusted_file(RECEIPT)
            if json.loads(RECEIPT.read_text()).get("managed_by") != "Geeboh/VoiceChat":
                raise RuntimeError("Base runtime receipt is not owned by this installer")
        write_json_atomic(RECEIPT, receipt, account.pw_gid)
        if args.install_service:
            install_unit()
        print("Pinned Qwen Base runtime prepared and hash-verified. No service was started; no inference was run.")
        if args.install_service:
            print("Base service unit installed but not enabled or started. Start it only when GPU use is authorized.")
        else:
            print("Use --install-service to install the separate Base unit. CustomVoice and STT were not changed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-service", action="store_true",
                        help="Install the separate unit without enabling or starting it")
    parser.add_argument("--verify-only", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--download-only", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.verify_only:
        trusted_root_directory(CONFIG.parent)
        trusted_file(CONFIG)
        validate_config(json.loads(CONFIG.read_text()))
        summary = subprocess.run(["vulkaninfo", "--summary"], check=True, text=True,
                                 capture_output=True, timeout=30, cwd="/")
        verify_vulkan_summary(summary.stdout)
        return
    if args.download_only:
        download_models()
        return
    prepare(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, RuntimeError) as exc:
        print(f"Base runtime preparation failed: {exc}. Existing models and runtime were retained.",
              file=sys.stderr)
        sys.exit(1)
