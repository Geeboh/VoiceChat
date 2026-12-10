#!/usr/bin/env python3
"""Create an unprivileged Ubuntu voice guest; preview by default.

Never destroys an existing CT. --resume accepts only this tool's saved identity.
An explicit public key enables the separately authorized OMP GPU-test handoff.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import fcntl
import grp
import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import uuid

IDMAP = ["lxc.idmap: u 0 100000 65536", "lxc.idmap: g 0 100000 1000",
         "lxc.idmap: g 1000 1000 1", "lxc.idmap: g 1001 101001 64535"]
STATE_DIR = Path("/var/lib/voicechat-provision")
TEMPLATE_NAME = re.compile(r"ubuntu-24\.04-standard_24\.04-[0-9][A-Za-z0-9.+~-]*_amd64\.tar\.(?:zst|gz|xz)")
EARLY_STAGES = ["template", "create", "shared-group-and-mount", "managed-render-device",
                "guest-network-and-python"]
LEGACY_CREATE_REVISION = "b6ee04a4cf2e4b84de67b45abeab62e5c178a38d"
LEGACY_CREATE_MANIFEST = "636b0dc1020caa69c6890231a1f61d1437302b103acb284d7f2bc59c2a0b60da"


def command(args, *, capture=False, timeout=300, check=True):
    # Proxmox's extraction runs as mapped root. A private umask here can make
    # /var/lib/lxc/<id>/rootfs inaccessible. Scope 022 to each child only.
    result = subprocess.run(list(map(str, args)), capture_output=capture, text=True,
                            check=check, timeout=timeout, preexec_fn=lambda: os.umask(0o022))
    return result.stdout.strip() if capture else result


def validate_proxy(value):
    if value is None:
        return None
    u = urllib.parse.urlsplit(value)
    if u.scheme != "http" or not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ("", "/"):
        raise ValueError("APT proxy must be an http://host:port origin without credentials")
    if not 1 <= (u.port or 80) <= 65535 or any(c in value for c in '\r\n"\\'):
        raise ValueError("Invalid APT proxy")
    return value.rstrip("/")


def mapped_grant(text, start, count):
    for line in text.splitlines():
        fields = line.split(":")
        if len(fields) == 3 and fields[0] == "root":
            try:
                low, size = int(fields[1]), int(fields[2])
                if low <= start and low + size >= start + count:
                    return True
            except ValueError:
                pass
    return False


def validate_idmap(text):
    found = [line.strip() for line in text.splitlines() if line.startswith("lxc.idmap:")]
    if found and found != IDMAP:
        raise ValueError("Existing ID mapping differs; it was not changed")
    return bool(found)


def private_text_write(path, content):
    if path.is_symlink():
        raise RuntimeError("Provision state cannot be a symlink")
    fd, name = tempfile.mkstemp(prefix=".state-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def state_write(path, state):
    private_text_write(path, json.dumps(state, indent=2) + "\n")


def private_record_bytes(path, limit=4 * 1024 * 1024):
    """Read bounded local state without following links or trusting public files."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_size > limit):
            raise RuntimeError("Provision history must be a bounded private regular file owned by the invoking account")
        data = source.read(limit + 1)
    if len(data) > limit:
        raise RuntimeError("Provision history exceeds its size limit")
    return data


def provision_events(path, state):
    if not path.exists() and not path.is_symlink():
        return []
    records = []
    for line in private_record_bytes(path).decode("utf-8").splitlines():
        item = json.loads(line)
        if (not isinstance(item, dict) or item.get("identity") != state["identity"]
                or type(item.get("ctid")) is not int or item["ctid"] != state["plan"]["ctid"]):
            raise RuntimeError("Provision history contains another identity or invalid event")
        records.append(item)
    return records


def backup_state_record(path, reason):
    """Keep the exact previous bytes before any deliberate checkpoint repair."""
    data = private_record_bytes(path, 1024 * 1024)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = path.with_name(f"{path.stem}-before-{reason}-{stamp}-{uuid.uuid4().hex[:8]}.json")
    fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
    return backup


def select_official_template(catalogue):
    """Accept old and current pveam columns, never a similarly named cached file."""
    choices = set()
    rejected = []
    for line in catalogue.splitlines():
        columns = line.split()
        if not columns or columns[0] != "system":
            continue
        archives = [value for value in columns[1:] if re.fullmatch(r"[^/\s]+\.tar\.(?:zst|gz|xz)", value)]
        if len(archives) != 1:
            if any("ubuntu-24.04" in value for value in columns):
                rejected.append("ambiguous Ubuntu 24.04 catalogue row")
            continue
        name = archives[0]
        if not TEMPLATE_NAME.fullmatch(name):
            if name.startswith("ubuntu-"):
                rejected.append(name)
            continue
        other_columns = [value for value in columns[1:] if value != name]
        if other_columns not in ([], ["amd64"]):
            rejected.append(name + " (unexpected architecture/columns)")
            continue
        choices.add(name)
    if not choices:
        detail = "; ".join(rejected[:12]) or "no matching system catalogue rows"
        raise RuntimeError("No official Ubuntu 24.04 amd64 template in the catalogue: " + detail)
    selected = max(choices, key=lambda value: (tuple(map(int, re.findall(r"\d+", value))), value))
    return selected, {"eligible": sorted(choices), "rejected": rejected[:32]}


def cached_templates(listing, storage):
    prefix = storage + ":vztmpl/"
    return {value[len(prefix):] for line in listing.splitlines() for value in line.split()
            if value.startswith(prefix) and TEMPLATE_NAME.fullmatch(value[len(prefix):])}


def prepare_template(args, state, state_path, event_path):
    command(["pveam", "update"])
    catalogue = command(["pveam", "available", "--section", "system"], capture=True)
    selected, evidence = select_official_template(catalogue)
    listing = command(["pveam", "list", args.template_storage], capture=True)
    evidence.update(selected=selected, cached=selected in cached_templates(listing, args.template_storage))
    state["template"] = selected
    state["template_selection"] = evidence
    state_write(state_path, state)
    log_event(event_path, state, "template_selected", **evidence)
    print(f"Official template: {selected}; cached={'yes' if evidence['cached'] else 'no'}. "
          "Proxmox will verify its checksum before reuse/download.", flush=True)
    # pveam download validates an existing official file's checksum and reuses it;
    # skipping this call merely because a cache path exists would lose that check.
    command(["pveam", "download", args.template_storage, selected], timeout=1800)
    log_event(event_path, state, "template_verified", selected=selected, status="completed")


def load_gpu_test_helper():
    """Read the bundled helper explicitly; callers importing this module need no sys.path change."""
    path = Path(__file__).resolve().with_name("gpu_test_guest.py")
    spec = importlib.util.spec_from_file_location("voicechat_gpu_test_guest", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("The bundled GPU test helper is unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def ssh_request(key_path, username):
    """Validate explicit client key input before source or Proxmox operations."""
    if key_path is None:
        if username is not None:
            raise ValueError("--ssh-user requires an explicit --ssh-public-key")
        return None
    helper = load_gpu_test_helper()
    username = helper.validate_ssh_user(username or "omp")
    keys = helper.load_public_key_file(key_path)
    return {"user": username, "authorized_keys": keys["authorized_keys"],
            "public_key_sha256": keys["sha256"],
            "client_key_fingerprints": keys["fingerprints"],
            "guest_sudo": "passwordless-root-in-guest"}


def read_root_private_file(path, limit=16384):
    """Read a host receipt/export only through root-controlled, non-linked parents."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts or path.resolve() != path:
        raise ValueError("Client receipt/export path must be absolute and contain no symlinks")
    for parent in path.parents:
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("Client receipt/export parents must be root-owned and not writable by other accounts")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077 or info.st_size > limit:
            raise ValueError("Client receipt/export must be a bounded private root-owned regular file")
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Client receipt/export exceeds its size limit")
    return data


def unique_json_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("Client receipt has duplicate fields")
        result[name] = value
    return result


def validate_ssh_client_receipt(receipt, request, ctid, key_path):
    expected_fields = {"schema_version", "client_ctid", "client_user", "target_ctid", "private_key_path",
                       "public_key_sha256", "client_key_fingerprints", "public_key_path"}
    if not isinstance(receipt, dict) or set(receipt) != expected_fields:
        raise ValueError("Client receipt has unexpected or missing fields")
    if not isinstance(request, dict) or not {"public_key_sha256", "client_key_fingerprints"}.issubset(request):
        raise ValueError("Client receipt requires an authorized SSH key plan")
    for name in ("schema_version", "client_ctid", "target_ctid"):
        if type(receipt[name]) is not int:
            raise ValueError("Client receipt numeric identities must be integers")
    for name in ("client_user", "private_key_path", "public_key_sha256", "public_key_path"):
        if type(receipt[name]) is not str:
            raise ValueError("Client receipt paths and identities must be strings")
    if receipt["schema_version"] != 1 or receipt["target_ctid"] != ctid:
        raise ValueError("Client receipt version or target CT differs from this request")
    if not 100 <= receipt["client_ctid"] <= 999999999 or receipt["client_ctid"] == ctid:
        raise ValueError("Client receipt requires a distinct valid source CT")
    if receipt["client_user"] != "root":
        raise ValueError("Managed OMP client receipt supports only the root client account")
    expected_private = f"/root/.ssh/voicechat/ct-{ctid}/id_ed25519"
    if receipt["private_key_path"] != expected_private:
        raise ValueError("Client receipt private-key path differs from the managed target-specific path")
    public = Path(receipt["public_key_path"])
    if (not public.is_absolute() or ".." in public.parts or str(public) != receipt["public_key_path"]
            or public != Path(key_path) or any(ord(character) < 32 or ord(character) == 127 for character in str(public))):
        raise ValueError("Client receipt public-key source differs from the explicit key file")
    if (not re.fullmatch(r"[0-9a-f]{64}", receipt["public_key_sha256"])
            or receipt["public_key_sha256"] != request["public_key_sha256"]):
        raise ValueError("Client receipt key digest differs from the authorized SSH key")
    fingerprints = receipt["client_key_fingerprints"]
    if (type(fingerprints) is not list or not 1 <= len(fingerprints) <= 32
            or any(type(value) is not str or not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", value) for value in fingerprints)
            or fingerprints != request["client_key_fingerprints"]):
        raise ValueError("Client receipt fingerprints differ from the authorized SSH key")
    return dict(receipt)


def load_ssh_client_receipt(path, request, ctid, key_path):
    if request is None or key_path is None:
        raise ValueError("--ssh-client-receipt requires --ssh-public-key")
    receipt = json.loads(read_root_private_file(path).decode("utf-8"), object_pairs_hook=unique_json_object)
    key_path = Path(key_path)
    exported = load_gpu_test_helper().parse_public_keys(read_root_private_file(key_path, 65536).decode("utf-8"))
    if exported["sha256"] != request["public_key_sha256"] or exported["fingerprints"] != request["client_key_fingerprints"]:
        raise ValueError("Client public-key export changed after initial authorization validation")
    return validate_ssh_client_receipt(receipt, request, ctid, key_path)


def remember_ssh_client(state, receipt, request):
    existing = state.get("ssh_client")
    if existing is None and receipt is None:
        return
    frozen = state["plan"].get("ssh", {})
    if not isinstance(request, dict) or frozen.get("public_key_sha256") != request.get("public_key_sha256"):
        raise ValueError("Client metadata does not match the saved SSH key plan")
    if receipt is not None:
        if not isinstance(receipt, dict):
            raise ValueError("OMP client receipt must be an object")
        validate_ssh_client_receipt(receipt, request, state["plan"]["ctid"], receipt.get("public_key_path", ""))
    if existing is not None:
        if not isinstance(existing, dict):
            raise ValueError("Saved OMP client metadata must be an object")
        validate_ssh_client_receipt(existing, request, state["plan"]["ctid"], existing.get("public_key_path", ""))
        if receipt is not None and existing != receipt:
            raise RuntimeError("Saved OMP client identity differs; it was not replaced")
    elif receipt is not None:
        state["ssh_client"] = receipt


def add_client_handoff(report, markdown, state):
    """Enrich trusted guest evidence with separately verified host client metadata."""
    receipt = state.get("ssh_client")
    if receipt is None:
        return report, markdown
    if not isinstance(receipt, dict):
        raise ValueError("Saved OMP client metadata must be an object")
    frozen = {"public_key_sha256": state["plan"]["ssh"]["public_key_sha256"],
              "client_key_fingerprints": report.get("client_key_fingerprints")}
    client = validate_ssh_client_receipt(receipt, frozen, state["plan"]["ctid"], receipt.get("public_key_path", ""))
    result = dict(report, ssh_client=client)
    private = client["private_key_path"]
    known_hosts = str(Path(private).with_name("known_hosts"))
    markdown = markdown.replace("/path/to/OMP_PRIVATE_KEY", private).replace(
        f"/path/to/voicechat-{state['plan']['ctid']}-known_hosts", known_hosts)
    lines = ["## Managed OMP client key", "",
             f"Run the client connection as `{client['client_user']}` inside CT `{client['client_ctid']}`.",
             f"The managed private key stays in that CT at `{private}`; its contents were not exported.",
             "Before connecting, OMP must create the dedicated known_hosts file from the trusted target host-key entries above.",
             f"Expected known_hosts path: `{known_hosts}`. Its creation and authenticated login remain pending.", ""]
    addresses = report.get("ipv4", [])
    if addresses:
        address = ipaddress.ip_address(addresses[0])
        if address.version != 4 or address.is_unspecified or address.is_loopback or address.is_multicast:
            raise ValueError("Target handoff contains an invalid SSH IPv4 address")
        user = state["plan"]["ssh"]["user"]
        command_line = (f"ssh -i {private} -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes "
                        f"-o UserKnownHostsFile={known_hosts} {user}@{address}")
        result["ssh_client_command"] = command_line
        lines += ["```bash", command_line, "```", ""]
    else:
        lines += ["A usable target address is still pending; no connection command is claimed ready.", ""]
    result["ssh_client_known_hosts"] = {"path": known_hosts, "status": "preparation_pending"}
    return result, markdown.rstrip() + "\n\n" + "\n".join(lines)


def log_event(path, state, event, **detail):
    record = {"utc": datetime.now(timezone.utc).isoformat(), "event": event,
              "ctid": state["plan"]["ctid"], "identity": state["identity"], **detail}
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as output:
        info = os.fstat(output.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise RuntimeError("Provision event log must be a private regular file owned by the invoking account")
        output.write(json.dumps(record, separators=(",", ":")) + "\n")
        output.flush()
        os.fsync(output.fileno())


def run_stage(name, action, state, state_path, event_path, config_path, render, *, remember=True):
    """Record stage results without trusting saved completion over current CT identity."""
    if config_path.exists():
        validate_config(config_path.read_text(), state, render)
    elif "create" in state["completed"]:
        raise RuntimeError("The provisioned CT disappeared; no automatic recreation")
    if remember and name in state["completed"]:
        log_event(event_path, state, "stage_skipped", stage=name, status="already_completed", elapsed_seconds=0.0)
        print(f"Already completed: {name}", flush=True)
        return
    state["last_stage"] = name
    state["last_status"] = "running"
    state.pop("last_error", None)
    state_write(state_path, state)
    log_event(event_path, state, "stage_started", stage=name, status="running")
    print(f"Starting stage: {name}", flush=True)
    started = time.monotonic()
    try:
        action()
    except BaseException as exc:
        elapsed = round(time.monotonic() - started, 3)
        state["last_status"] = "failed"
        state["last_error"] = type(exc).__name__
        try:
            state_write(state_path, state)
            log_event(event_path, state, "stage_failed", stage=name, status="failed",
                      elapsed_seconds=elapsed, error_type=type(exc).__name__, error=str(exc)[:1000])
        except (OSError, RuntimeError) as logging_error:
            print(f"Could not persist failure details: {logging_error}", file=sys.stderr, flush=True)
        raise
    if remember:
        state["completed"].append(name)
    state["last_status"] = "completed"
    state_write(state_path, state)
    log_event(event_path, state, "stage_completed", stage=name, status="completed",
              elapsed_seconds=round(time.monotonic() - started, 3))


def guest_ssh_profile(state, request, render):
    return {"schema_version": 1, "identity": state["identity"], "ctid": state["plan"]["ctid"],
            "source_revision": state["plan"]["source_revision"], "ssh_user": request["user"],
            "authorized_keys": request["authorized_keys"], "public_key_sha256": request["public_key_sha256"],
            "client_key_fingerprints": request["client_key_fingerprints"],
            "pci": state["plan"]["pci"], "render_node": str(render), "render_gid": state["render_gid"]}


def validate_handoff(report, state):
    if not isinstance(report, dict):
        raise RuntimeError("Guest handoff must be a JSON object")
    expected = {"schema_version": 1, "identity": state["identity"], "ctid": state["plan"]["ctid"],
                "source_revision": state["plan"]["source_revision"],
                "ssh_user": state["plan"]["ssh"]["user"],
                "public_key_sha256": state["plan"]["ssh"]["public_key_sha256"]}
    for name, value in expected.items():
        if type(report.get(name)) is not type(value) or report.get(name) != value:
            raise RuntimeError(f"Guest handoff {name} differs from this saved provisioning identity")
    if report.get("status") not in ("ready_for_omp", "failed"):
        raise RuntimeError("Guest handoff does not declare a recognized readiness status")


def pull_handoff(state):
    """Read bounded private reports from the guest without an unbounded host file transfer."""
    ctid = state["plan"]["ctid"]
    reader = ("import os,stat,sys\n"
              "fd=os.open(sys.argv[1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)\n"
              "with os.fdopen(fd,'rb') as stream:\n"
              "    info=os.fstat(stream.fileno())\n"
              "    if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode&0o077 or info.st_size>262144:\n"
              "        raise SystemExit('Invalid private root-owned handoff file')\n"
              "    body=stream.read(262145)\n"
              "if len(body)>262144: raise SystemExit('Handoff too large')\n"
              "sys.stdout.buffer.write(body)\n")
    bodies = {}
    for suffix in ("json", "md"):
        # /var/lib/voicechat is service-writable. Only the canonical root-controlled
        # /etc report can supply the SSH host-key trust anchor copied onto the host.
        body = command(["pct", "exec", ctid, "--", "python3", "-I", "-c", reader,
                        f"/etc/voicechat/gpu-test-handoff.{suffix}"], capture=True, timeout=30)
        if len(body.encode("utf-8")) > 262144:
            raise RuntimeError("Guest handoff exceeds 256 KiB")
        bodies[suffix] = body
    report = json.loads(bodies["json"])
    validate_handoff(report, state)
    report, markdown = add_client_handoff(report, bodies["md"], state)
    json_path = STATE_DIR / f"{ctid}-handoff.json"
    markdown_path = STATE_DIR / f"{ctid}-handoff.md"
    state_write(json_path, report)
    private_text_write(markdown_path, markdown + "\n")
    return json_path, markdown_path, report


def payload_files(source):
    """Archive only manifest-covered source, never arbitrary checkout leftovers."""
    manifest = source / "MANIFEST.sha256"
    if not manifest.is_file() or manifest.is_symlink():
        raise RuntimeError("Source requires a regular MANIFEST.sha256")
    files = []
    for line in manifest.read_text().splitlines():
        m = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not m:
            raise RuntimeError("Malformed source manifest")
        digest, name = m.groups()
        rel = Path(name)
        if rel.is_absolute() or ".." in rel.parts or name in files or name == "MANIFEST.sha256":
            raise RuntimeError("Unsafe source manifest path")
        file = source / rel
        if file.is_symlink() or not file.is_file() or file.resolve() != file:
            raise RuntimeError(f"Non-regular source path: {name}")
        if hashlib.sha256(file.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Source checksum mismatch: {name}")
        files.append(name)
    if not {"scripts/lifecycle.py", "bootstrap.sh", "config/config.example.json"}.issubset(files):
        raise RuntimeError("Source manifest is missing required installer files")
    return [*files, "MANIFEST.sha256"]


def fields(value):
    result = {}
    for index, item in enumerate(value.split(",")):
        key, sep, content = item.partition("=")
        if not sep:
            if index != 0:
                raise RuntimeError("Unexpected configuration option without a value")
            key, content = "_path", item
        if key in result:
            raise RuntimeError("Duplicate configuration option")
        result[key] = content
    return result


def container_config(text):
    """Decode only Proxmox's description representations; retain exact identity."""
    if re.search(r"^\[", text, re.M):
        raise RuntimeError("Snapshots or pending config require review before provisioning resumes")
    config = {}
    description_lines = []
    for line in text.splitlines():
        if line.startswith("#"):
            # PVE serializes every column-zero comment as one encoded description
            # line. Accept the aggregate, never just a matching line among others.
            description_lines.append(urllib.parse.unquote(line[1:], errors="strict"))
            continue
        if not line.strip():
            continue
        key, separator, value = line.partition(":")
        if not separator:
            raise RuntimeError("Unexpected container configuration line")
        if key == "lxc.idmap":
            continue
        if key in config:
            raise RuntimeError("Duplicate container configuration key")
        config[key] = value.strip()
    if description_lines:
        if "description" in config:
            raise RuntimeError("Conflicting container description representations")
        config["description"] = "\n".join(description_lines).rstrip("\r\n")
    elif "description" in config:
        # pct config displays encoded newlines such as the terminal %0A. Decode
        # once, then remove only the serialization's terminal line ending.
        config["description"] = urllib.parse.unquote(config["description"], errors="strict").rstrip("\r\n")
    return config


def validate_config(text, state, render):
    """Reconcile saved state against the actual CT before every subsequent write."""
    config = container_config(text)
    plan = state["plan"]
    expected = {"arch": "amd64", "ostype": "ubuntu", "unprivileged": "1",
                "hostname": f"voicechat-{plan['ctid']}", "cores": str(plan['cores']),
                "memory": str(plan['memory_mib']), "swap": "0", "onboot": "1"}
    for key, value in expected.items():
        if config.get(key) != value:
            raise RuntimeError(f"Container {key} differs from the saved plan; nothing was overwritten")
    if config.get("description") != f"VoiceChat bootstrap {state['identity']}":
        raise RuntimeError("Container identity does not match the saved provision record")
    if fields(config.get("features", "")) != {"nesting": "1", "keyctl": "1"}:
        raise RuntimeError("Container features differ from the saved plan")
    root = fields(config.get("rootfs", ""))
    volume = root.get("_path", "")
    expected_volume = rf"{re.escape(plan['storage'])}:(?:[0-9]+/)?(?:subvol|vm)-{plan['ctid']}-disk-[0-9]+(?:\.(?:raw|qcow2))?"
    if not re.fullmatch(expected_volume, volume):
        raise RuntimeError("Root disk is not the expected storage/allocation for this CT")
    size = root.get("size", "")
    match = re.fullmatch(r"([0-9.]+)([KMGT])", size)
    if not match or float(match[1]) * {"K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40}[match[2]] != plan['disk_gib'] * 2**30:
        raise RuntimeError("Root disk size differs from the saved plan")
    net = fields(config.get("net0", ""))
    mac = net.pop("hwaddr", None)
    if mac is not None and not re.fullmatch(r"[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}", mac):
        raise RuntimeError("Invalid generated network MAC address")
    if net != {"name": "eth0", "bridge": plan["bridge"], "ip": "dhcp", "type": "veth"}:
        raise RuntimeError("Network differs from the saved plan")
    for key in config:
        if ((key.startswith("mp") and key != "mp0") or (key.startswith("dev") and key != "dev0")
                or (key.startswith("net") and key != "net0") or key.startswith("unused") or key.startswith("lxc.") or key in {"hookscript", "lock"}):
            raise RuntimeError(f"Unexpected mount/device/raw override or lock: {key}")
    mapped = validate_idmap(text)
    expected_mount = {"_path": plan["models_host"], "mp": "/opt/models", "acl": "1", "replicate": "0"}
    if "mp0" in config and fields(config["mp0"]) != expected_mount:
        raise RuntimeError("Unexpected mp0 source/options; retained without change")
    if "shared-group-and-mount" in state["completed"] and (not mapped or "mp0" not in config):
        raise RuntimeError("A completed storage stage no longer matches actual config")
    if "dev0" in config:
        dev = fields(config["dev0"])
        if dev.pop("uid", "0") != "0" or dev != {"_path": str(render), "gid": str(state.get("render_gid")), "mode": "0660"}:
            raise RuntimeError("Unexpected managed render-device configuration")
    if "managed-render-device" in state["completed"] and "dev0" not in config:
        raise RuntimeError("A completed render stage no longer has its device")
    return config


def assert_unused(args, config_path):
    resources = json.loads(command(["pvesh", "get", "/cluster/resources", "--type", "vm", "--output-format", "json"], capture=True))
    if config_path.exists() or any(str(item.get("vmid")) == str(args.ctid) for item in resources):
        raise RuntimeError("This CT ID is already in use. Install in the existing guest or choose another ID. No implicit recreation.")
    allocations = command(["pvesm", "list", args.storage, "--vmid", args.ctid], capture=True).splitlines()
    if not allocations or not allocations[0].split() or allocations[0].split()[0] != "Volid":
        raise RuntimeError("Could not interpret the storage allocation listing")
    if len(allocations) > 1:
        raise RuntimeError("Storage allocations remain for this ID; inspect them before creating anything")
    scaffold = Path(f"/var/lib/lxc/{args.ctid}")
    if scaffold.exists() or scaffold.is_symlink():
        raise RuntimeError("An LXC runtime directory remains for this ID. Inspect mounts/processes/volumes before recovering it. No recursive deletion is performed.")


def validate_resume_identity(state, plan):
    if (not state or state.get("schema_version") != 1 or state.get("plan") != plan or
            not re.fullmatch("[0-9a-f]{32}", state.get("identity", "")) or not isinstance(state.get("completed"), list)):
        raise RuntimeError("Resume requires this tool's saved identity and identical plan/source revision")


def check_resume(state, plan, config_text):
    validate_resume_identity(state, plan)
    if config_text is None:
        if ("create" in state["completed"] or "create_receipt" in state
                or create_recovery_kind(state) == "legacy-description-validation"):
            raise RuntimeError("The previously created CT is now missing; automatic recreation is refused")
        return "before-create"
    if "create" not in state["completed"]:
        if create_recovery_kind(state) is not None:
            return "recover-create"
        raise RuntimeError("pct create did not record successful completion but left a CT config. Inspect this ambiguous partial creation; it will not be recreated or treated as complete automatically.")
    return "configured"


def create_success_receipt(state):
    return {"schema_version": 1, "identity": state["identity"], "ctid": state["plan"]["ctid"],
            "source_revision": state["plan"]["source_revision"],
            "source_manifest_sha256": state["plan"]["source_manifest_sha256"],
            "template": state["template"], "pct_create_returncode": 0}


def create_recovery_kind(state):
    """A partial config alone never establishes successful template extraction."""
    if (state.get("completed") != ["template"] or state.get("last_stage") != "create"
            or state.get("last_status") not in {"running", "failed"}
            or not TEMPLATE_NAME.fullmatch(state.get("template", ""))):
        return None
    receipt = state.get("create_receipt")
    if receipt is not None:
        expected = create_success_receipt(state)
        if (isinstance(receipt, dict) and set(receipt) == set(expected)
                and all(type(receipt[key]) is type(value) and receipt[key] == value
                        for key, value in expected.items())):
            return "recorded-pct-success"
        return None
    plan = state["plan"]
    if (plan.get("source_revision") == LEGACY_CREATE_REVISION
            and plan.get("source_manifest_sha256") == LEGACY_CREATE_MANIFEST
            and state.get("last_status") == "failed" and state.get("last_error") == "RuntimeError"):
        return "legacy-description-validation"
    return None


def read_rootfs_file(root, relative, *, limit, minimum=1):
    path = root / relative
    if path.resolve() != path or root not in path.parents:
        raise RuntimeError("Legacy root filesystem evidence must use contained regular files without symlinks")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or not minimum <= info.st_size <= limit:
            raise RuntimeError("Legacy root filesystem evidence is missing, incomplete or oversized")
        data = source.read(limit + 1)
    if len(data) > limit:
        raise RuntimeError("Legacy root filesystem evidence exceeds its size limit")
    return data


def validate_legacy_rootfs(root):
    """Read retained ZFS directory evidence without mounting or executing the guest."""
    root = Path(root)
    if not root.is_absolute() or not root.is_dir() or root.resolve() != root:
        raise RuntimeError("Legacy recovery needs an existing real directory root volume; inspect other storage manually")
    os_release = read_rootfs_file(root, "usr/lib/os-release", limit=16384).decode("utf-8")
    release = {}
    for line in os_release.splitlines():
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or key in release:
            raise RuntimeError("Legacy root filesystem has invalid os-release evidence")
        release[key] = value.strip('"')
    if release.get("ID") != "ubuntu" or release.get("VERSION_ID") != "24.04":
        raise RuntimeError("Legacy root filesystem is not Ubuntu 24.04")
    systemd = read_rootfs_file(root, "usr/lib/systemd/systemd", limit=16 * 1024 * 1024, minimum=64)
    if systemd[:6] != b"\x7fELF\x02\x01" or systemd[18:20] != b"\x3e\x00":
        raise RuntimeError("Legacy root filesystem lacks an amd64 systemd executable")
    package_status = read_rootfs_file(root, "var/lib/dpkg/status", limit=8 * 1024 * 1024).decode("utf-8")
    installed = set()
    for block in package_status.split("\n\n"):
        package = re.search(r"^Package: ([a-z0-9+.-]+)$", block, re.M)
        if package and re.search(r"^Status: install ok installed$", block, re.M):
            installed.add(package[1])
    if not {"base-files", "systemd"}.issubset(installed):
        raise RuntimeError("Legacy root filesystem package installation is incomplete")
    return {"os": "Ubuntu 24.04", "systemd_elf": "amd64", "packages": ["base-files", "systemd"]}


def reconcile_create(state, state_path, event_path, config_path, render):
    """Recover only a proven successful owned create, with fresh independent facts."""
    kind = create_recovery_kind(state)
    if kind is None:
        raise RuntimeError("Ambiguous partial create has no accepted success evidence")
    text = config_path.read_text()
    config = validate_config(text, state, render)
    initial_keys = {"arch", "ostype", "unprivileged", "hostname", "cores", "memory", "swap",
                    "onboot", "features", "rootfs", "net0", "description"}
    if set(config) != initial_keys or validate_idmap(text):
        raise RuntimeError("Unrecorded create no longer has the exact fresh container configuration")
    root_fields = fields(config["rootfs"])
    if set(root_fields) != {"_path", "size"}:
        raise RuntimeError("Unrecorded create has unexpected root-volume options")
    plan = state["plan"]
    ctid = plan["ctid"]
    if command(["pct", "status", ctid], capture=True) != "status: stopped":
        raise RuntimeError("Unrecorded create must still be stopped before checkpoint recovery")
    resources = json.loads(command(["pvesh", "get", "/cluster/resources", "--type", "vm",
                                    "--output-format", "json"], capture=True))
    if not isinstance(resources, list) or any(not isinstance(item, dict) for item in resources):
        raise RuntimeError("Could not interpret cluster resources during create recovery")
    matches = [item for item in resources if str(item.get("vmid")) == str(ctid)]
    node = command(["hostname", "-s"], capture=True)
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", node) or len(matches) != 1
            or any(matches[0].get(key) != value for key, value in
                   {"type": "lxc", "node": node, "name": f"voicechat-{ctid}", "status": "stopped"}.items())):
        raise RuntimeError("Unrecorded create does not match one stopped local cluster LXC")
    listing = command(["pvesm", "list", plan["storage"], "--vmid", ctid], capture=True).splitlines()
    if len(listing) != 2 or listing[0].split() != ["Volid", "Format", "Type", "Size", "VMID"]:
        raise RuntimeError("Create recovery requires exactly one interpretable root storage allocation")
    allocation = listing[1].split()
    if (len(allocation) != 5 or allocation[0] != root_fields["_path"]
            or allocation[1] not in {"subvol", "raw"} or allocation[2] != "rootdir"
            or allocation[3] != str(plan["disk_gib"] * 2**30) or allocation[4] != str(ctid)):
        raise RuntimeError("Create recovery root allocation differs from the saved plan/configuration")
    evidence = {"kind": kind, "node": node, "root_volume": allocation[0], "status": "stopped"}
    if kind == "legacy-description-validation":
        events = provision_events(event_path, state)
        failed = [item for item in events if item.get("event") == "stage_failed" and item.get("stage") == "create"]
        if (not failed or failed[-1].get("error_type") != "RuntimeError"
                or failed[-1].get("error") != "Container identity does not match the saved provision record"):
            raise RuntimeError("Legacy create recovery requires the recorded description-validation failure")
        if allocation[1] != "subvol":
            raise RuntimeError("Legacy recovery supports retained directory root volumes only; inspect other storage manually")
        root_path = command(["pvesm", "path", allocation[0]], capture=True)
        evidence["rootfs_evidence"] = validate_legacy_rootfs(root_path)
    # Check for changes during the evidence reads before recording completion.
    if config_path.read_text() != text or command(["pct", "status", ctid], capture=True) != "status: stopped":
        raise RuntimeError("Container changed during create recovery; its checkpoint was not modified")
    backup = backup_state_record(state_path, "create-recovery")
    log_event(event_path, state, "create_recovery_validated", backup=str(backup), evidence=evidence)
    state["completed"].append("create")
    state["last_status"] = "completed"
    state.pop("last_error", None)
    state["create_recovery"] = dict(evidence, backup=str(backup), utc=datetime.now(timezone.utc).isoformat())
    state_write(state_path, state)
    log_event(event_path, state, "create_checkpoint_reconciled", backup=str(backup), evidence=evidence)
    print(f"Recovered the proven successful create checkpoint; previous state: {backup}", flush=True)


def validate_provisioner_upgrade(state, plan, event_path):
    """An explicit early source change cannot alter resources, keys or installed code."""
    if not isinstance(state, dict) or not isinstance(state.get("plan"), dict):
        raise RuntimeError("Provisioner upgrade requires an existing saved plan")
    previous = state["plan"]
    validate_resume_identity(state, previous)
    source_fields = {"source_revision", "source_manifest_sha256"}
    if ({key: value for key, value in previous.items() if key not in source_fields}
            != {key: value for key, value in plan.items() if key not in source_fields}):
        raise RuntimeError("Provisioner upgrade may change only the source revision and manifest; resources and SSH identity remain frozen")
    for candidate in (previous, plan):
        if (not re.fullmatch(r"[0-9a-f]{40}", candidate.get("source_revision", ""))
                or not re.fullmatch(r"[0-9a-f]{64}", candidate.get("source_manifest_sha256", ""))):
            raise RuntimeError("Provisioner upgrade requires immutable old/new source and manifest identities")
    history = state.get("provisioner_upgrades", [])
    if not isinstance(history, list) or len(history) > 32:
        raise RuntimeError("Invalid or excessive provisioner upgrade history")
    if previous == plan:
        # A transient failure after migration must be resumable with the same
        # command. This path changes no source and may follow an installed-stage
        # failure, but only a matching previously applied upgrade authorizes it.
        last = history[-1] if history else None
        before = last.get("previous_plan") if isinstance(last, dict) else None
        if (isinstance(before, dict)
                and all(last.get(key) == plan[key] for key in source_fields)
                and re.fullmatch(r"[0-9a-f]{40}", before.get("source_revision", ""))
                and re.fullmatch(r"[0-9a-f]{64}", before.get("source_manifest_sha256", ""))
                and any(before[key] != plan[key] for key in source_fields)
                and {key: value for key, value in before.items() if key not in source_fields}
                    == {key: value for key, value in plan.items() if key not in source_fields}):
            return "already-applied"
        raise RuntimeError("Same-source upgrade retry requires a matching previously applied upgrade record")
    if len(history) >= 32:
        raise RuntimeError("Invalid or excessive provisioner upgrade history")
    completed = state.get("completed", [])
    if (completed != EARLY_STAGES[:len(completed)] or state.get("last_stage") not in EARLY_STAGES
            or len(completed) > len(EARLY_STAGES)):
        raise RuntimeError("Provisioner source cannot change after guest foundation installation begins")
    events = provision_events(event_path, state)
    if any(item.get("stage") and item["stage"] not in EARLY_STAGES for item in events):
        raise RuntimeError("Provision history shows guest foundation installation already began; source was not changed")
    return "pending"


def upgrade_provisioner_record(state, plan, state_path, event_path):
    if validate_provisioner_upgrade(state, plan, event_path) == "already-applied":
        print("Provisioner upgrade already applied; continuing the identical saved plan without another migration.", flush=True)
        return "already-applied"
    backup = backup_state_record(state_path, "provisioner-upgrade")
    previous = state["plan"]
    entry = {"utc": datetime.now(timezone.utc).isoformat(), "previous_plan": previous,
             "source_revision": plan["source_revision"],
             "source_manifest_sha256": plan["source_manifest_sha256"], "backup": str(backup)}
    log_event(event_path, state, "provisioner_upgrade_validated", **entry)
    state["provisioner_upgrades"] = [*state.get("provisioner_upgrades", []), entry]
    state["plan"] = plan
    state_write(state_path, state)
    log_event(event_path, state, "provisioner_source_upgraded", previous_revision=previous["source_revision"],
              source_revision=plan["source_revision"], backup=str(backup))
    print(f"Applied explicit early provisioner upgrade; previous state: {backup}", flush=True)
    return "applied"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source-root", type=Path, default=Path(__file__).resolve().parents[1])
    p.add_argument("--apply", action="store_true")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--upgrade-provisioner", action="store_true",
                   help="Explicitly change only the verified source for an early owned resume, before guest installation")
    p.add_argument("--ctid", type=int, required=True)
    p.add_argument("--cores", type=int, default=4)
    p.add_argument("--memory", type=int, default=16384)
    p.add_argument("--disk", type=int, default=48)
    p.add_argument("--storage", default="local-zfs")
    p.add_argument("--template-storage", default="local")
    p.add_argument("--bridge", default="vmbr0")
    p.add_argument("--models-host", type=Path, default=Path("/chunk01/ai-workspace/models"))
    p.add_argument("--pci", default="0000:83:00.0")
    p.add_argument("--apt-proxy")
    p.add_argument("--ssh-public-key", type=Path, help="OMP client's public-key file; enables the GPU-test SSH handoff")
    p.add_argument("--ssh-user", help="Named guest administrator for --ssh-public-key (default: omp)")
    p.add_argument("--ssh-client-receipt", type=Path, help="Private host receipt for an automatically managed OMP client key")
    args = p.parse_args(argv)
    if args.upgrade_provisioner and not (args.apply and args.resume):
        p.error("--upgrade-provisioner requires --apply --resume and a newly reviewed immutable source")
    if args.resume and not args.apply:
        p.error("--resume requires --apply")
    if not 100 <= args.ctid <= 999999999 or not 1 <= args.cores <= 128 or not 2048 <= args.memory <= 524288 or not 16 <= args.disk <= 4096:
        p.error("Invalid CT ID or resource allocation")
    for value in (args.storage, args.template_storage, args.bridge):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
            p.error("Invalid storage or bridge name")
    if not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]", args.pci):
        p.error("Use a complete lowercase PCI address, for example 0000:83:00.0")
    try:
        ssh = ssh_request(args.ssh_public_key, args.ssh_user)
        ssh_client = (load_ssh_client_receipt(args.ssh_client_receipt, ssh, args.ctid, args.ssh_public_key)
                      if args.ssh_client_receipt is not None else None)
    except (OSError, ValueError, RuntimeError) as exc:
        p.error(str(exc))
    proxy = validate_proxy(args.apt_proxy)
    source = args.source_root.resolve(strict=True)
    revision_file = source / ".voicechat-source-revision"
    if revision_file.is_file():
        revision = revision_file.read_text().strip()
    else:
        revision = command(["git", "-C", source, "rev-parse", "HEAD"], capture=True)
        if command(["git", "-C", source, "status", "--porcelain", "--untracked-files=no"], capture=True):
            p.error("Committed checkout has tracked changes; use the immutable bootstrap payload")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        p.error("A verified bootstrap payload or committed checkout is required")
    payload = payload_files(source)
    if ssh is not None and "scripts/gpu_test_guest.py" not in payload:
        p.error("The verified source payload does not contain the GPU-test SSH helper")
    if args.models_host.resolve() != args.models_host or not args.models_host.is_dir() or "," in str(args.models_host):
        p.error("The shared models source must be an existing absolute real directory without commas")
    plan = {"ctid": args.ctid, "os": "Ubuntu 24.04 amd64", "unprivileged": True,
            "cores": args.cores, "memory_mib": args.memory, "disk_gib": args.disk,
            "storage": args.storage, "template_storage": args.template_storage, "bridge": args.bridge,
            "features": "nesting=1,keyctl=1", "pci": args.pci,
            "models_host": str(args.models_host), "models_guest": "/opt/models", "shared_gid": 1000,
            "apt_proxy": proxy, "source_revision": revision,
            "source_manifest_sha256": hashlib.sha256((source / "MANIFEST.sha256").read_bytes()).hexdigest(),
            "onboot": 1, "swap_mib": 0}
    if ssh is not None:
        plan["ssh"] = {name: ssh[name] for name in ("user", "public_key_sha256", "guest_sudo")}
    print(json.dumps({"mode": "apply" if args.apply else "preview", "plan": plan}, indent=2), flush=True)
    if not args.apply:
        print("No changes made. Add --apply to create, or --apply --resume for a failed creation owned by this exact plan.")
        return
    if os.geteuid() != 0 or not Path("/etc/pve/lxc").is_dir():
        p.error("Run --apply as root on the Proxmox host")
    for executable in ["pct", "pveam", "pvesm", "pvesh"]:
        if shutil.which(executable) is None:
            p.error(f"Missing required Proxmox command {executable}")
    if args.models_host.stat().st_gid != 1000 or grp.getgrgid(1000).gr_gid != 1000:
        p.error("Host models directory must already use the shared GID 1000; no recursive permission repair is performed")
    if not mapped_grant(Path("/etc/subuid").read_text(), 100000, 65536) or not mapped_grant(Path("/etc/subgid").read_text(), 100000, 65536):
        p.error("Expected root subordinate UID/GID range 100000:65536 is missing; retain your existing mappings for review")
    devices = list((Path("/sys/bus/pci/devices") / args.pci / "drm").glob("renderD*"))
    if len(devices) != 1:
        p.error("Cannot uniquely identify this PCI device's render node")
    render = Path("/dev/dri") / devices[0].name
    if not render.is_char_device():
        p.error("The selected render node is not a character device")
    if (Path("/sys/bus/pci/devices") / args.pci / "driver").resolve().name != "amdgpu":
        p.error("The host must already use amdgpu; this script installs no host driver")
    STATE_DIR.mkdir(mode=0o700, exist_ok=True)
    if STATE_DIR.is_symlink() or STATE_DIR.stat().st_uid != 0 or STATE_DIR.stat().st_mode & 0o077:
        p.error("Provision state directory must be a real root-owned directory")
    lock_fd = os.open(STATE_DIR / f"{args.ctid}.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock_fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state_path = STATE_DIR / f"{args.ctid}.json"
        if state_path.is_symlink():
            raise RuntimeError("Provision state cannot be a symlink")
        config_path = Path(f"/etc/pve/lxc/{args.ctid}.conf")
        event_path = STATE_DIR / f"{args.ctid}-events.jsonl"
        state = json.loads(private_record_bytes(state_path, 1024 * 1024)) if state_path.exists() else None
        if args.resume:
            if args.upgrade_provisioner:
                validate_provisioner_upgrade(state, plan, event_path)
            frozen_plan = state["plan"] if args.upgrade_provisioner else plan
            mode = check_resume(state, frozen_plan, config_path.read_text() if config_path.exists() else None)
            if mode == "before-create":
                assert_unused(args, config_path)
            elif mode == "recover-create":
                reconcile_create(state, state_path, event_path, config_path, render)
            else:
                validate_config(config_path.read_text(), state, render)
            if args.upgrade_provisioner:
                upgrade_provisioner_record(state, plan, state_path, event_path)
        else:
            if state is not None:
                raise RuntimeError("A provision record already exists. Use --resume with its exact plan; records are never silently replaced.")
            assert_unused(args, config_path)
            state = {"schema_version": 1, "identity": uuid.uuid4().hex, "plan": plan, "completed": [], "last_stage": "template"}
            state_write(state_path, state)
        remember_ssh_client(state, ssh_client, ssh)
        if ssh_client is not None:
            state_write(state_path, state)
        log_event(event_path, state, "provision_started", status="running", resume=args.resume,
                  source_revision=revision, ssh_handoff=ssh is not None)
        def stage(name, action, *, remember=True):
            run_stage(name, action, state, state_path, event_path, config_path, render, remember=remember)
        stage("template", lambda: prepare_template(args, state, state_path, event_path))
        def create():
            assert_unused(args, config_path)
            if not TEMPLATE_NAME.fullmatch(state.get("template", "")):
                raise RuntimeError("The saved template is not an official Ubuntu 24.04 amd64 filename")
            # Recheck the checksum immediately before extraction, including when a
            # completed template stage was skipped on a later resumed invocation.
            command(["pveam", "download", args.template_storage, state["template"]], timeout=1800)
            template_path = command(["pvesm", "path", f"{args.template_storage}:vztmpl/{state['template']}"], capture=True)
            if not Path(template_path).is_file():
                raise RuntimeError("The checksum-verified template is not available at its Proxmox storage path")
            command(["pct", "create", args.ctid, f"{args.template_storage}:vztmpl/{state['template']}",
                     "--arch", "amd64", "--ostype", "ubuntu", "--hostname", f"voicechat-{args.ctid}",
                     "--unprivileged", "1", "--cores", args.cores, "--memory", args.memory, "--swap", "0",
                     "--rootfs", f"{args.storage}:{args.disk}", "--features", "nesting=1,keyctl=1",
                     "--net0", f"name=eth0,bridge={args.bridge},ip=dhcp,type=veth", "--onboot", "1",
                     "--description", f"VoiceChat bootstrap {state['identity']}"], timeout=1800)
            # A successful subprocess exit proves extraction finished. Preserve it
            # before a later config/parser check or interruption can fail the stage.
            state["create_receipt"] = create_success_receipt(state)
            state_write(state_path, state)
            log_event(event_path, state, "pct_create_succeeded", receipt=state["create_receipt"])
            validate_config(config_path.read_text(), state, render)
        stage("create", create)
        def mapping():
            config = config_path.read_text()
            if command(["pct", "status", args.ctid], capture=True) != "status: stopped":
                raise RuntimeError("Stop this owned guest before applying its initial ID map/storage mount, then resume")
            if not validate_idmap(config):
                # A newly extracted root may contain default guest GID1000 files.
                # Changing their mapping silently would change their effective access.
                command(["pct", "mount", args.ctid])
                try:
                    leftovers = command(["find", f"/var/lib/lxc/{args.ctid}/rootfs", "-xdev", "-gid", "101000", "-print", "-quit"], capture=True)
                    if leftovers:
                        raise RuntimeError("The template contains GID101000 files. Review their intended ownership before passthrough mapping; no ownership was changed.")
                finally:
                    command(["pct", "unmount", args.ctid])
                subgid = Path("/etc/subgid")
                subgid_lock_fd = os.open(STATE_DIR / "subgid.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
                with os.fdopen(subgid_lock_fd, "w") as shared_lock:
                    fcntl.flock(shared_lock, fcntl.LOCK_EX)
                    if not mapped_grant(subgid.read_text(), 1000, 1):
                        backup = STATE_DIR / f"{args.ctid}-subgid-before"
                        if not backup.exists():
                            shutil.copyfile(subgid, backup)
                            os.chmod(backup, 0o600)
                        with subgid.open("a") as f:
                            f.write("\nroot:1000:1\n")
                            f.flush()
                            os.fsync(f.fileno())
                backup = STATE_DIR / f"{args.ctid}-config-before-idmap"
                if not backup.exists():
                    backup.write_text(config)
                    os.chmod(backup, 0o600)
                # Use Proxmox's config lock only for the direct idmap append;
                # pct mount/set acquire it themselves and must not run inside it.
                native_lock = Path(f"/var/lock/lxc/pve-config-{args.ctid}.lock")
                native_lock.parent.mkdir(parents=True, exist_ok=True)
                native_fd = os.open(native_lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
                with os.fdopen(native_fd, "w") as config_lock:
                    fcntl.flock(config_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    live = config_path.read_text()
                    validate_config(live, state, render)
                    if not validate_idmap(live):
                        with config_path.open("a") as f:
                            f.write("\n" + "\n".join(IDMAP) + "\n")
                            f.flush()
                            os.fsync(f.fileno())
            current = command(["pct", "config", args.ctid], capture=True)
            expected = f"{args.models_host},mp=/opt/models,acl=1,replicate=0"
            validate_config(current, state, render)
            command(["pct", "set", args.ctid, "--mp0", expected])
        stage("shared-group-and-mount", mapping)
        def running():
            started = time.monotonic()
            log_event(event_path, state, "guest_readiness_started", status="waiting")
            if "running" not in command(["pct", "status", args.ctid], capture=True):
                command(["pct", "start", args.ctid])
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                r = command(["pct", "exec", args.ctid, "--", "test", "-d", "/run/systemd/system"], check=False, timeout=10)
                if r.returncode == 0:
                    log_event(event_path, state, "guest_readiness_completed", status="init_available",
                              elapsed_seconds=round(time.monotonic() - started, 3))
                    return
                time.sleep(2)
            log_event(event_path, state, "guest_readiness_failed", status="timeout",
                      elapsed_seconds=round(time.monotonic() - started, 3))
            raise RuntimeError("Guest init did not become available within 90 seconds")
        running()
        def device():
            command(["pct", "exec", args.ctid, "--", "bash", "-c", "getent group render >/dev/null || groupadd --system render"])
            line = command(["pct", "exec", args.ctid, "--", "getent", "group", "render"], capture=True)
            gid = int(line.split(":")[2])
            if not 1 <= gid <= 65535 or gid == 1000:
                raise RuntimeError("render group must be in the guest ID range and separate from root/shared GID1000")
            state["render_gid"] = gid
            state_write(state_path, state)
            command(["pct", "shutdown", args.ctid, "--timeout", "60"])
            command(["pct", "set", args.ctid, "--dev0", f"{render},gid={gid},mode=0660"])
            running()
        stage("managed-render-device", device)
        def guest_packages():
            if proxy:
                content = f'// Managed by Geeboh/VoiceChat\nAcquire::http::Proxy "{proxy}";\nAcquire::https::Proxy "DIRECT";\n'
                with tempfile.NamedTemporaryFile(mode="w", prefix="voicechat-apt-", delete=False) as f:
                    f.write(content)
                    name = f.name
                try:
                    command(["pct", "push", args.ctid, name, "/etc/apt/apt.conf.d/90voicechat-proxy", "--user", "root", "--group", "root", "--perms", "0644"])
                finally:
                    Path(name).unlink()
            # Actual APT access proves route/DNS/proxy readiness, unlike pct exec true.
            success = False
            for attempt in range(3):
                result = command(["pct", "exec", args.ctid, "--", "env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "-o", "Acquire::Retries=2", "-o", "Acquire::http::Timeout=15", "-o", "APT::Update::Error-Mode=any", "update"], check=False, timeout=300)
                if result.returncode == 0:
                    success = True
                    break
                time.sleep(5)
            if not success:
                raise RuntimeError("Guest APT readiness failed. Check DHCP, DNS, proxy routing and clock; resume after fixing connectivity.")
            command(["pct", "exec", args.ctid, "--", "env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "install", "-y", "--no-install-recommends", "python3", "ca-certificates"], timeout=600)
        stage("guest-network-and-python", guest_packages)
        def install_guest():
            # Payload already passed bootstrap's strict manifest verification.
            # Transfer it without making the private host staging directory public.
            with tempfile.TemporaryDirectory(prefix="voicechat-guest-") as scratch:
                archive = Path(scratch) / "payload.tar"
                with tarfile.open(archive, "w") as t:
                    # Recheck hashes after a potentially lengthy template/package stage.
                    for rel in payload_files(source):
                        t.add(source / rel, arcname=rel, recursive=False)
                remote = f"/var/tmp/voicechat-bootstrap-{state['identity']}"
                payload = remote + "/source"
                command(["pct", "exec", args.ctid, "--", "mkdir", "-p", "-m", "0700", payload])
                command(["pct", "push", args.ctid, archive, remote + "/payload.tar", "--perms", "0600"])
                command(["pct", "exec", args.ctid, "--", "tar", "-xf", remote + "/payload.tar", "-C", payload])
                argv = ["pct", "exec", args.ctid, "--", "python3", payload + "/scripts/lifecycle.py", "install", "--source-root", payload, "--revision", revision]
                if proxy:
                    argv.extend(["--apt-proxy", proxy])
                command(argv, timeout=1800)
                # Retain source payload for resumability/inspection. Never glob delete.
        stage("guest-foundation", install_guest)
        if ssh is not None:
            copied_handoff = []
            def configure_ssh(*, verify_only=False):
                remote = f"/var/tmp/voicechat-bootstrap-{state['identity']}"
                remote_profile = remote + "/gpu-test-profile.json"
                profile = guest_ssh_profile(state, ssh, render)
                with tempfile.TemporaryDirectory(prefix=".ssh-profile-", dir=STATE_DIR) as scratch:
                    profile_path = Path(scratch) / "profile.json"
                    state_write(profile_path, profile)
                    command(["pct", "push", args.ctid, profile_path, remote_profile,
                             "--user", "root", "--group", "root", "--perms", "0600"])
                    try:
                        argv = ["pct", "exec", args.ctid, "--", "python3",
                                remote + "/source/scripts/gpu_test_guest.py", "--config", remote_profile]
                        if verify_only:
                            argv.append("--verify-only")
                        # The guest bounds APT update/install separately at 600/1800s.
                        # Leave room for its checks and failure report before the
                        # outer pct process deadline can interrupt collection.
                        command(argv, timeout=600 if verify_only else 3600)
                    except (OSError, subprocess.SubprocessError):
                        try:
                            partial_json, partial_md, partial = pull_handoff(state)
                            log_event(event_path, state, "partial_handoff_copied", status=partial["status"],
                                      report=str(partial_json), helper_failed=True)
                            print(f"Partial handoff retained: {partial_md}\nMachine report: {partial_json}", flush=True)
                        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as report_error:
                            print(f"Guest setup failed; no matching handoff could be retrieved: {report_error}",
                                  file=sys.stderr, flush=True)
                        raise
                result = pull_handoff(state)
                if result[2]["status"] != "ready_for_omp":
                    raise RuntimeError(f"Guest reported failed readiness; inspect {result[0]} and resume after repair")
                copied_handoff.append(result)
            previously_ready = "gpu-test-ssh-handoff" in state["completed"]
            stage("gpu-test-ssh-handoff", configure_ssh)
            if previously_ready:
                stage("ssh-readiness-refresh", lambda: configure_ssh(verify_only=True), remember=False)
            validate_config(config_path.read_text(), state, render)
            json_report, markdown_report, report = copied_handoff[0] if copied_handoff else pull_handoff(state)
            if report["status"] != "ready_for_omp":
                raise RuntimeError(f"The retained handoff reports failed readiness; inspect {json_report}")
            log_event(event_path, state, "handoff_copied", status="ready_for_client_check",
                      report=str(json_report), ssh_client_login="pending", native_inference="pending")
            print(f"OMP handoff: {markdown_report}\nMachine-readable handoff: {json_report}", flush=True)
            print("The actual OMP client SSH login and native model inference still need to be tested.", flush=True)
        print(f"VoiceChat foundation installed in CT {args.ctid}. Guest IP:")
        command(["pct", "exec", args.ctid, "--", "hostname", "-I"])
        print("Next: configure the local LLM, prepare the TTS runtime, and configure LAN HTTPS. See docs/INSTALL.md.")
        print(f"Provision record: {state_path}. This tool does not uninstall or destroy containers.")
        log_event(event_path, state, "provision_completed", status="completed", source_revision=revision)
        print(f"Provision events: {event_path}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"Proxmox creation stopped: {exc}\nPartial CT, storage and logs were left for inspection. No existing guest was destroyed.", file=sys.stderr)
        sys.exit(1)
