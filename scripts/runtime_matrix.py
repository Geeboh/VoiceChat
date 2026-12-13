#!/usr/bin/env python3
"""Run a bounded private matrix against a disposable pinned TTS worker."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import stat
import random
import subprocess
import sys
import threading
import time
import urllib.request
import uuid

SCRIPTS = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(SCRIPTS))
MAX_RUN_SECONDS = 1800
MAX_TRIALS = 32
MAX_PCM_BYTES = 24_000 * 2 * 60
MAX_STT_BYTES = 25 * 1024 * 1024
MAX_LOG_BYTES = 256 * 1024
MAX_PROFILE_TRIALS = 8
IDLE_SECONDS = 60
MIN_FREE_VRAM = 4 * 1024**3
PROFILES = {
    "baseline": {},
    "priority": {"GGML_VK_ENABLE_MEMORY_PRIORITY": "1"},
    "queue": {"GGML_VK_ALLOW_GRAPHICS_QUEUE": "1"},
}
LONG_TEXT = ("A small change in the weather can alter the sound of a familiar place. "
             "Listen for the rain against the window, the pause between each distant car, "
             "and the quiet room returning when the street grows still. " * 5)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


LAUNCHER = load_module("runtime_matrix_tts_launcher", SCRIPTS / "tts-launch.py")


def read_json(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Receipt must be a regular non-symlink file: {path}")
    return json.loads(path.read_text())


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_tts_receipt(path):
    path = Path(path)
    LAUNCHER.trusted_root_directory(path.parent)
    LAUNCHER.trusted_file(path)
    cfg = read_json(path)
    binary = LAUNCHER.validate_runtime(cfg, verify_hashes=True)
    return cfg, binary


def load_stt_receipt(path, audio_path):
    """Check exact receipt fields for the pinned CPU Whisper service."""
    path = Path(path)
    LAUNCHER.trusted_root_directory(path.parent)
    LAUNCHER.trusted_file(path)
    cfg = read_json(path)
    stt = load_module("runtime_matrix_stt_prepare", SCRIPTS / "prepare-stt.py")
    if (cfg.get("managed_by") != "Geeboh/VoiceChat" or cfg.get("schema_version") != 1
            or cfg.get("source_commit") != stt.SOURCE_REV
            or cfg.get("model_revision") != stt.MODEL_REV or cfg.get("device") != "CPU"
            or cfg.get("host") != "127.0.0.1" or cfg.get("port") != 8081):
        raise ValueError("STT receipt does not match the pinned CPU profile")
    if not stt.own_running_worker():
        raise RuntimeError("Optional STT workload requires the verified configured CPU service")
    model = next((item for item in stt.MODELS.values()
                  if item[0] == Path(cfg["model"]).name), None)
    if model is None or (cfg["model_size"], cfg["model_sha256"]) != (model[1], model[2]):
        raise ValueError("STT model fields do not match the pinned receipt profile")
    binary = Path(cfg["binary"])
    expected_binary = stt.RUNTIME_DIR / "whisper-server"
    if binary != expected_binary or binary.resolve() != binary or not binary.is_file():
        raise ValueError("STT binary path is not the installed pinned runtime")
    if sha256_file(binary) != cfg["binary_sha256"]:
        raise ValueError("STT binary checksum differs from its receipt")
    model_path = Path(cfg["model"])
    if model_path != stt.MODEL_DIR / model[0] or model_path.resolve() != model_path:
        raise ValueError("STT model path is not the installed pinned artifact")
    if model_path.stat().st_size != model[1] or sha256_file(model_path) != model[2]:
        raise ValueError("STT model checksum differs from its receipt")
    audio = Path(audio_path)
    if audio.is_symlink() or not audio.is_file() or not 1 <= audio.stat().st_size <= MAX_STT_BYTES:
        raise ValueError("Authorized known-speech audio must be a regular file no larger than 25 MiB")
    return cfg, audio


def checked_report_dir(path):
    path = Path(path)
    if not path.is_absolute() or path.is_symlink() or not path.is_dir():
        raise ValueError("Report directory must be an existing absolute non-symlink directory")
    info = path.stat()
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("Report directory must belong to the runner and deny group/other access")
    return path


def gpu_stats():
    """Read Radeon whole-device VRAM/GTT and utilization counters."""
    found = []
    for device in Path("/sys/class/drm").glob("card[0-9]/device"):
        try:
            if ((device / "vendor").read_text().strip(),
                (device / "device").read_text().strip()) != ("0x1002", "0x731f"):
                continue
            row = {"scope": "device-wide"}
            fields = (("vram_used_bytes", "mem_info_vram_used"),
                      ("vram_total_bytes", "mem_info_vram_total"),
                      ("gtt_used_bytes", "mem_info_gtt_used"),
                      ("gtt_total_bytes", "mem_info_gtt_total"),
                      ("gpu_busy_percent", "gpu_busy_percent"))
            for key, filename in fields:
                node = device / filename
                try:
                    value = node.read_text().strip() if node.is_file() else ""
                except OSError:
                    continue
                if value.isdigit():
                    row[key] = int(value)
            row["available_counters"] = sorted(set(row) - {"scope"})
            row["missing_counters"] = sorted({key for key, _ in fields} - set(row))
            if "vram_used_bytes" in row and "vram_total_bytes" in row:
                found.append(row)
        except OSError:
            continue
    return found[0] if len(found) == 1 else None


def acquire_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def worker_environment(overrides):
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("GGML_VK_", "LD_"))
           and key not in {"MESA_VK_DEVICE_SELECT", "VK_ICD_FILENAMES",
                           "VK_DRIVER_FILES", "VK_ADD_DRIVER_FILES",
                           "VK_LAYER_PATH", "VK_INSTANCE_LAYERS"}}
    env["MESA_VK_DEVICE_SELECT"] = "1002:731f!"
    env.update(overrides)
    return env


def worker_command(cfg, binary, port):
    return [str(binary), "--model", cfg["model"], "--codec", cfg["codec"],
            "--device", "Vulkan0", "--alias", "qwen3-tts-customvoice", "--lang", "English",
            "--host", "127.0.0.1", "--port", str(port), "--max-batch", "1"]


def capture_log(pipe, path, stop):
    kept = 0
    fd = pipe.fileno()
    os.set_blocking(fd, False)
    with path.open("xb") as stream:
        os.chmod(path, 0o600)
        while True:
            try:
                chunk = os.read(fd, 8192)
            except BlockingIOError:
                if stop.is_set():
                    break
                stop.wait(0.05)
                continue
            except OSError:
                break
            if not chunk:
                break
            if kept < MAX_LOG_BYTES:
                chunk = chunk[:MAX_LOG_BYTES - kept]
                stream.write(chunk)
                stream.flush()
                kept += len(chunk)
        stream.flush()


def wait_healthy(base, process, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Disposable worker exited before readiness ({process.returncode})")
        try:
            with urllib.request.urlopen(base + "/health", timeout=2) as response:
                if json.load(response).get("status") == "ok":
                    with urllib.request.urlopen(base + "/v1/models", timeout=2) as models:
                        ids = {entry.get("id") for entry in json.load(models).get("data", [])}
                    if "qwen3-tts-customvoice" not in ids:
                        raise RuntimeError("Disposable port did not identify the pinned Qwen server")
                    return
        except (OSError, ValueError):
            time.sleep(0.25)
    raise RuntimeError("Disposable worker did not become healthy within 120 seconds")

def voice_names(payload):
    names = set()
    def visit(value, field=None):
        if isinstance(value, dict):
            for key, item in value.items():
                if key.lower() in {"id", "name", "voice"} and isinstance(item, str):
                    names.add(item.casefold())
                else:
                    visit(item, key)
        elif isinstance(value, list):
            for item in value:
                visit(item, field)
        elif isinstance(value, str) and field in {"voices", "data"}:
            names.add(value.casefold())
    visit(payload)
    return names


def verify_voice_inventory(base):
    with urllib.request.urlopen(base + "/v1/audio/voices", timeout=5) as response:
        names = voice_names(json.load(response))
    if not {"ryan", "serena"} <= names:
        raise RuntimeError("Pinned server voice inventory lacks required Ryan/Serena presets")
    return sorted(names)


def speech_payload(text, voice, direction):
    return json.dumps({"input": text, "voice": voice, "language": "English",
                       "instructions": direction, "response_format": "pcm",
                       "max_new_tokens": 300, "seed": 42}).encode()


def pcm_request(base, text, voice="ryan", direction="A relaxed conversational delivery.",
                timeout=120, max_bytes=MAX_PCM_BYTES, progress=None):
    request = urllib.request.Request(base + "/v1/audio/speech",
        data=speech_payload(text, voice, direction), headers={"Content-Type": "application/json"})
    started, first, size, nonzero = time.monotonic(), None, 0, False
    with urllib.request.urlopen(request, timeout=min(timeout, 30)) as response:
        if response.headers.get_content_type() != "audio/pcm":
            raise RuntimeError("Worker returned a non-PCM response")
        while chunk := response.read1(3840):
            now = time.monotonic()
            if now - started > timeout:
                raise RuntimeError("Speech request exceeded its wall-clock limit")
            if first is None:
                first = (now - started) * 1000
            size += len(chunk)
            nonzero = nonzero or any(chunk)
            if progress is not None:
                progress.update({"pcm_bytes": size, "first_pcm_ms": round(first, 3),
                                 "nonzero_pcm_samples": nonzero})
            if size > max_bytes:
                raise RuntimeError("Speech request exceeded its PCM byte limit")
    if not size or size % 2:
        raise RuntimeError("Worker did not return complete non-empty PCM16 samples")
    if not nonzero:
        raise RuntimeError("Worker returned only zero-valued PCM samples")
    elapsed = time.monotonic() - started
    audio_seconds = size / 48_000
    return {"elapsed_seconds": round(elapsed, 3), "first_pcm_ms": round(first, 3),
            "pcm_bytes": size, "nonzero_pcm_samples": nonzero,
            "audio_seconds": round(audio_seconds, 3),
            "realtime_factor": round(elapsed / audio_seconds, 4)}


def cancel_then_next(base, timeout=120):
    request = urllib.request.Request(base + "/v1/audio/speech",
        data=speech_payload("Please begin a short sentence now.", "ryan", "Speak calmly."),
        headers={"Content-Type": "application/json"})
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=min(timeout, 30)) as response:
        if response.headers.get_content_type() != "audio/pcm":
            raise RuntimeError("Cancellation probe returned non-PCM response")
        first = response.read1(3840)
        if not first or len(first) % 2 or not any(first):
            raise RuntimeError("Cancellation probe received no valid nonzero first PCM")
        first_ms = (time.monotonic() - started) * 1000
    return {"first_pcm_ms": round(first_ms, 3),
            "next_request": pcm_request(base, "I am the next request after cancellation.",
                                        timeout=timeout)}


def run_stt(audio_path, timeout=120):
    boundary = "voicechat-" + uuid.uuid4().hex
    prefix = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
              f"filename=\"authorized-audio\"\r\nContent-Type: application/octet-stream\r\n\r\n").encode()
    body = prefix + audio_path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request("http://127.0.0.1:8081/inference", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=timeout) as response:
        response.read(1024 * 1024)
        if response.status != 200:
            raise RuntimeError("Configured CPU STT service returned failure")
    return {"elapsed_seconds": round(time.monotonic() - started, 3),
            "audio_sha256": sha256_file(audio_path), "audio_bytes": audio_path.stat().st_size,
            "transcript_retained": False}


def write_private(path, report):
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(report, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def mean(values):
    values = list(values)
    return sum(values) / len(values) if values else float("inf")

def supports_combined(candidate, baseline):
    gates = ("runtime_device_selection_observed", "hardware_activity_observed",
             "valid_nonzero_pcm_observed")
    if (candidate.get("status") != "measured" or baseline.get("status") != "measured"
            or not all(candidate.get(gate) and baseline.get(gate) for gate in gates)):
        return False
    for label in ("short_cold", "short_warm", "long_warm_a", "long_warm_b"):
        for metric in ("realtime_factor", "first_pcm_ms"):
            left = [trial[metric] for trial in candidate["trials"]
                    if trial.get("trial") == label and metric in trial]
            right = [trial[metric] for trial in baseline["trials"]
                     if trial.get("trial") == label and metric in trial]
            if not left or not right or mean(left) >= mean(right):
                return False
    return True


def run_profile(name, overrides, cfg, binary, report_dir, deadline, audio=None):
    if time.monotonic() >= deadline:
        return {"profile": name, "status": "skipped_matrix_time_budget"}
    before = gpu_stats()
    if before is None or before["vram_total_bytes"] - before["vram_used_bytes"] < MIN_FREE_VRAM:
        return {"profile": name, "status": "refused_insufficient_device_headroom",
                "gpu_before": before, "minimum_free_vram_bytes": MIN_FREE_VRAM}
    binary = LAUNCHER.validate_runtime(cfg, verify_hashes=True)
    port, process, log_thread = acquire_port(), None, None
    log_stop = threading.Event()
    base = f"http://127.0.0.1:{port}"
    log_path = report_dir / f"{name}-{uuid.uuid4().hex}.worker.log"
    trials, stt_state, count = [], {}, 0
    profile_result = None
    try:
        print(f"RUNTIME_MATRIX worker_start profile={name} port={port}",
              file=sys.stderr, flush=True)
        process = subprocess.Popen(worker_command(cfg, binary, port), cwd=str(binary.parent),
            env=worker_environment(overrides), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, close_fds=True)
        worker_binary_sha256 = sha256_file(Path(f"/proc/{process.pid}/exe"))
        if worker_binary_sha256 != cfg["binary_sha256"]:
            raise RuntimeError("Disposable worker executable changed from the verified receipt")
        log_thread = threading.Thread(target=capture_log,
            args=(process.stdout, log_path, log_stop), daemon=True)
        log_thread.start()
        wait_healthy(base, process, timeout=min(120, max(1, deadline-time.monotonic())))
        print(f"RUNTIME_MATRIX worker_ready profile={name}",
              file=sys.stderr, flush=True)
        voices = verify_voice_inventory(base)
        device_deadline = min(deadline, time.monotonic() + 5)
        logs = ""
        while time.monotonic() < device_deadline:
            if log_path.exists():
                logs = log_path.read_text(errors="replace")
            if (re.search(r"llvmpipe|lavapipe|software rasterizer", logs, re.IGNORECASE)
                    or re.search(r"1002:731f|RX ?5700 ?XT|NAVI10", logs, re.IGNORECASE)):
                break
            time.sleep(0.05)
        if re.search(r"llvmpipe|lavapipe|software rasterizer", logs, re.IGNORECASE):
            raise RuntimeError("Software Vulkan detected; refusing GPU acceptance")
        selected = re.search(r"1002:731f|RX ?5700 ?XT|NAVI10", logs, re.IGNORECASE) is not None
        if not selected:
            raise RuntimeError("Worker logs did not identify the pinned Radeon device")
        def measure(label, text, voice="ryan", direction="A relaxed conversational delivery."):
            nonlocal count
            if count >= MAX_PROFILE_TRIALS or time.monotonic() >= deadline:
                raise TimeoutError("Matrix trial/time budget exhausted")
            print(f"RUNTIME_MATRIX trial_start profile={name} trial={label}",
                  file=sys.stderr, flush=True)
            count += 1
            if label.startswith("long_warm") and audio is not None and "thread" not in stt_state:
                def stt_work():
                    try:
                        stt_state["result"] = run_stt(audio, timeout=min(120, max(1, deadline-time.monotonic())))
                    except Exception as exc:
                        stt_state["error"] = f"{type(exc).__name__}: {exc}"
                stt_state["thread"] = threading.Thread(target=stt_work, daemon=True)
                stt_state["thread"].start()
            samples, stop = [], threading.Event()
            def sample_gpu():
                while not stop.wait(0.1):
                    row = gpu_stats()
                    if row and row.get("gpu_busy_percent", 0) > 0:
                        samples.append(row["gpu_busy_percent"])
            gpu_start = gpu_stats()
            sampler = threading.Thread(target=sample_gpu, daemon=True)
            sampler.start()
            progress = {"pcm_bytes": 0, "nonzero_pcm_samples": False}
            started = time.monotonic()
            failure = None
            try:
                result = pcm_request(base, text, voice, direction,
                    timeout=min(120, max(1, deadline-time.monotonic())), progress=progress)
            except Exception as exc:
                failure = exc
            finally:
                stop.set()
                sampler.join(timeout=1)
            gpu_end = gpu_stats()
            if failure:
                progress.update({"trial": label, "voice": voice, "status": "failed",
                    "elapsed_seconds": round(time.monotonic()-started, 3),
                    "gpu_start": gpu_start, "gpu_end": gpu_end,
                    "hardware_activity_observed": bool(samples),
                    "error": f"{type(failure).__name__}: {failure}"})
                trials.append(progress)
                print(f"RUNTIME_MATRIX trial_failed profile={name} trial={label} "
                      f"elapsed_seconds={progress['elapsed_seconds']}",
                      file=sys.stderr, flush=True)
                raise failure
            result.update({"trial": label, "voice": voice, "gpu_start": gpu_start,
                           "gpu_end": gpu_end, "hardware_activity_observed": bool(samples)})
            trials.append(result)
            print(f"RUNTIME_MATRIX trial_done profile={name} trial={label} "
                  f"elapsed_seconds={result['elapsed_seconds']} "
                  f"first_pcm_ms={result['first_pcm_ms']} "
                  f"realtime_factor={result['realtime_factor']} "
                  f"hardware_activity={bool(samples)}", file=sys.stderr, flush=True)
            return result
        measure("short_cold", "Hello. What would you like to talk about?")
        warm_trials = [("short_warm", "Hello. What would you like to talk about?"),
                       ("long_warm_a", LONG_TEXT), ("long_warm_b", LONG_TEXT)]
        random.Random(42).shuffle(warm_trials)
        for label, text in warm_trials:
            measure(label, text, direction="Read this passage clearly and naturally.")
        measure("voice_change", "I understand. Take your time.", "serena",
                "Warm, quiet reassurance with an unhurried cadence.")
        print(f"RUNTIME_MATRIX idle_start profile={name} seconds={IDLE_SECONDS}",
              file=sys.stderr, flush=True)
        time.sleep(min(IDLE_SECONDS, max(0, deadline-time.monotonic())))
        print(f"RUNTIME_MATRIX idle_done profile={name}", file=sys.stderr, flush=True)
        measure("after_idle_60s", "That was unexpected. Tell me more.",
                direction="Curious and lightly amused, without exaggerated laughter.")
        if count + 2 > MAX_PROFILE_TRIALS:
            raise TimeoutError("Matrix trial budget exhausted before cancel/next probe")
        count += 2
        cancel_started = time.monotonic()
        try:
            canceled = cancel_then_next(base, timeout=min(120, max(1, deadline-time.monotonic())))
        except Exception as exc:
            trials.append({"trial": "cancel_then_next", "status": "failed",
                "elapsed_seconds": round(time.monotonic()-cancel_started, 3),
                "error": f"{type(exc).__name__}: {exc}"})
            raise
        trials.append({"trial": "cancel_then_next", **canceled})
        if "thread" in stt_state:
            stt_state["thread"].join(timeout=min(120, max(1, deadline-time.monotonic())))
            if stt_state["thread"].is_alive():
                stt_state["error"] = "CPU STT request exceeded bounded wait"
        logs = log_path.read_text(errors="replace") if log_path.exists() else ""
        gpu_acceptance = selected and not re.search(
            r"llvmpipe|lavapipe|software rasterizer", logs, re.IGNORECASE)
        profile_result = {"profile": name, "status": "measured", "port": port,
                "worker_log": str(log_path), "voice_inventory": voices,
                "binary_sha256": cfg["binary_sha256"],
                "model_sha256": next(item["sha256"] for item in cfg["model_files"]
                                     if item["filename"] == Path(cfg["model"]).name),
                "worker_binary_sha256": worker_binary_sha256,
                "codec_sha256": next(item["sha256"] for item in cfg["model_files"]
                                     if item["filename"] == Path(cfg["codec"]).name),
                "overrides": overrides,
                "runtime_device_selection_observed": gpu_acceptance,
                "hardware_activity_observed": any(t["hardware_activity_observed"] for t in trials if "hardware_activity_observed" in t),
                "valid_nonzero_pcm_observed": all(t["nonzero_pcm_samples"] for t in trials if "pcm_bytes" in t),
                "gpu_before": before, "gpu_after": gpu_stats(), "trials": trials,
                "trial_count": count, "cpu_stt": stt_state.get("result"),
                "cpu_stt_error": stt_state.get("error")}
    except Exception as exc:
        profile_result = {"profile": name, "status": "failed",
            "worker_log": str(log_path), "gpu_before": before, "trials": trials,
            "error": f"{type(exc).__name__}: {exc}", "trial_count": count}
    finally:
        cleanup = {"worker_stopped": process is None, "worker_returncode": None}
        if process is not None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            cleanup["worker_stopped"] = process.poll() is not None
            cleanup["worker_returncode"] = process.returncode
            cleanup["device_after_worker_exit"] = gpu_stats()
        log_stop.set()
        if process is not None and process.stdout:
            process.stdout.close()
        if log_thread:
            log_thread.join(timeout=2)
            cleanup["log_capture_finished"] = not log_thread.is_alive()
        if "thread" in stt_state and stt_state["thread"].is_alive():
            stt_state["thread"].join(timeout=1)
        if profile_result is not None:
            profile_result["cleanup"] = cleanup
    return profile_result


def run_matrix(receipt, report_dir, stt_receipt=None, stt_audio=None):
    if os.geteuid() == 0:
        raise ValueError("Run as the unprivileged voice account, never as root")
    checked_report_dir(report_dir)
    cfg, binary = load_tts_receipt(receipt)
    if bool(stt_receipt) != bool(stt_audio):
        raise ValueError("--stt-receipt and --stt-audio must be supplied together")
    stt_data = load_stt_receipt(stt_receipt, stt_audio) if stt_receipt else None
    audio = stt_data[1] if stt_data else None
    run_id = uuid.uuid4().hex
    path = Path(report_dir) / f"runtime-matrix-{run_id}.json"
    deadline = time.monotonic() + MAX_RUN_SECONDS
    report = {"schema_version": 1, "run_id": run_id, "status": "running",
        "evidence_scope": "device-wide GPU counters; no listening or winner claim",
        "receipt": str(Path(receipt)), "receipt_sha256": sha256_file(receipt),
        "source_commit": cfg["source_commit"], "ggml_commit": cfg["ggml_commit"],
        "model_revision": cfg["model_revision"],
        "artifacts": {"binary_sha256": cfg["binary_sha256"],
                      "model_sha256": next(item["sha256"] for item in cfg["model_files"]
                                           if item["filename"] == Path(cfg["model"]).name),
                      "codec_sha256": next(item["sha256"] for item in cfg["model_files"]
                                           if item["filename"] == Path(cfg["codec"]).name)},
        "profiles": [], "winner": None,
        "stt_runtime": ({"source_commit": stt_data[0]["source_commit"],
            "model_revision": stt_data[0]["model_revision"],
            "binary_sha256": stt_data[0]["binary_sha256"],
            "model_sha256": stt_data[0]["model_sha256"],
            "audio_sha256": sha256_file(audio), "audio_bytes": audio.stat().st_size}
            if stt_data else {"status": "not_requested"}),
        "limits": {"wall_seconds": MAX_RUN_SECONDS, "max_trials": MAX_TRIALS,
                   "max_pcm_bytes_per_trial": MAX_PCM_BYTES, "max_stt_audio_bytes": MAX_STT_BYTES}}
    try:
        for index, (name, overrides) in enumerate(PROFILES.items()):
            print(f"RUNTIME_MATRIX profile_start profile={name}",
                  file=sys.stderr, flush=True)
            profile = run_profile(name, overrides, cfg, binary, Path(report_dir), deadline, audio)
            report["profiles"].append(profile)
            print(f"RUNTIME_MATRIX profile_end profile={name} status={profile.get('status')} "
                  f"trial_count={profile.get('trial_count', 0)}",
                  file=sys.stderr, flush=True)
            if profile.get("status") == "failed":
                raise RuntimeError(profile["error"])
            if profile.get("status") in {"refused_insufficient_device_headroom",
                                         "skipped_matrix_time_budget"}:
                report["status"] = profile["status"]
                for later in list(PROFILES)[index + 1:]:
                    report["profiles"].append({"profile": later,
                        "status": f"skipped_after_{profile['status']}"})
                report["profiles"].append({"profile": "combined",
                    "status": "skipped_after_incomplete_single_variable_profiles"})
                break
        if report["status"] == "running":
            base = next(p for p in report["profiles"] if p["profile"] == "baseline")
            singles = [p for p in report["profiles"] if p["profile"] in ("priority", "queue")]
            justified = any(supports_combined(profile, base) for profile in singles)
            report["combined_eligibility"] = {"justified": justified,
                "rule": "every comparable cold/warm short/long sample improves both RTF and first PCM with active valid GPU evidence"}
            if justified:
                print("RUNTIME_MATRIX profile_start profile=combined", file=sys.stderr, flush=True)
                profile = run_profile("combined", {
                    **PROFILES["priority"], **PROFILES["queue"]}, cfg, binary,
                    Path(report_dir), deadline, audio)
                report["profiles"].append(profile)
                print(f"RUNTIME_MATRIX profile_end profile=combined status={profile.get('status')} "
                      f"trial_count={profile.get('trial_count', 0)}",
                      file=sys.stderr, flush=True)
                if profile.get("status") == "failed":
                    raise RuntimeError(profile["error"])
                if profile.get("status") != "measured":
                    report["status"] = profile["status"]
            else:
                report["profiles"].append({"profile": "combined",
                    "status": "skipped_not_justified"})
            report["cpu_tts"] = {"status": "unsupported_by_pinned_receipt"}
            report["gpu_acceptance"] = "eligible_for_review" if any(
                p.get("status") == "measured" and p.get("runtime_device_selection_observed")
                and p.get("hardware_activity_observed") and p.get("valid_nonzero_pcm_observed")
                for p in report["profiles"]) else "not_established"
            if report["status"] == "running":
                report["status"] = "completed"
    except Exception as exc:
        report["status"] = "failed"
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        report["trial_count"] = sum(p.get("trial_count", 0) for p in report["profiles"])
        missing = set()
        measured = [p for p in report["profiles"] if p.get("status") == "measured"]
        if not measured:
            missing.add("no_profile_completed_workload")
        for profile in measured:
            for key, gate in (("runtime_device_selection_observed", "runtime_device_selection"),
                              ("hardware_activity_observed", "hardware_activity"),
                              ("valid_nonzero_pcm_observed", "nonzero_valid_pcm")):
                if not profile.get(key):
                    missing.add(gate)
            for sample in (profile.get("gpu_before"), profile.get("gpu_after")):
                if sample is None:
                    missing.add("device_wide_gpu_counters_unavailable")
                else:
                    missing.update(f"missing_device_counter:{key}"
                                   for key in sample.get("missing_counters", []))
        report["gpu_acceptance_missing_gates"] = sorted(missing)
        report["elapsed_seconds"] = round(MAX_RUN_SECONDS - max(0, deadline-time.monotonic()), 3)
        write_private(path, report)
    return path, report



def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, default=Path("/etc/voicechat/tts-runtime.json"))
    parser.add_argument("--report-dir", required=True, type=Path)
    parser.add_argument("--stt-receipt", type=Path)
    parser.add_argument("--stt-audio", type=Path,
                        help="Administrator-authorized known-speech audio, maximum 25 MiB")
    args = parser.parse_args(argv)
    path, report = run_matrix(args.receipt, args.report_dir, args.stt_receipt, args.stt_audio)
    print(json.dumps({"status": report["status"], "report": str(path),
        "gpu_acceptance": report.get("gpu_acceptance", "not_established"), "winner": None}))
    if report["status"] != "completed":
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, TimeoutError,
            subprocess.SubprocessError) as exc:
        raise SystemExit(f"runtime matrix failed: {exc}")
