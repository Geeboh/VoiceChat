#!/usr/bin/env python3
"""Install optional, pinned CPU speech recognition inside the Ubuntu guest."""
from __future__ import annotations
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys

sys.dont_write_bytecode = True
import tempfile
import time
import urllib.request

from lifecycle import install_lock
from runtime_prepare import (checkout_clean, copy_binary_unprivileged, hash_file,
                             port_available, real_directory, run, trusted_file,
                             trusted_root_directory, write_json_atomic)

SOURCE_REV = "45acbbae461c975622bdb6093176b6ddabd1b9ff"
SOURCE_URL = "https://github.com/ggml-org/whisper.cpp.git"
MODEL_REV = "5359861c739e955e79d9a303bcbc70fb988958b1"
MODELS = {
    "base.en": ("ggml-base.en.bin", 147964211, "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002"),
    "small.en": ("ggml-small.en.bin", 487614201, "c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d"),
}
REPO = Path(__file__).resolve().parents[1]
MODEL_DIR = Path("/opt/models/voice-chat/stt/whisper") / MODEL_REV
BUILD_ROOT = Path("/var/lib/voicechat/build/whisper") / SOURCE_REV
RUNTIME_DIR = Path("/opt/voicechat-runtimes/whisper") / SOURCE_REV
CONFIG = Path("/etc/voicechat/stt-runtime.json")
APP_CONFIG = Path("/etc/voicechat/config.json")
UNIT = Path("/etc/systemd/system/voicechat-stt.service")
MARKER = "# Managed by Geeboh/VoiceChat"


def verify_weight(path, size, sha):
    path = Path(path)
    if path.resolve() != path or not path.is_file() or path.stat().st_size != size:
        raise RuntimeError(f"Missing, linked or wrong-sized STT model: {path}")
    if hash_file(path) != sha:
        raise RuntimeError(f"STT model checksum mismatch; retained for inspection: {path}")


def download_weight(model):
    if os.geteuid() == 0:
        raise RuntimeError("Download weights as voice, not root")
    real_directory(MODEL_DIR)
    filename, size, sha = MODELS[model]
    target = MODEL_DIR / filename
    lock_fd = os.open(MODEL_DIR / ".voicechat-download.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o660)
    with os.fdopen(lock_fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if target.exists() or target.is_symlink():
            verify_weight(target, size, sha)
            return
        staged = None
        try:
            with tempfile.NamedTemporaryFile(prefix=f".{filename}.", dir=MODEL_DIR, delete=False) as output:
                staged = Path(output.name)
                request = urllib.request.Request(
                    f"https://huggingface.co/ggerganov/whisper.cpp/resolve/{MODEL_REV}/{filename}",
                    headers={"User-Agent": "VoiceChat/bootstrap-0.1"})
                count = 0
                with urllib.request.urlopen(request, timeout=60) as response:
                    while chunk := response.read(1024 * 1024):
                        count += len(chunk)
                        if count > size:
                            raise RuntimeError("STT download exceeds its pinned size")
                        output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            verify_weight(staged, size, sha)
            os.chmod(staged, 0o660)
            os.link(staged, target)
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)


def own_running_worker():
    if not UNIT.exists() or not CONFIG.exists():
        return False
    trusted_file(UNIT)
    trusted_file(CONFIG)
    config = json.loads(CONFIG.read_text())
    if MARKER not in UNIT.read_text() or config.get("managed_by") != "Geeboh/VoiceChat":
        return False
    result = run(["systemctl", "show", "--property=MainPID", "--value", UNIT.name],
                 capture=True, check=False, timeout=15)
    if result.returncode or not result.stdout.strip().isdigit():
        return False
    pid = int(result.stdout.strip())
    if pid <= 1 or config.get("binary") != str(RUNTIME_DIR / "whisper-server"):
        return False
    try:
        if Path(f"/proc/{pid}/exe").resolve(strict=True) != Path(config["binary"]):
            return False
    except OSError:
        return False
    sockets = run(["ss", "-H", "-ltnp", "sport = :8081"], capture=True, timeout=15)
    return set(re.findall(r"pid=(\d+)", sockets)) == {str(pid)}


def publish_unit():
    trusted_root_directory(UNIT.parent)
    if UNIT.exists():
        trusted_file(UNIT)
        if MARKER not in UNIT.read_text():
            raise RuntimeError("Existing STT unit is not owned by VoiceChat")
    fd, staged = tempfile.mkstemp(prefix=".voicechat-stt-", dir=UNIT.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write((REPO / "deploy/systemd/voicechat-stt.service").read_text())
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(staged, 0o644)
        os.replace(staged, UNIT)
    finally:
        Path(staged).unlink(missing_ok=True)


def configure_app(gid):
    trusted_file(APP_CONFIG)
    original = APP_CONFIG.read_text()
    config = json.loads(original)
    if not isinstance(config.get("stt"), dict):
        raise RuntimeError("Application config has no valid STT block")
    config["stt"]["base_url"] = "http://127.0.0.1:8081"
    config["stt"]["language"] = "en"
    backup = APP_CONFIG.with_name(f"config.before-stt-{time.time_ns()}.json")
    fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(original)
        stream.flush()
        os.fsync(stream.fileno())
    app_unit = UNIT.with_name("voicechat.service")
    trusted_file(app_unit)
    if MARKER not in app_unit.read_text():
        raise RuntimeError("Application service is not owned by VoiceChat")
    active = run(["systemctl", "is-active", "--quiet", "voicechat.service"], check=False, timeout=15).returncode == 0
    write_json_atomic(APP_CONFIG, config, gid)
    try:
        if active:
            run(["systemctl", "restart", "voicechat.service"], timeout=90)
    except subprocess.SubprocessError:
        write_json_atomic(APP_CONFIG, json.loads(original), gid)
        run(["systemctl", "restart", "voicechat.service"], timeout=90, check=False)
        raise


def validate_model_store(local_test):
    if not local_test:
        if not os.path.ismount("/opt/models"):
            raise RuntimeError("Mount the shared model array at /opt/models before downloading")
        return
    try:
        vm = subprocess.run(["systemd-detect-virt", "--vm"], capture_output=True,
                            text=True, timeout=10)
        container = subprocess.run(["systemd-detect-virt", "--container"], capture_output=True,
                                   text=True, timeout=10)
        vm_kind, container_kind = vm.stdout.strip(), container.stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"Cannot verify local-test VM storage safety: {exc}") from exc
    if vm.returncode != 0 or vm_kind not in ("kvm", "qemu") or vm.stderr \
            or container.returncode != 1 or container_kind != "none" or container.stderr:
        raise RuntimeError("Local-test model storage requires a KVM/QEMU VM outside containers")


def prepare(args):
    if os.geteuid() != 0 or Path("/etc/pve").exists():
        raise RuntimeError("Run as root inside the Ubuntu guest; never on the Proxmox host")
    validate_model_store(args.local_test_model_store)
    if args.local_test_model_store:
        print("Local rootfs model storage is for isolated testing and does not validate shared storage.")
    release = Path("/etc/os-release").read_text()
    if 'ID=ubuntu' not in release or 'VERSION_ID="24.04"' not in release:
        raise RuntimeError("The CPU STT bootstrap profile targets Ubuntu 24.04")
    account = pwd.getpwnam("voice")
    if account.pw_uid == 0 or 1000 not in os.getgrouplist("voice", account.pw_gid):
        raise RuntimeError("voice must be unprivileged and belong to passed-through GID 1000")
    if not Path("/opt/voicechat/current/src/voicechat").is_dir():
        raise RuntimeError("Install the VoiceChat foundation first")
    trusted_root_directory(CONFIG.parent)
    trusted_root_directory(UNIT.parent)
    if CONFIG.exists():
        trusted_file(CONFIG)
        if json.loads(CONFIG.read_text()).get("managed_by") != "Geeboh/VoiceChat":
            raise RuntimeError("STT config is not owned by this installer")
    if UNIT.exists() or UNIT.is_symlink():
        trusted_file(UNIT)
        if MARKER not in UNIT.read_text():
            raise RuntimeError("STT unit is not owned by this installer")
    running = own_running_worker()
    if running and not args.install_service:
        raise RuntimeError("Owned STT is running; use --install-service for its controlled restart")
    if args.install_service and not port_available(8081) and not running:
        raise RuntimeError("Port 8081 is occupied by another process. Inspect its owner; nothing was stopped")
    if not args.skip_packages:
        env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
        run_args = {"env": env, "check": True}
        subprocess.run(["apt-get", "-o", "Acquire::Retries=3", "-o", "Acquire::http::Timeout=20", "update"],
                       timeout=300, **run_args)
        subprocess.run(["apt-get", "install", "-y", "--no-install-recommends", "build-essential", "cmake", "ninja-build",
                        "git", "ca-certificates", "binutils", "iproute2"], timeout=900, **run_args)
    real_directory("/opt/models")
    for path in [Path("/opt/models/voice-chat"), Path("/opt/models/voice-chat/stt"), MODEL_DIR.parent, MODEL_DIR]:
        real_directory(path, create=True, uid=account.pw_uid, gid=1000, mode=0o2770)
        if path.stat().st_gid != 1000:
            raise RuntimeError(f"Existing model directory has wrong GID; unchanged: {path}")
    for path in [Path("/var/lib/voicechat/build"), BUILD_ROOT.parent, BUILD_ROOT]:
        real_directory(path, create=True, uid=account.pw_uid, gid=account.pw_gid)
    run([sys.executable, Path(__file__).resolve(), "--download-only", "--model", args.model], user=True, timeout=3600)
    source, build = BUILD_ROOT / "source", BUILD_ROOT / "build"
    if source.is_symlink() or build.is_symlink():
        raise RuntimeError("Source and build paths must not be symlinks")
    if not source.exists():
        run(["git", "init", source], user=True)
        run(["git", "-C", source, "remote", "add", "origin", SOURCE_URL], user=True)
    if run(["git", "-C", source, "remote", "get-url", "origin"], user=True, capture=True).strip() != SOURCE_URL:
        raise RuntimeError("Whisper checkout remote differs from pinned upstream")
    checkout_clean(source)
    run(["git", "-C", source, "fetch", "--depth", "1", "origin", SOURCE_REV], user=True)
    run(["git", "-C", source, "checkout", "--detach", SOURCE_REV], user=True)
    checkout_clean(source)
    options = ["-DCMAKE_BUILD_TYPE=Release", "-DBUILD_SHARED_LIBS=OFF", "-DGGML_BACKEND_DL=OFF",
               "-DGGML_VULKAN=OFF", "-DGGML_CUDA=OFF", "-DGGML_METAL=OFF", "-DGGML_BLAS=OFF",
               "-DWHISPER_BUILD_TESTS=OFF", "-DWHISPER_BUILD_EXAMPLES=ON", "-DWHISPER_BUILD_SERVER=ON",
               "-DWHISPER_CURL=OFF", "-DWHISPER_COMMON_FFMPEG=OFF"]
    run(["cmake", "-S", source, "-B", build, "-G", "Ninja", *options], user=True)
    run(["cmake", "--build", build, "--target", "whisper-server", "--parallel", str(args.jobs)], user=True, timeout=7200)
    binary = build / "bin/whisper-server"
    if binary.is_symlink() or not binary.is_file():
        raise RuntimeError("Expected whisper-server build output is missing")
    deps = run(["readelf", "-d", binary], user=True, capture=True)
    if any("NEEDED" in line and ("libggml" in line or "libwhisper" in line) for line in deps.splitlines()):
        raise RuntimeError("Private shared library dependency would make promotion incomplete")
    run([binary, "--help"], user=True, capture=True, timeout=30)
    for path in [Path("/opt/voicechat-runtimes"), RUNTIME_DIR.parent, RUNTIME_DIR]:
        trusted_root_directory(path, create=True)
    fd, staged = tempfile.mkstemp(prefix=".whisper-server-", dir=RUNTIME_DIR)
    os.close(fd)
    target = RUNTIME_DIR / "whisper-server"
    try:
        copy_binary_unprivileged(binary, staged)
        os.chmod(staged, 0o755)
        os.replace(staged, target)
    finally:
        Path(staged).unlink(missing_ok=True)
    filename, size, sha = MODELS[args.model]
    config = {"schema_version": 1, "managed_by": "Geeboh/VoiceChat", "source_commit": SOURCE_REV,
              "model_revision": MODEL_REV, "model_name": args.model, "model": str(MODEL_DIR / filename),
              "model_size": size, "model_sha256": sha, "binary": str(target), "binary_sha256": hash_file(target),
              "threads": args.threads, "host": "127.0.0.1", "port": 8081, "device": "CPU", "cmake_options": options}
    write_json_atomic(CONFIG, config, account.pw_gid)
    if args.install_service:
        publish_unit()
        run(["systemctl", "daemon-reload"])
        run(["systemctl", "enable", UNIT.name], timeout=60)
        run(["systemctl", "restart" if running else "start", UNIT.name], timeout=300)
        configure_app(account.pw_gid)
    print(f"Pinned CPU STT prepared ({args.model}); recognition quality and microphone latency still require your listening test.")
    print("Application STT endpoint configured after service protocol warm-up." if args.install_service
          else "No STT service started. Add --install-service to activate it when port 8081 is free.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=tuple(MODELS), default="base.en")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--local-test-model-store", action="store_true",
                        help="Use /opt/models on rootfs only inside a verified KVM/QEMU VM")
    parser.add_argument("--install-service", action="store_true")
    parser.add_argument("--skip-packages", action="store_true")
    parser.add_argument("--download-only", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 1 <= args.threads <= 32 or not 1 <= args.jobs <= 32:
        parser.error("--threads and --jobs must be 1..32; stay within your guest CPU allocation")
    if args.download_only:
        download_weight(args.model)
        return
    if os.geteuid() != 0 or Path("/etc/pve").exists():
        parser.error("Run as root inside the Ubuntu guest; never on the Proxmox host")
    with install_lock(Path("/run/lock/voicechat-lifecycle.lock")):
        prepare(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"STT preparation failed: {exc}. Existing model and build files were retained.", file=sys.stderr)
        sys.exit(1)
