"""Native Windows pilot lifecycle; shared VoiceChat application, no WSL or cloud fallback."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / "src"))
sys.path.insert(0, str(SOURCE / "scripts"))
from package import check_manifest, source_files
from voicechat.platform_storage import linked, plain_path, replace_file, private_directory_scope
from voicechat.config import load
from voicechat.backends import resolved_local_endpoint, LocalConnection, RequestToken, Response

QWEN_REV = "2edb35f87b709a070b2d5379f77e5c52a1daa585"
GGML_REV = "ef4555b7aede4467a5de803b103615e0a5f30dd8"
WHISPER_REV = "45acbbae461c975622bdb6093176b6ddabd1b9ff"
WHISPER_MODEL_REV = "5359861c739e955e79d9a303bcbc70fb988958b1"
BASE_MODEL = ("qwen-talker-1.7b-base-Q8_0.gguf", 2079448256, "4b9a33a236908dd9435a42f7a396e38038329d053b704342a6413c08544c4fda")
WHISPER_MODEL = ("ggml-base.en.bin", 147964211, "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002")
POLYSTRATA = "http://127.0.0.1:8095/v1"
PORTS = (8080, 8081, 8765)
GIB = 1024**3


def say(message):
    print(time.strftime("[%H:%M:%S]"), message, flush=True)


def sha(path):
    with Path(path).open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else hash_stream(fp)


def hash_stream(fp):
    digest = hashlib.sha256()
    for chunk in iter(lambda: fp.read(4 * 1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def file_ok(path, size, digest):
    return path.is_file() and not linked(path) and path.stat().st_size == size and sha(path) == digest


def atomic_json(path, value):
    plain_path(path)
    fd, temp = tempfile.mkstemp(prefix=".voicechat-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(value, fp, indent=2)
            fp.write("\n")
            fp.flush()
            os.fsync(fp.fileno())
        replace_file(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def read_json(path):
    plain_path(path)
    return json.loads(path.read_text(encoding="utf-8"))


def mkdir(path):
    plain_path(path).mkdir(parents=True, exist_ok=True)
    return plain_path(path)


def command(args, *, cwd=None, capture=False, timeout=7200, env=None):
    args = [str(x) for x in args]
    result = subprocess.run(args, cwd=cwd, env=env, check=True, text=True,
                            encoding="utf-8", errors="replace", capture_output=capture,
                            timeout=timeout)
    return result.stdout.strip() if capture else ""


def tools_available(native):
    names = ["ffmpeg", "ffprobe"] + (["git", "cmake"] if native else [])
    missing = [name for name in names if not shutil.which(name)]
    if missing:
        raise RuntimeError("Install these native tools and reopen PowerShell: " + ", ".join(missing))
    for name in ["ffmpeg", "ffprobe"]:
        command([shutil.which(name), "-version"], capture=True, timeout=15)


def native_prerequisites(backend):
    tools_available(True)
    programfiles = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    vswhere = Path(programfiles) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if not vswhere.is_file():
        raise RuntimeError("Install Visual Studio 2022 Build Tools (Desktop development with C++, x64 compiler, Windows SDK)")
    path = command([vswhere, "-latest", "-products", "*", "-version", "[17.0,18.0)",
                    "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                    "-property", "installationPath"], capture=True, timeout=15)
    if not path:
        raise RuntimeError("Visual Studio 2022 x64 C++ tools not detected")
    if backend == "Vulkan":
        sdk = os.environ.get("VULKAN_SDK")
        if not sdk or not all((Path(sdk) / part).is_file() for part in
                              ("Bin/glslc.exe", "Include/vulkan/vulkan.h", "Lib/vulkan-1.lib")):
            raise RuntimeError("Install the Windows x64 Vulkan SDK and reopen PowerShell (VULKAN_SDK/glslc required)")
    say("Native prerequisites detected. CMake build and real service readiness still required.")


def download(url, target, size, digest):
    """Resume only verified range responses; retain partials; publish exact pinned bytes."""
    mkdir(target.parent)
    plain_path(target)
    if target.exists():
        if not file_ok(target, size, digest):
            raise RuntimeError(f"Existing model fails pinned checksum; preserve and inspect: {target}")
        say(f"Verified existing model: {target.name}")
        return
    partial = target.with_suffix(target.suffix + ".partial")
    plain_path(partial)
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > size:
        raise RuntimeError(f"Oversized partial retained: {partial}")
    if offset < size:
        headers = {"Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        say(f"Acquiring {target.name}: {offset}/{size} bytes")
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=60) as response:
            if response.geturl().split(":", 1)[0] != "https":
                raise RuntimeError("Refused non-HTTPS model transfer")
            if offset:
                expected = f"bytes {offset}-{size-1}/{size}"
                if response.status != 206 or response.headers.get("Content-Range") != expected:
                    raise RuntimeError("Upstream range response differs; partial retained")
            elif response.status != 200:
                raise RuntimeError("Expected full HTTP 200 model transfer")
            with partial.open("ab" if offset else "xb" if not partial.exists() else "wb") as fp:
                total, next_log = offset, time.monotonic()
                while block := response.read(4 * 1024 * 1024):
                    total += len(block)
                    if total > size:
                        raise RuntimeError("Transfer exceeds pinned size; partial retained")
                    fp.write(block)
                    if time.monotonic() >= next_log:
                        say(f"{target.name}: {100*total/size:.1f}% ({total/GIB:.2f}/{size/GIB:.2f} GiB)")
                        next_log = time.monotonic() + 10
                fp.flush()
                os.fsync(fp.fileno())
    if not file_ok(partial, size, digest):
        raise RuntimeError(f"Incomplete or corrupt partial retained: {partial}")
    replace_file(partial, target)
    say(f"Verified SHA-256 and retained {target.name}")


def model_specs(include_clone=False):
    baseline = read_json(SOURCE / "config" / "verified-baseline.json")
    qwen = baseline["models"]
    if baseline["runtime"]["commit"] != QWEN_REV or baseline["runtime"]["ggml_commit"] != GGML_REV:
        raise RuntimeError("Qwen runtime pin differs from shared baseline")
    specs = [("qwen", qwen["repository"], qwen["revision"], item["filename"],
              item["bytes"], item["sha256"]) for item in qwen["files"]]
    if include_clone:
        specs.append(("qwen", qwen["repository"], qwen["revision"], *BASE_MODEL))
    return specs + [("whisper", "ggerganov/whisper.cpp", WHISPER_MODEL_REV, *WHISPER_MODEL)]


def model_paths(vault, acquire=False, verify=False, include_clone=False):
    result = {}
    for kind, repo, rev, name, size, digest in model_specs(include_clone):
        path = vault / "models" / kind / rev / name
        if acquire:
            download(f"https://huggingface.co/{repo}/resolve/{rev}/{name}", path, size, digest)
        plain_path(path)
        if not path.is_file() or path.stat().st_size != size or (verify and not file_ok(path, size, digest)):
            raise RuntimeError(f"Missing/invalid model: {path}; run Install or Verify")
        result[name] = path
    return result


def get_source(root, name, url, revision, submodule=False):
    path = mkdir(root / "sources" / name / revision)
    if not (path / ".git").is_dir():
        if any(path.iterdir()):
            raise RuntimeError(f"Refusing unrecognized source directory: {path}")
        command(["git", "init", path])
        command(["git", "-C", path, "config", "core.autocrlf", "false"])
        command(["git", "-C", path, "remote", "add", "origin", url])
    def git(*args):
        return command(["git", "-C", path, *args], capture=True)
    if git("remote", "get-url", "origin") != url or git("status", "--porcelain", "--untracked-files=all"):
        raise RuntimeError(f"Source checkout has unexpected remote or local changes: {path}")
    try:
        head = git("rev-parse", "HEAD")
    except subprocess.CalledProcessError:
        head = ""
    if head != revision:
        command(["git", "-C", path, "fetch", "--depth", "1", "origin", revision])
        command(["git", "-C", path, "checkout", "--detach", revision])
    if submodule:
        command(["git", "-C", path, "submodule", "update", "--init", "--recursive"])
        if command(["git", "-C", path / "ggml", "rev-parse", "HEAD"], capture=True) != GGML_REV:
            raise RuntimeError("Unexpected GGML submodule revision")
        if any(line[:1] != " " for line in subprocess.check_output(
                ["git", "-C", str(path), "submodule", "status", "--recursive"], text=True).splitlines()):
            raise RuntimeError("Unqualified submodule checkout")
    if git("rev-parse", "HEAD") != revision or git("status", "--porcelain", "--untracked-files=all"):
        raise RuntimeError("Source revision/cleanliness check failed")
    return path


def probe_runtime_cli(binary, role):
    """Check the pinned CLI contract, not just a process's return code.

    Qwen tools/tts-server.cpp treats --help as an unrecognised option:
    print_usage writes to stderr and main returns 1. Whisper's pinned
    examples/server/server.cpp explicitly handles --help and exits 0.
    This is only a loader/CLI probe; model and audio readiness follow.
    """
    expected = {"tts": 1, "stt": 0}[role]
    try:
        result = subprocess.run([str(binary), "--help"], cwd=binary.parent,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, check=False, text=True,
                                encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"{binary.name} CLI probe could not run: {error}") from error
    output = result.stdout or ""
    if role == "tts":
        usage = re.search(r"^Usage: .+ --model <gguf> --codec <gguf> \[options\]\s*$", output, re.M)
        markers = ("qwentts.cpp ", "--device <name>", "--host <ip>", "--port <n>")
    else:
        usage = re.search(r"^usage: .+ \[options\]\s*$", output, re.M)
        markers = ("--help", "--threads", "--model", "--host", "--port")
    if result.returncode != expected or not usage or not all(marker in output for marker in markers):
        raise RuntimeError(
            f"{binary.name} CLI probe failed (exit {result.returncode}; "
            f"expected {expected} with pinned usage output). "
            f"Combined stdout/stderr:\n{output[-4000:] or '(no output)'}")
    say(f"Verified {binary.name} CLI (expected help exit {expected}); service readiness still required")


def build_runtime(root, name, backend, jobs):
    qwen = name == "tts"
    revision = QWEN_REV if qwen else WHISPER_REV
    profile = backend if qwen else "CPU"
    target = "tts-server" if qwen else "whisper-server"
    url = "https://github.com/ServeurpersoCom/qwentts.cpp.git" if qwen else "https://github.com/ggml-org/whisper.cpp.git"
    runtime_base = mkdir(root / "runtimes" / name / (revision + "-" + profile))
    receipt = runtime_base / "receipt.json"
    if receipt.exists():
        record = read_json(receipt)
        verify_runtime(root, record, name)
        say(f"Reusing verified {target} ({profile})")
        return record
    source = get_source(root, name, url, revision, qwen)
    build = mkdir(root / "build" / name / (revision + "-" + profile))
    opts = ["-DBUILD_SHARED_LIBS=OFF", "-DGGML_BACKEND_DL=OFF",
            "-DGGML_VULKAN=" + ("ON" if qwen and profile == "Vulkan" else "OFF"),
            "-DGGML_CUDA=OFF", "-DGGML_METAL=OFF", "-DGGML_BLAS=OFF"]
    if not qwen:
        opts += ["-DWHISPER_BUILD_TESTS=OFF", "-DWHISPER_BUILD_EXAMPLES=ON",
                 "-DWHISPER_BUILD_SERVER=ON", "-DWHISPER_CURL=OFF", "-DWHISPER_COMMON_FFMPEG=OFF"]
    if (build / "CMakeCache.txt").is_file():
        say(f"Checking cached {target} ({profile}) build incrementally at {revision}")
    else:
        say(f"Building {target} ({profile}) from exact revision {revision}")
    command(["cmake", "-S", source, "-B", build, "-G", "Visual Studio 17 2022", "-A", "x64", *opts])
    command(["cmake", "--build", build, "--config", "Release", "--target", target, "--parallel", str(jobs)])
    matches = [x for x in build.rglob(target + ".exe") if x.is_file() and "Release" in x.parts]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one native Release executable, got {matches}")
    binary = plain_path(matches[0])
    digest = sha(binary)
    destination = plain_path(mkdir(runtime_base / digest) / binary.name)
    if destination.exists():
        if sha(destination) != digest:
            raise RuntimeError("Existing runtime bytes changed")
    else:
        fd, staged = tempfile.mkstemp(prefix=".exe-stage-", dir=destination.parent)
        with os.fdopen(fd, "wb") as output, binary.open("rb") as input_file:
            shutil.copyfileobj(input_file, output)
            output.flush()
            os.fsync(output.fileno())
        if sha(staged) != digest:
            raise RuntimeError("Staged runtime checksum mismatch")
        replace_file(staged, destination)
    if sha(destination) != digest:
        raise RuntimeError("Runtime copy verification failed")
    # Static build should require no private DLLs. Probe from the promoted
    # directory, not from the compiler's build tree.
    probe_runtime_cli(destination, name)
    record = {"binary": str(destination), "sha256": digest, "revision": revision, "backend": profile}
    atomic_json(receipt, record)
    return record


def manifest_id(source):
    check_manifest(source)
    return sha(source / "MANIFEST.sha256")


def release_path(root, identifier):
    if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{64}", identifier):
        raise RuntimeError("Invalid release identifier")
    path = plain_path(root / "releases" / identifier)
    if manifest_id(path) != identifier:
        raise RuntimeError("Release manifest identity changed")
    return path


def stage_release(root):
    identifier = manifest_id(SOURCE)
    target = root / "releases" / identifier
    mkdir(target.parent)
    if not target.exists():
        stage = Path(tempfile.mkdtemp(prefix=".stage-", dir=target.parent))
        # Retain failed staging for inspection; no automatic deletion of unknown data.
        for name in source_files(SOURCE) + ["MANIFEST.sha256"]:
            dest = stage / name
            mkdir(dest.parent)
            shutil.copyfile(SOURCE / name, dest)
        if manifest_id(stage) != identifier:
            raise RuntimeError("Staged source bytes do not match the source manifest")
        os.rename(stage, target)
    return identifier, release_path(root, identifier)


def app_env(release, root):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GGML_", "WHISPER_ARG_", "PYTHON", "MESA_VK_"))}
    env["PYTHONPATH"] = str(release / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["TEMP"] = env["TMP"] = str(mkdir(root / "tmp"))
    return env


def local_get(base, suffix, headers=None):
    parsed, target, addresses = resolved_local_endpoint(base, suffix)
    token = RequestToken()
    deadline = time.monotonic() + 5
    conn = LocalConnection(parsed, addresses, token, deadline)
    timer = threading.Timer(5, token.cancel)
    timer.daemon = True
    timer.start()
    try:
        conn.connect()
        conn.request("GET", target, headers=headers or {})
        res = conn.getresponse()
        data = res.read(1024 * 1024 + 1)
        if res.status != 200 or len(data) > 1024 * 1024:
            raise RuntimeError("Local endpoint did not return bounded HTTP 200")
        return json.loads(data)
    finally:
        timer.cancel()
        conn.close()


def configure_llm(cfg, args):
    previous = (cfg["llm"].get("base_url"), cfg["llm"].get("model"), cfg["llm"].get("api_key_env"))
    if args.polystrata and (args.llm_url or args.llm_model):
        raise RuntimeError("Use --polystrata or explicit --llm-url and --llm-model, not both")
    if args.polystrata:
        key = args.llm_key_env or cfg["llm"]["api_key_env"]
        headers = {}
        if key:
            if not os.environ.get(key):
                raise RuntimeError("Specified LLM key environment variable is not set")
            headers["Authorization"] = "Bearer " + os.environ[key]
        models = local_get(POLYSTRATA, "/models", headers)
        ids = [item["id"] for item in models["data"] if isinstance(item.get("id"), str)]
        if len(ids) != 1:
            raise RuntimeError("PolyStrata must expose exactly one model; specify its exact model ID manually")
        cfg["llm"].update(base_url=POLYSTRATA, model=ids[0])
        say(f"Discovered configured local PolyStrata model: {ids[0]}")
    elif args.llm_url or args.llm_model:
        if not args.llm_url or not args.llm_model:
            raise RuntimeError("Both LLM URL and exact model ID are required")
        resolved_local_endpoint(args.llm_url, "/chat/completions")
        cfg["llm"].update(base_url=args.llm_url, model=args.llm_model)
    if args.llm_key_env:
        cfg["llm"]["api_key_env"] = args.llm_key_env
    if previous != (cfg["llm"].get("base_url"), cfg["llm"].get("model"), cfg["llm"].get("api_key_env")):
        cfg["llm"]["serving_identity"] = None
    if getattr(args, "strict_json_schema", False):
        cfg["llm"]["strict_json_schema"] = True
    if getattr(args, "voice_tools", False):
        cfg["llm"]["read_only_voice_tools"] = True



def config_path(root, record):
    identifier = record["config_id"]
    if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{32}", identifier):
        raise RuntimeError("Invalid configuration identifier")
    return plain_path(root / "configs" / (identifier + ".json"))


def stage_config(root, cfg):
    identifier = secrets.token_hex(16)
    path = config_path(root, {"config_id": identifier})
    mkdir(path.parent)
    atomic_json(path, cfg)
    load(path)
    return identifier


def install(args, root, vault):
    enable_clone = bool(getattr(args, "enable_cloning", False))
    clone_backend = getattr(args, "clone_backend", "CPU")
    if args.app_only and enable_clone:
        raise RuntimeError("Native cloning requires the managed runtime profile")
    if args.app_only:
        tools_available(False)
    else:
        native_prerequisites("Vulkan" if enable_clone and clone_backend == "Vulkan" else args.backend)
    if shutil.disk_usage(root).free < (2 if args.app_only else (16 if enable_clone and clone_backend != args.backend else 12)) * GIB:
        raise RuntimeError("Insufficient SSD free space for the selected pilot profile")
    if not args.app_only and shutil.disk_usage(vault).free < (6 if enable_clone else 4) * GIB:
        raise RuntimeError("Insufficient vault free space; retain at least 4 GiB (6 GiB with cloning) for acquisition")
    # Fail before acquiring gigabytes if an intended loopback service is occupied.
    for port in ([8765] if args.app_only else list(PORTS) + ([8082] if enable_clone else [])):
        port_free(port)
    os.environ["TEMP"] = os.environ["TMP"] = str(mkdir(root / "tmp"))
    tempfile.tempdir = os.environ["TEMP"]
    identifier, release = stage_release(root)
    env = app_env(release, root)
    active_file = root / "active.json"
    old = read_json(active_file) if active_file.exists() else {}
    prior = old or (read_json(root / "previous.json") if (root / "previous.json").exists() else {})
    if prior:
        cfg = load(config_path(root, prior))
        if prior.get("runtime", {}) and prior["runtime"].get("clone") and not enable_clone:
            raise RuntimeError("Existing cloning profile is enabled; re-run Install -EnableCloning to preserve it")
    else:
        cfg = load(require_token=False)
        cfg.update(state_dir=str(mkdir(root / "state")), audio_dir=str(mkdir(vault / "assets")),
                   access_token=secrets.token_urlsafe(48))
        cfg["tts"]["base_url"] = ""
    configure_llm(cfg, args)
    if (args.tts_url or args.stt_url) and not args.app_only:
        raise RuntimeError("External TTS/STT URLs require AppOnly; native profile owns its local ports")
    for role, url in (("tts", args.tts_url), ("stt", args.stt_url)):
        if url:
            resolved_local_endpoint(url, "/health")
            cfg[role]["base_url"] = url
    runtime = None
    if not args.app_only:
        model_paths(vault, acquire=True, include_clone=enable_clone)
        runtime = {"tts": build_runtime(root, "tts", args.backend, args.jobs),
                   "stt": build_runtime(root, "stt", "CPU", args.jobs),
                   "stt_threads": args.stt_threads}
        cfg["tts"].update(base_url="http://127.0.0.1:8080",
                          runtime_id=f"qwentts.cpp-{args.backend.lower()}-{QWEN_REV}",
                          model_revision=next(item[2] for item in model_specs() if item[0] == "qwen"))
        if enable_clone:
            runtime["clone"] = (runtime["tts"] if clone_backend == args.backend
                                else build_runtime(root, "tts", clone_backend, args.jobs))
            cfg["clone_studio"].update(enabled=True, base_url="http://127.0.0.1:8082",
                                       model_id="qwen3-tts-base", timeout_seconds=120)

        cfg["stt"]["base_url"] = "http://127.0.0.1:8081"
    elif prior.get("runtime"):
        raise RuntimeError("AppOnly cannot deactivate an existing native runtime; use normal Install")
    candidate = {"release": identifier, "runtime": runtime, "config_id": stage_config(root, cfg)}
    command([sys.executable, "-m", "voicechat", "--config", config_path(root, candidate), "--self-check"], cwd=release, env=env, timeout=20)
    # Real owned liveness, native PCM and STT protocol gates before promotion.
    start(args, root, vault, active=candidate, release=release, probe_only=True)
    if old:
        atomic_json(root / "previous.json", old)
    atomic_json(active_file, candidate)
    say("Activated after readiness checks; Windows browser, recognition quality, listening and LLM acceptance remain pending.")


def get_active(root):
    active = read_json(root / "active.json")
    return active, release_path(root, active["release"])


def port_free(port):
    with socket.socket() as sock:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", port))


def owned_listener(port, pid):
    rows = subprocess.check_output(["netstat.exe", "-ano", "-p", "tcp"], text=True, errors="replace")
    # TCP listening rows have wildcard remote port zero; avoid locale-specific state names.
    listeners = [parts for row in rows.splitlines()
                 if len(parts := row.split()) == 5 and parts[0].upper() == "TCP"
                 and parts[1] in {f"127.0.0.1:{port}", f"0.0.0.0:{port}", f"[::]:{port}", f"[::1]:{port}"}
                 and parts[2].endswith(":0")]
    return len(listeners) == 1 and listeners[0][1] == f"127.0.0.1:{port}" and listeners[0][-1] == str(pid)


def wait_ready(proc, port, predicate, seconds=120):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Process exited before readiness on port {port}: {proc.returncode}")
        try:
            if owned_listener(port, proc.pid) and predicate():
                return
        except (OSError, ValueError, RuntimeError, http.client.HTTPException):
            pass
        time.sleep(1)
    raise RuntimeError(f"Owned service on port {port} failed readiness; no other process will be stopped")


def verify_runtime(root, record, role):
    binary = plain_path(record["binary"])
    base = root / "runtimes" / role
    expected = QWEN_REV if role == "tts" else WHISPER_REV
    if (not binary.is_relative_to(base) or record["revision"] != expected or
            record["backend"] not in (("CPU", "Vulkan") if role == "tts" else ("CPU",))
            or not binary.is_file() or sha(binary) != record["sha256"]):
        raise RuntimeError(f"Unverified {role} executable")
    return binary


def start(args, root, vault, *, active=None, release=None, probe_only=False):
    if active is None:
        active, release = get_active(root)
    cfg = load(config_path(root, active))
    tools_available(False)
    runtime = active["runtime"]
    if cfg["listen_host"] != "127.0.0.1":
        raise RuntimeError("Windows pilot requires IPv4 loopback")
    ports = ([8080, 8081] + ([8082] if runtime.get("clone") else []) if runtime else []) + [cfg["listen_port"]]
    if len(ports) != len(set(ports)):
        raise RuntimeError("Service ports overlap")
    for port in ports:
        port_free(port)
    env = app_env(release, root)
    procs = []
    logs = mkdir(root / "logs")
    from windows_job import Job
    with Job() as job, contextlib.ExitStack() as stack:
        def launch(label, argv, cwd):
            log = stack.enter_context((logs / (label + ".log")).open("ab"))
            proc = subprocess.Popen([str(x) for x in argv], cwd=cwd, env=env,
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
            try:
                job.assign(proc)
            except BaseException:
                proc.terminate()
                proc.wait(timeout=10)
                raise
            procs.append((label, proc))
            say(f"Started owned {label} PID {proc.pid}; log: {logs / (label + '.log')}")
            return proc
        try:
            if runtime:
                if (cfg["tts"]["base_url"], cfg["stt"]["base_url"]) != ("http://127.0.0.1:8080", "http://127.0.0.1:8081"):
                    raise RuntimeError("Managed runtime config differs from loopback ports")
                models = model_paths(vault, include_clone=bool(runtime.get("clone")))
                tts = verify_runtime(root, runtime["tts"], "tts")
                stt = verify_runtime(root, runtime["stt"], "stt")
                device = "Vulkan0" if runtime["tts"]["backend"] == "Vulkan" else "CPU"
                say("Qwen TTS uses " + device + "; allow at least 4 GiB GPU headroom if sharing with PolyStrata.")
                t = launch("tts", [tts, "--model", models["qwen-talker-1.7b-customvoice-Q8_0.gguf"],
                           "--codec", models["qwen-tokenizer-12hz-Q8_0.gguf"], "--device", device,
                           "--alias", "qwen3-tts-customvoice", "--lang", "English",
                           "--host", "127.0.0.1", "--port", 8080, "--max-batch", 1], tts.parent)
                wait_ready(t, 8080, lambda: local_get("http://127.0.0.1:8080", "/health").get("status") == "ok"
                           and "qwen3-tts-customvoice" in [x.get("id") for x in local_get("http://127.0.0.1:8080", "/v1/models")["data"]])
                say("Testing actual expressive PCM generation (silent warm-up)")
                payload = json.dumps({"input": "Hello. Take your time.", "instructions": "Warm, calm and unhurried.",
                                      "voice": "ryan", "language": "English", "response_format": "pcm", "max_new_tokens": 300}).encode()
                response = Response("http://127.0.0.1:8080", "/v1/audio/speech", payload, RequestToken(), 120)
                try:
                    if response.response.headers.get_content_type() != "audio/pcm":
                        raise RuntimeError("Qwen returned non-PCM audio")
                    total = sum(len(chunk) for chunk in response.chunks(24_000 * 2 * 120))
                    if not total or total % 2:
                        raise RuntimeError("Warm-up did not return complete PCM")
                finally:
                    response.close()
                s = launch("stt", [stt, "--model", models[WHISPER_MODEL[0]], "--no-gpu",
                                      "--host", "127.0.0.1", "--port", 8081, "--threads",
                                      runtime["stt_threads"], "--language", "en"], stt.parent)
                wait_ready(s, 8081, lambda: local_get("http://127.0.0.1:8081", "/health").get("status") == "ok")
                # Reuse the exact existing whisper silent WAV protocol fixture.
                import io
                import wave
                out = io.BytesIO()
                with wave.open(out, "wb") as wav:
                    wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)
                    wav.writeframes(b"\0\0" * 17600)
                boundary = "VoiceChatWindowsWarmup"
                body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"silence.wav\"\r\nContent-Type: audio/wav\r\n\r\n").encode() + out.getvalue()
                body += (f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"response_format\"\r\n\r\njson\r\n--{boundary}--\r\n").encode()
                response = Response("http://127.0.0.1:8081", "/inference", body, RequestToken(), 120,
                                    content_type=f"multipart/form-data; boundary={boundary}")
                try:
                    if not isinstance(json.loads(b"".join(response.chunks(1024*1024))).get("text"), str):
                        raise RuntimeError("Whisper did not return expected text field")
                finally:
                    response.close()
                say("Native TTS PCM and STT protocol warm-ups succeeded (not a listening/accuracy benchmark)")
                if runtime.get("clone"):
                    if not cfg["clone_studio"]["enabled"] or cfg["clone_studio"]["base_url"] != "http://127.0.0.1:8082":
                        raise RuntimeError("Managed Base cloning configuration differs from the pinned profile")
                    clone = verify_runtime(root, runtime["clone"], "tts")
                    clone_device = "Vulkan0" if runtime["clone"]["backend"] == "Vulkan" else "CPU"
                    say("Starting separate pinned Qwen Base clone worker on " + clone_device)
                    b = launch("clone", [clone, "--model", models[BASE_MODEL[0]],
                               "--codec", models["qwen-tokenizer-12hz-Q8_0.gguf"], "--device", clone_device,
                               "--alias", "qwen3-tts-base", "--lang", "English", "--host", "127.0.0.1",
                               "--port", 8082, "--max-batch", 1], clone.parent)
                    wait_ready(b, 8082, lambda: local_get("http://127.0.0.1:8082", "/health").get("status") == "ok"
                               and [x.get("id") for x in local_get("http://127.0.0.1:8082", "/v1/models")["data"]] == ["qwen3-tts-base"]
                               and isinstance(local_get("http://127.0.0.1:8082", "/v1/audio/voices").get("voices"), list))
                    say("Base model and registry protocol ready; real consented-reference qualification remains pending")

            app = launch("app", [sys.executable, "-m", "voicechat", "--config", config_path(root, active)], release)
            base = f"http://127.0.0.1:{cfg['listen_port']}"
            wait_ready(app, cfg["listen_port"], lambda: local_get(base, "/health").get("application") == "voicechat")
            # Authenticate against the actual running app, not only its public liveness.
            headers = {"Authorization": "Bearer " + cfg["access_token"]}
            status = local_get(base, "/api/status", headers)
            # Exercise real backend stores through their authenticated HTTP endpoints;
            # these are nondestructive reads (new stores initialize private state).
            for route in ("/api/assets", "/api/conversations", "/api/pronunciation", "/api/vocal-palette",
                          "/api/studio", "/api/clone-studio/status"):
                local_get(base, route, headers)
            if status["capabilities"]["tts_pins_configured"] and runtime:
                local_get(base, "/api/voice-profiles", headers)
                local_get(base, "/api/voice-personas", headers)
            if runtime and runtime.get("clone"):
                # Existing consented references are re-registered, never fabricated.
                response = Response(base, "/api/clone-studio/connect", b"{}", RequestToken(),
                                    120, headers=headers)
                try:
                    connected = json.loads(b"".join(response.chunks(1024 * 1024)))
                    if not connected.get("ready") or not connected.get("model_verified"):
                        raise RuntimeError("Clone backend application handshake failed; inspect private log")
                finally:
                    response.close()
            say("Authenticated integrated backend stores passed their readiness probes")

            if probe_only:
                say("Candidate readiness probe passed; stopping the test processes before activation")
                return
            say(f"VoiceChat ready at {base}. Get your access token using -Action Token. Ctrl+C stops this run.")
            if not args.no_browser:
                webbrowser.open(base)
            while True:
                for name, proc in procs:
                    if proc.poll() is not None:
                        raise RuntimeError(f"{name} exited; stopping only this run's children")
                time.sleep(1)
        except KeyboardInterrupt:
            say("Stopping owned processes")
            if probe_only:
                raise RuntimeError("Readiness probe cancelled; no activation")
        finally:
            for _, proc in reversed(procs):
                if proc.poll() is None:
                    proc.terminate()
            for _, proc in reversed(procs):
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["install","start","preflight","doctor","verify","configure","token","rollback","uninstall","selftest"])
    p.add_argument("--root", required=True); p.add_argument("--vault", required=True)
    p.add_argument("--backend", choices=["Vulkan","CPU"], default="Vulkan")
    p.add_argument("--app-only", action="store_true")
    p.add_argument("--enable-cloning", action="store_true")
    p.add_argument("--clone-backend", choices=["Vulkan","CPU"], default="CPU")
    p.add_argument("--strict-json-schema", action="store_true")
    p.add_argument("--voice-tools", action="store_true")
    p.add_argument("--polystrata", action="store_true")
    p.add_argument("--llm-url"); p.add_argument("--llm-model"); p.add_argument("--llm-key-env")
    p.add_argument("--tts-url"); p.add_argument("--stt-url")
    p.add_argument("--jobs", type=int, default=6); p.add_argument("--stt-threads", type=int, default=4)
    p.add_argument("--no-browser", action="store_true")
    args = p.parse_args(argv)
    if args.action == "selftest":
        print(json.dumps({"manifest": manifest_id(SOURCE), "models": len(model_specs(True)), "scope": "source/pin check only"}))
        return
    if os.name != "nt" or not 1 <= args.jobs <= 12 or not 1 <= args.stt_threads <= 12:
        raise RuntimeError("Native Windows and bounded worker counts required")
    if args.action == "preflight":
        tools_available(False) if args.app_only else native_prerequisites("Vulkan" if args.enable_cloning and args.clone_backend == "Vulkan" else args.backend)
        say("Native prerequisite verification completed; no model acquisition or native compilation attempted")
        return
    root, vault = plain_path(args.root), plain_path(args.vault)
    if (root == vault or root.is_relative_to(vault) or vault.is_relative_to(root)
            or any(plain_path(path / ".voicechat-windows").read_text() != "VoiceChat Windows pilot v1" for path in (root, vault))):
        raise RuntimeError("Use the Windows PowerShell launcher with dedicated private roots")
    # Exclusive controller lock prevents parallel install/start/config changes. Token and
    # Doctor are read-only and can be called while the foreground app is running.
    if args.action == "token":
        active, _ = get_active(root)
        print(load(config_path(root, active))["access_token"])
        return
    if args.action == "doctor":
        active, release = get_active(root)
        tools_available(False)
        cfg = load(config_path(root, active))
        print(json.dumps({"release": active["release"], "managed_native_runtime": bool(active["runtime"]),
                          "root_free_gib": round(shutil.disk_usage(root).free / GIB, 2),
                          "vault_free_gib": round(shutil.disk_usage(vault).free / GIB, 2),
                          "llm_configured": bool(cfg["llm"]["model"]), "scope": "configuration and files; not GPU qualification"}))
        return
    import msvcrt
    lock_path = plain_path(root / "controller.lock")
    with os.fdopen(os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_BINARY), "r+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("Another VoiceChat operation is active; stop its foreground run first") from exc
        try:
            if args.action == "install":
                install(args, root, vault)
            elif args.action == "start":
                start(args, root, vault)
            elif args.action == "configure":
                active, _ = get_active(root)
                cfg = load(config_path(root, active)); configure_llm(cfg, args)
                if active["runtime"] and (args.tts_url or args.stt_url):
                    raise RuntimeError("Managed native endpoints cannot be replaced in Configure")
                for role, url in (("tts", args.tts_url), ("stt", args.stt_url)):
                    if url:
                        resolved_local_endpoint(url, "/health")
                        cfg[role]["base_url"] = url
                active["config_id"] = stage_config(root, cfg)
                atomic_json(root / "active.json", active)
                say("LLM configuration saved. Start/doctor does not claim real conversation acceptance.")
            elif args.action == "verify":
                active, _ = get_active(root)
                if active["runtime"]:
                    model_paths(vault, verify=True, include_clone=bool(active["runtime"].get("clone")))
                    for role in ("tts", "stt"):
                        verify_runtime(root, active["runtime"][role], role)
                    if active["runtime"].get("clone"):
                        verify_runtime(root, active["runtime"]["clone"], "tts")
                say("Manifest and selected runtime/model bytes verified")
            elif args.action == "rollback":
                previous = read_json(root / "previous.json")
                release = release_path(root, previous["release"])
                start(args, root, vault, active=previous, release=release, probe_only=True)
                atomic_json(root / "active.json", previous)
                say("Previous release passed readiness and was selected")
            elif args.action == "uninstall":
                # Logical deactivation only; no destructive recursive removal.
                active = root / "active.json"
                if active.exists():
                    record = read_json(active)
                    atomic_json(root / "previous.json", record)
                    active.unlink()
                say("Deactivated. Source, runtime, config, models, audio and logs retained.")
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"VoiceChat Windows: {exc}")
