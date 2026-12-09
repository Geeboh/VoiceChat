#!/usr/bin/env python3
"""Read-only system/GPU inventory; writes a bounded diagnostic report and ZIP.

No packages, drivers, permissions, services, or container settings are changed.
Run as the same account that will run inference. Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import errno
import grp
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
import zipfile

VERSION = "0.2.0"
MAX_CAPTURE = 256_000
CGROUP_FIELDS = (
    "cpu.max", "cpu.weight", "cpuset.cpus", "cpuset.cpus.effective",
    "memory.max", "memory.high", "memory.current", "memory.peak",
    "memory.swap.max", "memory.swap.current", "memory.events",
    "pids.max", "pids.current",
)


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


def read_text(path: str | Path, limit: int = 65536) -> str | None:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as stream:
            return stream.read(limit).strip()
    except (OSError, ValueError):
        return None


def parse_os_release() -> dict[str, str]:
    result = {}
    for line in (read_text("/etc/os-release") or "").splitlines():
        if "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            if key in {"ID", "VERSION_ID", "PRETTY_NAME", "VERSION_CODENAME", "ID_LIKE"}:
                result[key] = value.strip('"')
    return result


def numeric(text: str | None) -> int | None:
    try:
        return int(text) if text is not None else None
    except ValueError:
        return None


def unescape_mount(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), value)


def cgroup_inventory() -> dict:
    membership = read_text("/proc/self/cgroup")
    mountinfo = read_text("/proc/self/mountinfo", 1_048_576) or ""
    cg2_path = next((line.split(":", 2)[2] for line in (membership or "").splitlines()
                     if line.startswith("0::")), None)
    mounts = []
    for line in mountinfo.splitlines():
        if " - " not in line:
            continue
        before, after = line.split(" - ", 1)
        fields, filesystem = before.split(), after.split()[0]
        if filesystem not in {"cgroup", "cgroup2"} or len(fields) < 5:
            continue
        root, target = unescape_mount(fields[3]), unescape_mount(fields[4])
        entry = {"filesystem": filesystem, "root": root, "mountpoint": target, "levels": []}
        candidates: list[tuple[str, str]] = [(target, "mounted_root")]
        if filesystem == "cgroup2" and cg2_path is not None:
            if root == "/":
                candidates.insert(0, (str(Path(target) / cg2_path.lstrip("/")), "membership_path"))
            elif cg2_path == root or cg2_path.startswith(root.rstrip("/") + "/"):
                relative = cg2_path[len(root):].lstrip("/")
                candidates.insert(0, (str(Path(target) / relative), "membership_relative_to_mount_root"))
            elif cg2_path == "/":
                entry["namespace_note"] = "Membership is the namespace root; mounted-root values are reported."
            else:
                entry["namespace_note"] = "Membership/mount-root mapping is ambiguous; mounted-root values only."
        seen = set()
        boundary = Path(target)
        for candidate, origin in candidates:
            location = Path(candidate)
            if not location.is_relative_to(boundary):
                continue
            for _ in range(32):
                label = str(location)
                if label not in seen and location.is_dir():
                    seen.add(label)
                    values = {field: text for field in CGROUP_FIELDS
                              if (text := read_text(location / field, 8192)) is not None}
                    if values:
                        entry["levels"].append({"path": label, "origin": origin, "values": values})
                if location == boundary:
                    break
                location = location.parent
                if not location.is_relative_to(boundary):
                    break
                origin = "visible_ancestor"
        mounts.append(entry)
    return {
        "membership": membership,
        "mounts": mounts,
        "interpretation": (
            "These are visible cgroup levels, not a guarantee of total usable host resources. "
            "Ancestors outside this namespace and a future service's own cgroup may impose tighter limits. "
            "Cross-check the Proxmox configuration in host-provenance.json. 'max' means no limit at that level."
        ),
    }


def render_node_info(node: Path, expected_pci: str) -> dict:
    result = {"path": str(node)}
    try:
        info = node.stat()
        result.update({
            "character_device": stat.S_ISCHR(info.st_mode),
            "mode": oct(stat.S_IMODE(info.st_mode)),
            "uid": info.st_uid, "gid": info.st_gid,
            "major": os.major(info.st_rdev), "minor": os.minor(info.st_rdev),
        })
        try:
            result["group"] = grp.getgrgid(info.st_gid).gr_name
        except KeyError:
            result["group"] = None
        link = Path("/sys/class/drm") / node.name / "device"
        if link.exists():
            result["pci_device"] = link.resolve().name
            result["matches_requested_pci"] = result["pci_device"] == expected_pci
        else:
            result["pci_device"] = None
            result["matches_requested_pci"] = None
        if not result["character_device"]:
            result["open_read_write"] = False
            result["open_error"] = "Not a character device; open skipped."
        else:
            try:
                fd = os.open(node, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
                os.close(fd)
                result["open_read_write"] = True
            except OSError as exc:
                result["open_read_write"] = False
                result["open_error"] = {"errno": exc.errno, "message": exc.strerror}
    except OSError as exc:
        result["error"] = str(exc)
    return result


def gpu_inventory(pci: str, host: dict | None) -> dict:
    base = Path("/sys/bus/pci/devices") / pci
    result: dict = {"requested_pci": pci, "sysfs_present": base.is_dir(), "attributes": {}}
    for field in ("vendor", "device", "subsystem_vendor", "subsystem_device", "revision",
                  "mem_info_vram_total", "mem_info_vram_used", "mem_info_gtt_total",
                  "mem_info_gtt_used", "gpu_busy_percent", "mem_busy_percent"):
        value = read_text(base / field, 4096)
        if value is not None:
            result["attributes"][field] = numeric(value) if field.startswith("mem_info_") or field.endswith("percent") else value
    driver = base / "driver"
    result["driver"] = driver.resolve().name if driver.exists() else None
    discovered = sorted((base / "drm").glob("renderD*")) if (base / "drm").is_dir() else []
    result["pci_render_nodes"] = [str(Path("/dev/dri") / item.name) for item in discovered]
    result["render_nodes"] = [render_node_info(item, pci) for item in sorted(Path("/dev/dri").glob("renderD*"))]
    result["note"] = "VRAM fields are bytes; missing fields mean unavailable evidence. GTT is not dedicated VRAM."
    return result


class Collector:
    def __init__(self, directory: Path):
        self.directory = directory
        self.raw = directory / "raw"
        self.raw.mkdir(mode=0o700)
        self.records = []
        self.events = directory / "events.jsonl"

    def log(self, event: str, **values):
        with self.events.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"time_utc": utc_now(), "event": event, **values}) + "\n")

    def command(self, name: str, arguments: list[str], timeout: float = 20.0, env: dict | None = None) -> dict:
        record = {"name": name, "arguments": arguments, "started_utc": utc_now()}
        started = time.monotonic()
        if shutil.which(arguments[0]) is None:
            record.update({"status": "missing", "returncode": None, "stdout": "", "stderr": "Executable is not installed."})
        else:
            try:
                run = subprocess.run(arguments, capture_output=True, timeout=timeout, env=env, check=False)
                stdout, stderr = run.stdout, run.stderr
                record.update({"status": "ok" if run.returncode == 0 else "error", "returncode": run.returncode,
                               "stdout": stdout[:MAX_CAPTURE].decode("utf-8", "replace"),
                               "stderr": stderr[:MAX_CAPTURE].decode("utf-8", "replace"),
                               "output_truncated": len(stdout) > MAX_CAPTURE or len(stderr) > MAX_CAPTURE})
            except subprocess.TimeoutExpired as exc:
                record.update({"status": "timeout", "returncode": None,
                               "stdout": (exc.stdout or b"")[:MAX_CAPTURE].decode("utf-8", "replace"),
                               "stderr": (exc.stderr or b"")[:MAX_CAPTURE].decode("utf-8", "replace")})
            except OSError as exc:
                record.update({"status": "error", "returncode": None, "stdout": "", "stderr": str(exc)})
        record["duration_seconds"] = round(time.monotonic() - started, 4)
        for channel in ("stdout", "stderr"):
            path = self.raw / f"{name}.{channel}.txt"
            path.write_text(record[channel], encoding="utf-8")
            record[f"{channel}_file"] = str(path.relative_to(self.directory))
        self.records.append(record)
        self.log("command", **{key: value for key, value in record.items() if key not in {"stdout", "stderr"}})
        return record


def cpu_inventory() -> dict:
    first = (read_text("/proc/cpuinfo", 1_048_576) or "").split("\n\n", 1)[0]
    fields = {}
    for line in first.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip()
    flags = set(fields.get("flags", fields.get("Features", "")).split())
    checked = ("sse4_1", "sse4_2", "avx", "avx2", "fma", "f16c", "avx512f")
    try:
        affinity = sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        affinity = None
    return {"model": fields.get("model name", fields.get("Processor")),
            "logical_cpus_reported": os.cpu_count(), "affinity_cpus": affinity,
            "selected_features": {name: name in flags for name in checked},
            "note": "CPU features describe this environment; AVX2 is not a universal pass/fail requirement."}


def filesystem_inventory(path: Path) -> dict:
    probe = path.resolve()
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    result = {"intended_path": str(path), "existing_ancestor": str(probe)}
    try:
        usage = shutil.disk_usage(probe)
        result.update({"total_bytes": usage.total, "used_bytes": usage.used, "free_bytes": usage.free})
    except OSError as exc:
        result["error"] = str(exc)
    return result


def shared_storage_inventory(model_dir: Path) -> dict:
    """Observe permissions and namespace mappings without writing model storage."""
    result = {"mountpoint": "/opt/models", "intended_model_directory": str(model_dir),
              "uid_map": read_text("/proc/self/uid_map"), "gid_map": read_text("/proc/self/gid_map")}
    mapped_host_gid = None
    for line in (result["gid_map"] or "").splitlines():
        try:
            guest_start, host_start, count = map(int, line.split())
            if guest_start <= 1000 < guest_start + count:
                mapped_host_gid = host_start + 1000 - guest_start
        except ValueError:
            continue
    result["guest_gid_1000_maps_to"] = mapped_host_gid
    result["host_data_passthrough_observed"] = mapped_host_gid == 1000
    result["process_has_gid_1000"] = 1000 in set(os.getgroups()) | {os.getgid(), os.getegid()}
    try:
        group = grp.getgrnam("host-data")
        result["host_data_group_gid"] = group.gr_gid
    except KeyError:
        result["host_data_group_gid"] = None
    for line in (read_text("/proc/self/mountinfo", 1_048_576) or "").splitlines():
        if " - " not in line:
            continue
        left, right = line.split(" - ", 1)
        fields, filesystem = left.split(), right.split()
        if len(fields) >= 6 and unescape_mount(fields[4]) == "/opt/models":
            result["mounted"] = True
            result["mount"] = {"root": unescape_mount(fields[3]), "options": fields[5],
                               "filesystem": filesystem[0], "source": unescape_mount(filesystem[1])}
            break
    result.setdefault("mounted", False)
    result["paths"] = []
    for path in (Path("/opt/models"), model_dir, Path("/opt/models/voice-chat/audio"), Path("/opt/models/voice-chat/exports")):
        entry = {"path": str(path), "exists": path.is_dir()}
        try:
            details = path.stat()
            entry.update({"uid": details.st_uid, "gid": details.st_gid, "mode": oct(stat.S_IMODE(details.st_mode)),
                          "read_access": os.access(path, os.R_OK), "write_access": os.access(path, os.W_OK),
                          "search_access": os.access(path, os.X_OK)})
        except OSError as exc:
            entry["error"] = str(exc)
        result["paths"].append(entry)
    result["note"] = (
        "This collector performs no writes in /opt/models. The storage bootstrap separately tests creation, "
        "read, rename and removal of its own temporary file as voice; see storage-provenance.json. "
        "A configured acl=1 flag is not substituted for an actual access test."
    )
    return result


def load_host_manifest(path: Path | None) -> tuple[dict | None, str | None]:
    if path is None:
        return None, None
    try:
        if path.stat().st_size > 1_048_576:
            return None, "Host manifest exceeds 1 MiB."
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None, "Host manifest must be a JSON object."
        return data, None
    except (OSError, ValueError) as exc:
        return None, str(exc)


def describe_checks(gpu: dict, vulkan: dict, uid: int) -> list[dict]:
    checks = []
    driver = gpu.get("driver")
    checks.append({"name": "host_kernel_driver", "status": "pass" if driver == "amdgpu" else "unknown" if driver is None else "fail",
                   "detail": driver or "Driver symlink not visible in this namespace; check the host manifest."})
    nodes = gpu["render_nodes"]
    matches = [node for node in nodes if node.get("matches_requested_pci")]
    checks.append({"name": "render_node_identity", "status": "pass" if matches else "unknown" if nodes else "fail",
                   "detail": "Requested PCI render device is mapped." if matches else "No positively matched mapped render device; use host evidence to resolve."})
    checks.append({"name": "render_node_service_user_access", "status": "pass" if any(n.get("open_read_write") for n in matches) and uid != 0 else "unknown" if uid == 0 or not matches else "fail",
                   "detail": "Run as the eventual service user. Root success alone does not establish service-user access." if uid == 0 else "O_RDWR open tested without submitting GPU work."})
    output = vulkan.get("stdout", "")
    names = re.findall(r"deviceName\s*=\s*(.+)", output)
    drivers = re.findall(r"driverName\s*=\s*(.+)", output)
    amd = any(re.search(r"AMD|Radeon|NAVI|RADV", name, re.I) for name in names + drivers)
    checks.append({"name": "vulkan_amd_enumeration", "status": "pass" if vulkan.get("status") == "ok" and amd else "unknown" if vulkan.get("status") in {"missing", "skipped"} else "fail",
                   "detail": {"device_names": names, "driver_names": drivers, "command_status": vulkan.get("status"),
                              "note": "Enumeration is a prerequisite. It does not prove Qwen inference, throughput, or which Vulkan device the runtime selects."}})
    checks.append({"name": "tts_inference", "status": "not_tested", "detail": "Run the targeted Qwen build and speech probe after reviewing this report."})
    return checks


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=("lxc", "host"), default="lxc")
    parser.add_argument("--gpu-pci", default="0000:83:00.0")
    parser.add_argument("--output-dir", type=Path, default=Path("./voice-preflight-reports"))
    parser.add_argument("--host-manifest", type=Path)
    parser.add_argument("--model-dir", type=Path, default=Path("/opt/models/voice-chat/tts/qwen3-tts"))
    parser.add_argument("--storage-manifest", type=Path, default=Path("/etc/voice-preflight/storage-provenance.json"))
    parser.add_argument("--skip-vulkan", action="store_true")
    parser.add_argument("--strict", action="store_true", help="Return 2 when a prerequisite check fails or remains unknown.")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]", args.gpu_pci):
        parser.error("--gpu-pci must use the domain:bus:device.function form, e.g. 0000:83:00.0")
    args.gpu_pci = args.gpu_pci.lower()
    os.umask(0o077)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    directory = (args.output_dir / f"voice-preflight-{stamp}-{uuid.uuid4().hex[:6]}").resolve()
    directory.mkdir(mode=0o700)
    collector = Collector(directory)
    collector.log("start", version=VERSION, role=args.role)
    host, host_error = load_host_manifest(args.host_manifest)
    if host is not None:
        (directory / "host-provenance.json").write_text(json.dumps(host, indent=2) + "\n", encoding="utf-8")
    storage_manifest, storage_manifest_error = load_host_manifest(args.storage_manifest)
    if storage_manifest is not None:
        (directory / "storage-provenance.json").write_text(json.dumps(storage_manifest, indent=2) + "\n", encoding="utf-8")
    identity = {"uid": os.getuid(), "effective_uid": os.geteuid(), "gid": os.getgid(), "groups": os.getgroups()}
    try:
        identity["user"] = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        identity["user"] = None
    collector.command("identity", ["id"])
    collector.command("storage_group", ["getent", "group", "host-data", "render"])
    collector.command("models_mount", ["findmnt", "-rn", "--mountpoint", "/opt/models", "-o", "TARGET,SOURCE,FSTYPE,OPTIONS"])
    collector.command("libc", ["getconf", "GNU_LIBC_VERSION"])
    collector.command("cpu", ["lscpu", "--json"])
    collector.command("pci", ["lspci", "-nnk", "-s", args.gpu_pci])
    collector.command("memory", ["free", "-b"])
    collector.command("cgroup_mounts", ["findmnt", "-rn", "-t", "cgroup,cgroup2", "-o", "TARGET,ROOT"])
    collector.command("packages", ["dpkg-query", "-W", "-f=${binary:Package}\t${Version}\n", "libc6", "libstdc++6", "mesa-vulkan-drivers", "libvulkan1", "vulkan-tools", "cmake", "glslc", "spirv-headers"])
    gpu = gpu_inventory(args.gpu_pci, host)
    if args.skip_vulkan:
        vulkan = {"status": "skipped", "stdout": "", "stderr": "Skipped by request."}
    else:
        runtime = directory / "xdg-runtime"
        runtime.mkdir(mode=0o700)
        vk_env = dict(os.environ)
        vk_env["XDG_RUNTIME_DIR"] = str(runtime)
        vk_env.pop("DISPLAY", None)
        vk_env.pop("WAYLAND_DISPLAY", None)
        vulkan = collector.command("vulkan", ["vulkaninfo", "--summary"], timeout=45, env=vk_env)
        runtime.rmdir() if runtime.exists() and not any(runtime.iterdir()) else None
    checks = describe_checks(gpu, vulkan, os.geteuid())
    shared_storage = shared_storage_inventory(args.model_dir)
    checks.append({"name": "shared_models_mount", "status": "pass" if shared_storage["mounted"] else "fail",
                   "detail": "A distinct mount at /opt/models was observed." if shared_storage["mounted"] else "The required /opt/models mount was not observed."})
    group_ok = (shared_storage["host_data_passthrough_observed"] and shared_storage["process_has_gid_1000"]
                and shared_storage["host_data_group_gid"] == 1000)
    checks.append({"name": "host_data_group_access", "status": "pass" if group_ok and os.geteuid() != 0 else "unknown" if os.geteuid() == 0 else "fail",
                   "detail": {"mapped_host_gid": shared_storage["guest_gid_1000_maps_to"],
                              "member": shared_storage["process_has_gid_1000"], "group_gid": shared_storage["host_data_group_gid"]}})
    prerequisite = [c for c in checks if c["name"] != "tts_inference"]
    ready = all(c["status"] == "pass" for c in prerequisite)
    report = {
        "schema_version": 1, "tool_version": VERSION, "created_utc": utc_now(), "role": args.role,
        "scope": "Read-only environment and device checks; no inference or browser conversation benchmark.",
        "status": "prerequisites_observed" if ready else "needs_review",
        "identity": identity,
        "system": {"os_release": parse_os_release(), "architecture": platform.machine(), "kernel": platform.release()},
        "cpu": cpu_inventory(), "cgroups": cgroup_inventory(), "gpu": gpu,
        "model_storage": filesystem_inventory(args.model_dir), "shared_storage": shared_storage,
        "storage_manifest_included": storage_manifest is not None, "storage_manifest_error": storage_manifest_error,
        "host_manifest_included": host is not None, "host_manifest_error": host_error,
        "vulkan_environment_overrides": {key: os.environ[key] for key in ("VK_DRIVER_FILES", "VK_ICD_FILENAMES", "MESA_VK_DEVICE_SELECT", "DRI_PRIME") if key in os.environ},
        "checks": checks,
        "commands": [{k: v for k, v in rec.items() if k not in {"stdout", "stderr"}} for rec in collector.records],
    }
    collector.log("complete", status=report["status"])
    (directory / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    summary = ["VOICE LXC PREFLIGHT", f"Tool: {VERSION}", f"UTC: {report['created_utc']}",
               f"Status: {report['status']}", f"User: {identity['user']} (uid {identity['effective_uid']})",
               f"OS: {report['system']['os_release'].get('PRETTY_NAME', 'unknown')}",
               f"CPU: {report['cpu']['model']}", f"GPU PCI: {args.gpu_pci}",
               f"Kernel driver: {gpu['driver'] or 'not visible'}"]
    vram = gpu["attributes"].get("mem_info_vram_total")
    summary.append(f"VRAM: {vram / 1024**3:.2f} GiB" if isinstance(vram, int) else "VRAM: not visible; inspect host provenance")
    summary.extend(["", "Checks:"] + [f"  {c['status'].upper()}: {c['name']} — {json.dumps(c['detail'], ensure_ascii=False)}" for c in checks])
    summary.extend(["", "Resource interpretation:", report["cgroups"]["interpretation"],
                    "", "Commands with missing tools or errors (some are expected before the optional build step):"])
    summary.extend(f"  {r['name']}: {r['status']} (see {r['stderr_file']})" for r in collector.records if r["status"] != "ok")
    summary.extend(["", "No packages, drivers, permissions, services, or container configuration were changed.",
                    "The GPU device was opened/closed and Vulkan devices were enumerated; no model was loaded.",
                    "Reports contain selected hardware/OS information, user/group IDs, device paths and supplied host provenance.",
                    "Environment dumps, credentials, shell histories, unrelated logs, and audio are not collected."])
    (directory / "report.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
    inventory = []
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            inventory.append({"path": str(path.relative_to(directory)), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    (directory / "manifest.json").write_text(json.dumps({"files": inventory}, indent=2) + "\n", encoding="utf-8")
    archive = directory.with_suffix(".zip")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                bundle.write(path, arcname=f"{directory.name}/{path.relative_to(directory)}")
    print("\n".join(summary[:10]))
    print(f"REPORT_DIR={directory}")
    print(f"REPORT_ZIP={archive}")
    return 2 if args.strict and not ready else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        print(f"Preflight could not finish: {exc}", file=sys.stderr)
        raise SystemExit(1)
