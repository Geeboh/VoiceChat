#!/usr/bin/env python3
"""Prepare the measured Qwen CustomVoice baseline inside an Ubuntu guest.

No Proxmox host changes, automatic model upgrades, or old-process termination.
Model hashes come from the user's December 2026 verified preflight evidence.
"""
from __future__ import annotations
import argparse
import fcntl
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO = Path(__file__).resolve().parents[1]
SOURCE_URL = "https://github.com/ServeurpersoCom/qwentts.cpp.git"
SOURCE_REV = "2edb35f87b709a070b2d5379f77e5c52a1daa585"
GGML_REV = "ef4555b7aede4467a5de803b103615e0a5f30dd8"
MODEL_REV = "b7ee2e8c7459c3bea99da23e3d178125a7d1713c"
MODEL_FILES = {
    "qwen-talker-1.7b-customvoice-Q8_0.gguf": (2042834304, "cab2cff67a0a557310febe558dc83076b28ed790e491867eb2751759f4cd89fa"),
    "qwen-tokenizer-12hz-Q8_0.gguf": (291150624, "1883beeed99348fc35e23dd225e9082f93f6f8c109330a33d935baa8acdbfd94"),
}
MODEL_DIR = Path("/opt/models/voice-chat/tts/qwen3-tts") / MODEL_REV
BUILD_ROOT = Path("/var/lib/voicechat/build/qwentts") / SOURCE_REV
RUNTIME_DIR = Path("/opt/voicechat-runtimes/qwentts") / SOURCE_REV
CONFIG = Path("/etc/voicechat/tts-runtime.json")
MARKER = "# Managed by Geeboh/VoiceChat"


def run(args, *, user=False, capture=False, timeout=1800, check=True):
    command = (["runuser", "-u", "voice", "--"] if user and os.geteuid() == 0 else []) + list(map(str, args))
    result = subprocess.run(command, check=check, text=True, capture_output=capture,
                            cwd="/", timeout=timeout)
    return result.stdout if capture and check else result


def hash_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_model(path, expected_size, expected_hash):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size != expected_size:
        raise RuntimeError(f"Model is missing, linked, or has an unexpected size: {path}")
    with path.open("rb") as f:
        if f.read(4) != b"GGUF":
            raise RuntimeError(f"Not a GGUF model: {path}")
    if hash_file(path) != expected_hash:
        raise RuntimeError(f"Model checksum mismatch; retained for inspection: {path}")


def real_directory(path, *, create=False, uid=None, gid=None, mode=0o750):
    path = Path(path)
    if path.is_symlink():
        raise RuntimeError(f"Refusing symlink directory: {path}")
    if not path.exists() and create:
        # Check every ancestor before following it.
        real_directory(path.parent)
        path.mkdir(mode=mode)
        if uid is not None or gid is not None:
            os.chown(path, -1 if uid is None else uid, -1 if gid is None else gid)
        os.chmod(path, mode)
    if not path.is_dir() or path.resolve() != path:
        raise RuntimeError(f"Required real directory is missing: {path}")
    return path


def trusted_root_directory(path, *, create=False):
    """Installer destinations must not be writable by the service account."""
    path = Path(path)
    if path != Path("/"):
        trusted_root_directory(path.parent)
    real_directory(path, create=create, uid=0, gid=0, mode=0o755)
    info = path.stat()
    if info.st_uid != 0 or info.st_mode & 0o022:
        raise RuntimeError(f"Root-owned, non-writable installer directory required: {path}")
    return path


def trusted_file(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"Expected an ordinary installer-owned file: {path}")
    info = path.stat()
    if info.st_uid != 0 or info.st_mode & 0o022:
        raise RuntimeError(f"Installer-owned file has unsafe ownership or permissions: {path}")
    return path


def verify_vulkan_summary(output):
    """Fail closed if Mesa selection did not hide llvmpipe/other devices."""
    devices = re.findall(r"deviceName\s*=\s*(.+)", output)
    vendors = re.findall(r"vendorID\s*=\s*(\S+)", output)
    ids = re.findall(r"deviceID\s*=\s*(\S+)", output)
    types = re.findall(r"deviceType\s*=\s*(\S+)", output)
    if (len(devices) != 1 or "RADV NAVI10" not in devices[0]
            or vendors != ["0x1002"] or ids != ["0x731f"]
            or types != ["PHYSICAL_DEVICE_TYPE_DISCRETE_GPU"]):
        raise RuntimeError("Exactly one RX 5700 XT/RADV Navi10 Vulkan device must be selected; llvmpipe is not a valid substitute")


def checkout_clean(path):
    real_directory(path)
    if run(["git", "-C", path, "status", "--porcelain", "--untracked-files=all",
            "--ignore-submodules=none"], user=True, capture=True).strip():
        raise RuntimeError(f"Checkout has local or untracked changes; retained for inspection: {path}")


def owned_service_running():
    """Recognize only the exact supervised worker, never a name-matched process."""
    unit = Path("/etc/systemd/system/voicechat-tts.service")
    if not unit.exists() or not CONFIG.exists():
        return False
    trusted_root_directory(unit.parent)
    trusted_root_directory(CONFIG.parent)
    trusted_file(unit)
    trusted_file(CONFIG)
    if MARKER not in unit.read_text():
        return False
    config = json.loads(CONFIG.read_text())
    if config.get("managed_by") != "Geeboh/VoiceChat":
        return False
    result = run(["systemctl", "show", "--property=MainPID", "--value", "voicechat-tts.service"],
                 capture=True, check=False, timeout=15)
    if result.returncode or not result.stdout.strip().isdigit():
        return False
    pid = int(result.stdout.strip())
    if pid <= 1:
        return False
    expected = Path(config.get("binary", ""))
    if not expected.is_relative_to(RUNTIME_DIR.parent) or expected.resolve() != expected:
        return False
    try:
        if Path(f"/proc/{pid}/exe").resolve(strict=True) != expected:
            return False
    except OSError:
        return False
    sockets = run(["ss", "-H", "-ltnp", "sport = :8080"], capture=True, timeout=15)
    return set(re.findall(r"pid=(\d+)", sockets)) == {str(pid)}


def retained_model_candidates(target, digest):
    """Only the exact CAS address and historical revisions in the same model family."""
    cache = Path(os.environ.get("EMBERCACHE_RESOURCE_ROOT",
        str(Path.home() / ".cache/embercache/resources")))
    if cache.is_absolute():
        yield cache / "objects" / digest[:2] / digest
    for revision in sorted(target.parent.parent.iterdir()):
        if revision == target.parent or revision.is_symlink() or not revision.is_dir():
            continue
        if re.fullmatch(r"[0-9a-f]{40}", revision.name):
            yield revision / target.name


def adopt_retained_model(target, size, digest, *, magic=None):
    """Reflink where supported, otherwise stream once; do not mutate retained input."""
    if target.exists() or target.is_symlink():
        return False
    for candidate in retained_model_candidates(target, digest):
        stage = None
        try:
            if candidate.resolve(strict=True) != candidate:
                continue
            if candidate.stat().st_size != size:
                continue
            source_fd = os.open(candidate, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(source_fd, "rb") as source:
                before = os.fstat(source.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_size != size:
                    continue
                with tempfile.NamedTemporaryFile(prefix=".retained-model-", dir=target.parent, delete=False) as dest:
                    stage = Path(dest.name)
                    # Linux FICLONE is copy-on-write, never a mutable hard-link alias.
                    cloned = False
                    try:
                        fcntl.ioctl(dest.fileno(), 0x40049409, source.fileno())
                        cloned = True
                    except OSError:
                        dest.seek(0)
                        dest.truncate()
                    h = hashlib.sha256()
                    count = 0
                    first = b""
                    if cloned:
                        dest.flush()
                        with stage.open("rb") as reader:
                            while block := reader.read(4 * 1024 * 1024):
                                if not count:
                                    first = block[:4]
                                count += len(block)
                                if count > size:
                                    break
                                h.update(block)
                    else:
                        while block := source.read(4 * 1024 * 1024):
                            if not count:
                                first = block[:4]
                            count += len(block)
                            if count > size:
                                break
                            h.update(block)
                            dest.write(block)
                    after = os.fstat(source.fileno())
                    def identity(info):
                        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                    if (count != size or h.hexdigest() != digest or (magic is not None and first != magic)
                            or identity(before) != identity(after) or identity(after) != identity(candidate.lstat())):
                        continue
                    dest.flush()
                    os.fchmod(dest.fileno(), 0o660)
                    os.fsync(dest.fileno())
                os.link(stage, target, follow_symlinks=False)
                dfd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
                print(f"STD-REUSE-01: reused retained model {target.name} "
                      f"({count} bytes; {'reflink' if cloned else 'verified stream'}; no download)", flush=True)
                return True
        except (FileNotFoundError, PermissionError):
            continue
        finally:
            if stage is not None:
                stage.unlink(missing_ok=True)
    return False


def download_models():
    """Executed as voice. Publish only complete, verified, immutable files."""
    if os.geteuid() == 0:
        raise RuntimeError("Model downloads must run as the unprivileged voice account")
    real_directory(MODEL_DIR)
    lock_fd = os.open(MODEL_DIR / ".voicechat-download.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o660)
    with os.fdopen(lock_fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for name, (size, sha) in MODEL_FILES.items():
            dest = MODEL_DIR / name
            if dest.exists() or dest.is_symlink():
                verify_model(dest, size, sha)
                print(f"Verified cached model: {name}", flush=True)
                continue
            if adopt_retained_model(dest, size, sha, magic=b"GGUF"):
                continue
            url = f"https://huggingface.co/Serveurperso/Qwen3-TTS-GGUF/resolve/{MODEL_REV}/{name}"
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(prefix=f".{name}.", dir=MODEL_DIR, delete=False) as output:
                    temporary = Path(output.name)
                    request = urllib.request.Request(url, headers={"User-Agent": "VoiceChat/bootstrap-0.1"})
                    count = 0
                    with urllib.request.urlopen(request, timeout=90) as response:
                        while block := response.read(4 * 1024 * 1024):
                            count += len(block)
                            if count > size:
                                raise RuntimeError("Download exceeds the pinned model size")
                            output.write(block)
                    output.flush()
                    os.fsync(output.fileno())
                verify_model(temporary, size, sha)
                os.chmod(temporary, 0o660)
                # No overwrite if another actor has created the destination.
                os.link(temporary, dest)
                print(f"Downloaded and verified: {name}", flush=True)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)


def port_available(port=8080):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def write_json_atomic(path, data, gid):
    path = Path(path)
    if path.is_symlink():
        raise RuntimeError(f"Refusing linked config: {path}")
    fd, name = tempfile.mkstemp(prefix=".voicechat-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(name, 0o640)
        os.chown(name, 0, gid)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def copy_binary_unprivileged(source, output):
    """Copy service-writable build paths without root's file-read privileges."""
    code = ("import os,stat,sys; "
            "fd=os.open(sys.argv[1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK); "
            "info=os.fstat(fd); "
            "assert stat.S_ISREG(info.st_mode) and info.st_size<=536870912; "
            "f=os.fdopen(fd,'rb'); "
            "out=sys.stdout.buffer; "
            "[out.write(block) for block in iter(lambda:f.read(1048576),b'')]")
    command = ["runuser", "-u", "voice", "--", sys.executable, "-c", code, str(source)]
    with Path(output).open("wb") as stream:
        subprocess.run(command, check=True, stdout=stream, cwd="/", timeout=120)
        stream.flush()
        os.fsync(stream.fileno())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--skip-packages", action="store_true")
    parser.add_argument("--install-service", action="store_true", help="Install and start the owned TTS unit; refuses an occupied port")
    parser.add_argument("--download-only", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.download_only:
        download_models()
        return
    if os.geteuid() != 0:
        parser.error("Run as root inside the Ubuntu guest")
    if Path("/etc/pve").exists():
        parser.error("Do not install this runtime on the Proxmox host")
    release = Path("/etc/os-release").read_text()
    if 'ID=ubuntu' not in release or 'VERSION_ID="24.04"' not in release:
        parser.error("This tested bootstrap profile targets Ubuntu 24.04")
    if not 1 <= args.jobs <= 32:
        parser.error("--jobs must be between 1 and 32")
    lock_fd = os.open("/run/lock/voicechat-lifecycle.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock_fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Preconditions describe one locked installation state. Do not inspect
        # current/config/process ownership before a concurrent update/uninstall
        # has either completed or caused this nonblocking acquisition to fail.
        account = pwd.getpwnam("voice")
        if account.pw_uid == 0:
            parser.error("voice must be an unprivileged account")
        if not Path("/opt/voicechat/current/src/voicechat").is_dir():
            parser.error("Install the VoiceChat foundation first")
        trusted_root_directory(CONFIG.parent)
        if CONFIG.exists():
            trusted_file(CONFIG)
            if json.loads(CONFIG.read_text()).get("managed_by") != "Geeboh/VoiceChat":
                raise RuntimeError("Runtime config is not owned by this installer")
        running_owned = owned_service_running()
        if running_owned and not args.install_service:
            parser.error("The owned TTS service is running. Use --install-service for a controlled rebuild/restart, or stop that unit before preparing without service activation.")
        restart_owned = args.install_service and running_owned
        if args.install_service and not port_available() and not restart_owned:
            parser.error("127.0.0.1:8080 is occupied. Inspect ss -ltnp; stop its identified owner or keep using that existing server. No process was stopped.")
        if not args.skip_packages:
            env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
            for attempt in range(3):
                try:
                    subprocess.run(["apt-get", "-o", "Acquire::Retries=3", "-o", "Acquire::http::Timeout=20", "update"], check=True, timeout=300, env=env)
                    break
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    if attempt == 2:
                        raise
                    time.sleep(5)
            subprocess.run(["apt-get", "install", "-y", "--no-install-recommends", "build-essential", "cmake", "ninja-build", "git", "ca-certificates", "curl", "ffmpeg", "libvulkan-dev", "glslc", "spirv-headers", "mesa-vulkan-drivers", "vulkan-tools", "binutils"], check=True, timeout=900, env=env)
        real_directory("/opt/models")
        if not os.path.ismount("/opt/models"):
            raise RuntimeError("/opt/models must be the shared array mount before downloading weights")
        if 1000 not in os.getgrouplist("voice", account.pw_gid):
            raise RuntimeError("voice must already belong to passed-through GID 1000")
        for path in [Path("/opt/models/voice-chat"), Path("/opt/models/voice-chat/tts"), MODEL_DIR.parent, MODEL_DIR]:
            real_directory(path, create=True, uid=account.pw_uid, gid=1000, mode=0o2770)
            if path.stat().st_gid != 1000:
                raise RuntimeError(f"Existing shared directory has the wrong GID; it was not changed: {path}")
        for path in [Path("/var/lib/voicechat/build"), BUILD_ROOT.parent, BUILD_ROOT]:
            real_directory(path, create=True, uid=account.pw_uid, gid=account.pw_gid)
        # No broad chmod/chown and no global Git safe.directory exception.
        run([sys.executable, __file__, "--download-only"], user=True, timeout=7200)
        runtime_env = Path("/run/voicechat-build")
        real_directory(runtime_env, create=True, uid=account.pw_uid, gid=account.pw_gid, mode=0o700)
        if runtime_env.stat().st_uid != account.pw_uid or stat.S_IMODE(runtime_env.stat().st_mode) != 0o700:
            raise RuntimeError("Build runtime directory must be owned by voice with mode 0700")
        vulkan = run(["env", "MESA_VK_DEVICE_SELECT=1002:731f!", f"XDG_RUNTIME_DIR={runtime_env}", "vulkaninfo", "--summary"], user=True, capture=True, timeout=30)
        verify_vulkan_summary(vulkan)
        source, build = BUILD_ROOT / "source", BUILD_ROOT / "build"
        if source.is_symlink() or build.is_symlink():
            raise RuntimeError("Source/build directories must not be symlinks")
        if not source.exists():
            run(["git", "init", source], user=True)
            run(["git", "-C", source, "remote", "add", "origin", SOURCE_URL], user=True)
        if run(["git", "-C", source, "remote", "get-url", "origin"], user=True, capture=True).strip() != SOURCE_URL:
            raise RuntimeError("Existing checkout has an unexpected remote")
        checkout_clean(source)
        run(["git", "-C", source, "fetch", "--depth", "1", "origin", SOURCE_REV], user=True)
        run(["git", "-C", source, "checkout", "--detach", SOURCE_REV], user=True)
        run(["git", "-C", source, "submodule", "sync", "--recursive"], user=True)
        run(["git", "-C", source, "submodule", "update", "--init", "--recursive", "--depth", "1"], user=True)
        if run(["git", "-C", source / "ggml", "rev-parse", "HEAD"], user=True, capture=True).strip() != GGML_REV:
            raise RuntimeError("GGML submodule differs from the verified baseline")
        checkout_clean(source)
        checkout_clean(source / "ggml")
        cmake_options = ["-DCMAKE_BUILD_TYPE=Release", "-DGGML_VULKAN=ON", "-DBUILD_SHARED_LIBS=OFF", "-DGGML_BACKEND_DL=OFF"]
        run(["cmake", "-S", source, "-B", build, "-G", "Ninja", *cmake_options], user=True)
        run(["cmake", "--build", build, "--target", "tts-server", "--parallel", str(args.jobs)], user=True, timeout=7200)
        binary = build / "tts-server"
        if binary.is_symlink() or not binary.is_file():
            raise RuntimeError("Expected tts-server build output missing")
        dependencies = run(["readelf", "-d", binary], user=True, capture=True)
        if any("NEEDED" in line and ("libggml" in line or "libqwen" in line) for line in dependencies.splitlines()):
            raise RuntimeError("Unexpected private shared-library dependency; refusing an incomplete runtime promotion")
        # This pinned CLI prints usage and exits 1 for --help; it has no help branch.
        help_result = run([binary, "--help"], user=True, capture=True, check=False, timeout=30)
        if help_result.returncode != 1 or "Usage:" not in help_result.stderr or "--model" not in help_result.stderr:
            raise RuntimeError("Built tts-server did not return its expected pinned CLI usage")
        for path in [Path("/opt/voicechat-runtimes"), RUNTIME_DIR.parent, RUNTIME_DIR]:
            trusted_root_directory(path, create=True)
        destination = RUNTIME_DIR / "tts-server"
        # Install a new inode; a running process is never overwritten in place.
        fd, name = tempfile.mkstemp(prefix=".tts-server-", dir=RUNTIME_DIR)
        os.close(fd)
        try:
            copy_binary_unprivileged(binary, name)
            os.chmod(name, 0o755)
            os.replace(name, destination)
        finally:
            Path(name).unlink(missing_ok=True)
        config = {
            "schema_version": 1, "managed_by": "Geeboh/VoiceChat", "binary": str(destination),
            "binary_sha256": hash_file(destination), "source_commit": SOURCE_REV, "ggml_commit": GGML_REV,
            "cmake_options": cmake_options, "model_revision": MODEL_REV,
            "model": str(MODEL_DIR / next(iter(MODEL_FILES))),
            "codec": str(MODEL_DIR / "qwen-tokenizer-12hz-Q8_0.gguf"),
            "model_files": [{"filename": name, "bytes": value[0], "sha256": value[1]} for name, value in MODEL_FILES.items()],
            "host": "127.0.0.1", "port": 8080, "device": "Vulkan0", "mesa_device_select": "1002:731f!",
            "memory_priority": False, "allow_graphics_queue": False,
        }
        if CONFIG.exists():
            existing = json.loads(CONFIG.read_text())
            if existing.get("managed_by") != "Geeboh/VoiceChat":
                raise RuntimeError("Runtime config is not owned by this installer")
            for key in ["memory_priority", "allow_graphics_queue"]:
                config[key] = existing.get(key, False)
        write_json_atomic(CONFIG, config, account.pw_gid)
        if args.install_service:
            unit = Path("/etc/systemd/system/voicechat-tts.service")
            if unit.is_symlink() or (unit.exists() and MARKER not in unit.read_text()):
                raise RuntimeError("Existing voicechat-tts unit is not owned by this installer")
            trusted_root_directory(unit.parent)
            if unit.exists():
                trusted_file(unit)
            text = (REPO / "deploy/systemd/voicechat-tts.service").read_text()
            fd, staged_unit = tempfile.mkstemp(prefix=".voicechat-tts-", dir=unit.parent)
            try:
                with os.fdopen(fd, "w") as stream:
                    stream.write(text)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.chmod(staged_unit, 0o644)
                os.replace(staged_unit, unit)
            finally:
                Path(staged_unit).unlink(missing_ok=True)
            run(["systemctl", "daemon-reload"])
            run(["systemctl", "enable", "voicechat-tts.service"], timeout=60)
            run(["systemctl", "restart" if restart_owned else "start", "voicechat-tts.service"], timeout=600)
        print("Pinned Qwen runtime prepared. Models were checksum-verified; source and build options are in /etc/voicechat/tts-runtime.json.")
        print("Service installed and warmed." if args.install_service else "No TTS service started. Add --install-service once port 8080 is free, or keep the existing preflight server.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, RuntimeError) as exc:
        print(f"Runtime preparation failed: {exc}. Existing models and build checkpoints were retained.", file=sys.stderr)
        sys.exit(1)

