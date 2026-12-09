#!/usr/bin/env python3
"""Read-only, bounded VoiceChat diagnostics. Raw configuration and audio are excluded."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import pwd
import re
import selectors
import shutil
import stat
import subprocess
import tempfile
import time
import uuid
import zipfile

UNITS = ("voicechat.service", "voicechat-tts.service", "voicechat-stt.service", "voicechat-https.service")
MAX_TEXT = 64 * 1024
CAPABILITIES = ("chat_configured", "tts_configured", "stt_configured", "voice_cloning", "streaming_pcm_playback",
                "streaming_llm_segments", "full_duplex", "automatic_cleanup", "audio_tools")


def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def redact(text, secrets=()):
    for secret in secrets:
        if isinstance(secret, str) and len(secret) >= 8:
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"(?i)(authorization\s*[:=]\s*(?:bearer|basic)\s+)[^\s,;]+", r"\1[REDACTED]", text)
    text = re.sub(r"(?i)([\"']?(?:access[_-]?token|api[_-]?key|password|secret)[\"']?\s*[:=]\s*)[^\r\n,}]+", r"\1[REDACTED]", text)
    return text


def bounded_command(argv, *, timeout=15, limit=MAX_TEXT, secrets=()):
    started = time.monotonic()
    result = {"command": Path(argv[0]).name, "status": "unavailable", "output": "", "truncated": False}
    try:
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except (OSError, ValueError) as exc:
        result["error_type"] = type(exc).__name__
        return result
    collected = bytearray()
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    try:
        deadline = started + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                result["status"] = "timeout"
                process.kill()
                break
            ready = selector.select(min(remaining, 0.2))
            if ready:
                piece = os.read(process.stdout.fileno(), min(8192, limit + 1 - len(collected)))
                if not piece:
                    result["status"] = "collected"
                    break
                collected.extend(piece)
                if len(collected) > limit:
                    result["truncated"] = True
                    result["status"] = "output_limit"
                    process.kill()
                    break
            elif process.poll() is not None:
                result["status"] = "collected"
                break
        process.wait(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        process.wait(timeout=2)
        result["status"] = "collection_error"
    finally:
        selector.close()
        process.stdout.close()
    result["exit_code"] = process.returncode
    result["output"] = redact(bytes(collected[:limit]).decode("utf-8", errors="replace"), secrets)
    result["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return result


def read_json(path, limit=1024 * 1024):
    if path.is_symlink():
        raise ValueError("Symlink configuration/manifest was not read")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Configuration/manifest is not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            body = stream.read(limit + 1)
    finally:
        os.close(fd)
    if len(body) > limit:
        raise ValueError("JSON file exceeded the collection limit")
    value = json.loads(body)
    if not isinstance(value, dict):
        raise ValueError("Expected JSON object")
    return value


def safe_config(config):
    result = {"readable": True, "raw_configuration_included": False,
              "token_configured": isinstance(config.get("access_token"), str) and len(config["access_token"]) >= 32,
              "allowed_origin_count": len(config.get("allowed_origins", [])) if isinstance(config.get("allowed_origins"), list) else None,
              "backends": {}}
    for name in ("llm", "tts", "stt"):
        block = config.get(name, {})
        if not isinstance(block, dict):
            block = {}
        result["backends"][name] = {"endpoint_configured": bool(block.get("base_url"))}
        if name == "llm":
            result["backends"][name]["model_id_configured"] = bool(block.get("model"))
            result["backends"][name]["credential_variable_configured"] = bool(block.get("api_key_env"))
        if name == "tts":
            result["backends"][name]["instruction_support_declared"] = block.get("supports_instructions") is True
    for name in ("listen_port", "max_upload_bytes", "max_audio_seconds"):
        if type(config.get(name)) is int:
            result[name] = config[name]
    return result


def safe_runtime(config):
    result = {"status": "recorded_provenance_only", "model_bytes_rehashed": False}
    for key in ("source_commit", "ggml_commit", "model_revision", "binary_sha256", "model_sha256"):
        value = config.get(key)
        if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value):
            result[key] = value
    for key in ("schema_version", "port", "threads", "model_size"):
        if type(config.get(key)) is int:
            result[key] = config[key]
    for key in ("memory_priority", "allow_graphics_queue"):
        if type(config.get(key)) is bool:
            result[key] = config[key]
    for key in ("device", "model_name", "mesa_device_select"):
        value = config.get(key)
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9:!_.-]{1,80}", value):
            result[key] = value
    result["model_files"] = []
    for item in config.get("model_files", [])[:20] if isinstance(config.get("model_files"), list) else []:
        if not isinstance(item, dict):
            continue
        if (isinstance(item.get("filename"), str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,200}", item["filename"])
                and isinstance(item.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", item["sha256"])
                and type(item.get("bytes")) is int):
            result["model_files"].append({k: item[k] for k in ("filename", "sha256", "bytes")})
    return result


def local_app(config):
    port = config.get("listen_port", 8765)
    if type(port) is not int or not 1024 <= port <= 65535:
        return {"status": "invalid_port"}
    result = {"status": "unavailable", "port": port}
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", "/health", headers={"Connection": "close"})
        response = connection.getresponse()
        body = response.read(16385)
        if len(body) > 16384:
            return {"status": "oversized_response"}
        health = json.loads(body)
        if not isinstance(health, dict) or health.get("application") != "voicechat" or health.get("status") != "ok":
            return {"status": "unrecognized_listener"}
        result = {"status": "ok", "application_liveness": True, "backend_readiness": "not_probed", "port": port}
        version = health.get("version")
        if isinstance(version, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", version):
            result["version"] = version
        connection.close()
        token = config.get("access_token", "")
        if isinstance(token, str) and len(token) >= 32:
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            connection.request("GET", "/api/status", headers={"Authorization": "Bearer " + token, "Connection": "close"})
            response = connection.getresponse()
            status = json.loads(response.read(16385))
            capabilities = status.get("capabilities", {}) if isinstance(status, dict) else {}
            result["declared_capabilities"] = {k: capabilities[k] for k in CAPABILITIES if type(capabilities.get(k)) is bool}
    except (OSError, ValueError, http.client.HTTPException):
        result["collection_error"] = "connection_or_response_unavailable"
    finally:
        connection.close()
    return result


def host_facts():
    result = {"kernel": platform.release(), "machine": platform.machine(), "python": platform.python_version()}
    try:
        os_release = {}
        for line in Path("/etc/os-release").read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key in {"ID", "VERSION_ID", "VERSION_CODENAME"}:
                os_release[key] = value.strip('"')
        result["os_release"] = os_release
    except OSError:
        result["os_release"] = {"status": "unreadable"}
    result["memory"] = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if key in {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}:
                result["memory"][key + "_kib"] = int(value.split()[0])
    except (OSError, ValueError):
        result["memory"]["status"] = "unreadable"
    result["cgroup"] = {}
    for name in ("memory.max", "memory.current", "cpu.max"):
        try:
            result["cgroup"][name] = (Path("/sys/fs/cgroup") / name).read_text()[:100].strip()
        except OSError:
            result["cgroup"][name] = "unreadable"
    result["gpu_memory"] = []
    for render in sorted(Path("/sys/class/drm").glob("renderD*"))[:8]:
        item = {"render_node": render.name, "scope": "whole device, including other processes"}
        for name in ("mem_info_vram_total", "mem_info_vram_used", "mem_info_vis_vram_total", "mem_info_gtt_total", "mem_info_gtt_used"):
            try:
                item[name + "_bytes"] = int((render / "device" / name).read_text())
            except (OSError, ValueError):
                pass
        if len(item) > 2:
            result["gpu_memory"].append(item)
    return result


def collect(config_path, include_logs=False, include_vulkan=False):
    config, secrets = {}, []
    result = {"schema_version": 1, "tool_version": "0.1.0", "created_utc": utc(),
              "privacy": {"audio_included": False, "raw_config_included": False, "environment_included": False,
                          "logs_included": bool(include_logs), "structured_backend_urls_included": False},
              "facts": host_facts(), "services": {}, "runtime_provenance": {}, "commands": {}}
    try:
        config = read_json(config_path)
        secrets = [config.get("access_token")]
        result["configuration"] = safe_config(config)
    except (OSError, ValueError) as exc:
        result["configuration"] = {"readable": False, "error_type": type(exc).__name__}
    for unit in UNITS:
        result["services"][unit] = bounded_command(["systemctl", "show", unit, "--no-pager",
            "--property=LoadState,ActiveState,SubState,MainPID,NRestarts,ExecMainStatus"], secrets=secrets)
    result["commands"]["package_versions"] = bounded_command(["dpkg-query", "-W", "-f=${Package}\t${Version}\n",
        "python3", "ffmpeg", "mesa-vulkan-drivers", "vulkan-tools", "libvulkan1", "caddy"], secrets=secrets)
    result["commands"]["cpu"] = bounded_command(["lscpu", "--json"], secrets=secrets)
    # ss -p shows executable names/PIDs, not process command-line arguments. Limit to owned application ports.
    sockets = bounded_command(["ss", "-H", "-lntp", "sport = :8765 or sport = :8080 or sport = :8081 or sport = :8443"], secrets=secrets)
    sockets["output"] = re.sub(r"(?m)(\S+):(?:8765|8080|8081|8443)(?=\s)", "[address-redacted]:port", sockets["output"])
    result["commands"]["application_socket_owners"] = sockets
    result["application"] = local_app(config)
    for name in ("tts-runtime.json", "stt-runtime.json"):
        try:
            result["runtime_provenance"][name] = safe_runtime(read_json(config_path.parent / name))
        except (OSError, ValueError) as exc:
            result["runtime_provenance"][name] = {"status": "unavailable", "error_type": type(exc).__name__}
    current = Path("/opt/voicechat/current")
    try:
        reference = current.resolve(strict=True).name
        result["installed_release"] = reference if re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", reference) else "unrecognized"
        manifest = current / "MANIFEST.sha256"
        with manifest.open("rb") as stream:
            contents = stream.read(1024 * 1024 + 1)
        if len(contents) <= 1024 * 1024:
            result["source_manifest_sha256"] = hashlib.sha256(contents).hexdigest()
    except OSError:
        result["installed_release"] = "unavailable"
    if include_vulkan:
        command = ["vulkaninfo", "--summary"]
        if os.geteuid() == 0:
            try:
                pwd.getpwnam("voice")
                command = ["runuser", "-u", "voice", "--", *command]
            except KeyError:
                result["vulkan"] = {"status": "voice_user_missing"}
                command = None
        if command:
            # Use a readable working directory instead of inheriting /root into runuser.
            previous = Path.cwd()
            try:
                os.chdir("/tmp")
                result["vulkan"] = bounded_command(command, timeout=20, secrets=secrets)
            finally:
                os.chdir(previous)
    else:
        result["vulkan"] = {"status": "not_requested"}
    if include_logs:
        result["privacy"]["log_warning"] = "Pattern redaction cannot reliably identify spoken text, user names or every credential; review before sharing."
        result["logs"] = {unit: bounded_command(["journalctl", "-u", unit, "--no-pager", "--output=cat", "-n", "200"],
                                               timeout=15, limit=64 * 1024, secrets=secrets) for unit in UNITS}
    missing = ["fresh_model_hash_validation", "tts_benchmark", "browser_microphone_and_playback", "end_to_end_audible_latency", "human_listening_ratings"]
    if not include_vulkan:
        missing.append("vulkan_enumeration")
    if result["application"].get("status") != "ok":
        missing.append("application_liveness")
    if not result["configuration"].get("readable"):
        missing.append("configuration_readability")
    result["completeness"] = {"acceptance_status": "NOT_EVALUATED", "missing_evidence": missing,
        "note": "A readable diagnostic bundle or healthy web process is not proof of working voice conversation or perceptual quality."}
    return result


def write_bundle(report, directory):
    directory = Path(directory).absolute()
    if directory.is_symlink():
        raise ValueError("Output directory must not be a symlink")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = "voicechat-diagnostics-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:12]
    body = (json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    manifest = {"schema_version": 1, "files": [{"path": "report.json", "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}],
                "audio_included": False, "raw_configuration_included": False}
    with tempfile.TemporaryDirectory(prefix=".voicechat-diag-", dir=directory) as temporary:
        temporary = Path(temporary)
        report_path = temporary / "report.json"
        report_path.write_bytes(body)
        archive_path = temporary / "diagnostics.zip"
        with zipfile.ZipFile(archive_path, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("report.json", body)
            archive.writestr("bundle-manifest.json", json.dumps(manifest, indent=2) + "\n")
        final_json, final_zip = directory / (name + ".json"), directory / (name + ".zip")
        os.chmod(report_path, 0o600)
        os.chmod(archive_path, 0o600)
        os.replace(report_path, final_json)
        os.replace(archive_path, final_zip)
    return {"report": str(final_json), "archive": str(final_zip), "archive_sha256": hashlib.sha256(final_zip.read_bytes()).hexdigest(),
            "acceptance_status": "NOT_EVALUATED"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("/etc/voicechat/config.json"))
    parser.add_argument("--output-dir", type=Path, default=Path("/var/lib/voicechat/diagnostics"))
    parser.add_argument("--include-logs", action="store_true", help="Include bounded own-service journals; review text for privacy before sharing")
    parser.add_argument("--include-vulkan", action="store_true", help="Read Vulkan enumeration, as voice when running as root")
    args = parser.parse_args(argv)
    if args.include_logs:
        print("NOTICE: optional service logs may contain private text even after pattern redaction.", file=os.sys.stderr)
    try:
        report = collect(args.config, args.include_logs, args.include_vulkan)
        print(json.dumps(write_bundle(report, args.output_dir), indent=2))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "collection_failed", "error_type": type(exc).__name__}), file=os.sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
