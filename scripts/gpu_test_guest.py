#!/usr/bin/env python3
"""Configure the explicitly requested, owned GPU-test guest for OMP SSH access.

The host provisioner supplies a private identity-bound JSON profile. This helper
does not create a container, bind a host driver, download models, or run inference.
"""
from __future__ import annotations

import argparse
import base64
import binascii
from datetime import datetime, timezone
import grp
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import selectors
import signal
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True

MANAGER = "Geeboh/VoiceChat GPU test access"
STATE_PATH = Path("/etc/voicechat/gpu-test-access.json")
REPORT_PATH = Path("/etc/voicechat/gpu-test-handoff.json")
LOG_DIR = Path("/var/lib/voicechat-gpu-test")
LOG_PATH = LOG_DIR / "access.jsonl"
TRANSCRIPT_PATH = LOG_DIR / "access.log"
VULKAN_PATH = LOG_DIR / "vulkan.txt"
KEY_TYPES = {"ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384",
             "ecdsa-sha2-nistp521", "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com"}
MAX_KEYS_BYTES = 65536
MAX_KEYS = 32


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def validate_ssh_user(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,30}", value)
            or value in {"root", "voice", "nobody", "daemon", "bin", "sys", "sshd", "ssh", "sudo", "sync"}):
        raise ValueError("Choose an ordinary dedicated SSH username, not root, voice or a system account")
    return value


def parse_public_keys(text, *, verify_openssh=True):
    """Normalize public keys without trusting comments or authorized_keys options."""
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_KEYS_BYTES:
        raise ValueError("SSH public-key input exceeds 64 KiB")
    if "PRIVATE KEY" in text or "\x00" in text:
        raise ValueError("Supply only the OMP client's PUBLIC key; private-key input is refused")
    keys = {}
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 2)
        if len(parts) < 2 or parts[0] not in KEY_TYPES:
            raise ValueError(f"Line {number} is not a supported plain OpenSSH public key; options are not accepted")
        kind, encoded = parts[:2]
        try:
            blob = base64.b64decode(encoded, validate=True)
            if len(blob) < 4:
                raise ValueError("short key")
            size = struct.unpack(">I", blob[:4])[0]
            if size > 128 or blob[4:4 + size].decode("ascii") != kind or len(blob) <= size + 4:
                raise ValueError("key type mismatch")
        except (ValueError, UnicodeError, binascii.Error, struct.error):
            raise ValueError(f"Line {number} has malformed SSH public-key data") from None
        canonical = kind + " " + base64.b64encode(blob).decode("ascii")
        keys[canonical] = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")
        if len(keys) > MAX_KEYS:
            raise ValueError("At most 32 distinct public keys may be supplied")
    if not keys:
        raise ValueError("At least one OMP client public key is required")
    if verify_openssh:
        if shutil.which("ssh-keygen") is None:
            raise ValueError("ssh-keygen is required to validate public keys")
        with tempfile.TemporaryDirectory(prefix="voicechat-public-key-") as temporary:
            path = Path(temporary) / "key.pub"
            for canonical in sorted(keys):
                path.write_text(canonical + "\n", encoding="ascii")
                path.chmod(0o600)
                result = subprocess.run(["ssh-keygen", "-l", "-E", "sha256", "-f", str(path)],
                                        capture_output=True, text=True, timeout=15)
                if result.returncode != 0 or keys[canonical] not in result.stdout.split():
                    raise ValueError("OpenSSH rejected a supplied public key")
    normalized = "".join(key + "\n" for key in sorted(keys))
    return {"authorized_keys": normalized, "sha256": hashlib.sha256(normalized.encode("ascii")).hexdigest(),
            "fingerprints": [keys[key] for key in sorted(keys)]}


def load_public_key_file(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_KEYS_BYTES:
        raise ValueError("SSH public key must be an ordinary file no larger than 64 KiB")
    try:
        with path.open("r", encoding="utf-8") as stream:
            text = stream.read(MAX_KEYS_BYTES + 1)
    except UnicodeError:
        raise ValueError("SSH public-key file must contain OpenSSH text") from None
    return parse_public_keys(text)


def validate_profile(profile, *, verify_openssh=False):
    if not isinstance(profile, dict) or profile.get("schema_version") != 1:
        raise ValueError("Unrecognized GPU-test access profile")
    required = {"schema_version", "identity", "ctid", "source_revision", "ssh_user", "authorized_keys",
                "public_key_sha256", "client_key_fingerprints", "pci", "render_node", "render_gid"}
    if set(profile) != required:
        raise ValueError("GPU-test profile has missing or unexpected fields")
    if not re.fullmatch(r"[0-9a-f]{32}", str(profile["identity"])):
        raise ValueError("Invalid provision identity")
    if type(profile["ctid"]) is not int or not 100 <= profile["ctid"] <= 999999999:
        raise ValueError("Invalid CT ID")
    if not re.fullmatch(r"[0-9a-f]{40}", str(profile["source_revision"])):
        raise ValueError("A complete source commit is required")
    validate_ssh_user(profile["ssh_user"])
    if not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]", str(profile["pci"])):
        raise ValueError("Invalid GPU PCI address")
    if not re.fullmatch(r"/dev/dri/renderD[0-9]+", str(profile["render_node"])):
        raise ValueError("Invalid managed render node")
    if type(profile["render_gid"]) is not int or not 1 <= profile["render_gid"] <= 65535 or profile["render_gid"] == 1000:
        raise ValueError("Invalid render GID")
    keys = parse_public_keys(profile["authorized_keys"], verify_openssh=verify_openssh)
    if (keys["authorized_keys"] != profile["authorized_keys"] or keys["sha256"] != profile["public_key_sha256"]
            or keys["fingerprints"] != profile["client_key_fingerprints"]):
        raise ValueError("SSH key identity does not match the provisioned plan")
    return profile


def atomic_text(path, text, mode=0o600, *, uid=None, gid=None):
    """Replace one explicit regular path without following an existing link."""
    path = Path(path)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise RuntimeError(f"Refusing non-regular destination: {path}")
    fd, staged = tempfile.mkstemp(prefix=".voicechat-", dir=path.parent)
    try:
        os.fchmod(fd, mode)
        if uid is not None or gid is not None:
            os.fchown(fd, -1 if uid is None else uid, -1 if gid is None else gid)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, path)
    finally:
        Path(staged).unlink(missing_ok=True)


def root_directory(path, *, create=False, mode=0o755):
    path = Path(path)
    if create and not path.exists():
        path.mkdir(mode=mode)
    for parent in [path, *path.parents]:
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise RuntimeError(f"Expected a real root-controlled directory: {parent}")
    return path


def private_append(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "ab") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
            raise RuntimeError("Diagnostic log is not a private root-owned regular file")
        stream.write(data)
        stream.flush()


def event(name, **details):
    record = {"utc": utc_now(), "event": name, **details}
    data = (json.dumps(record, sort_keys=True) + "\n").encode()
    private_append(LOG_PATH, data)
    print(data.decode().rstrip(), flush=True)


def run(argv, *, timeout=120, check=True, env=None, cwd="/var/lib/voicechat"):
    """Drain foreground output continuously; emit progress and retain private logs."""
    argv = list(map(str, argv))
    started = time.monotonic()
    event("command_start", argv=argv, timeout_seconds=timeout)
    output = bytearray()
    private_append(TRANSCRIPT_PATH, ("\n[" + utc_now() + "] " + json.dumps(argv) + "\n").encode())
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=cwd,
                            start_new_session=True)
    last_heartbeat = started
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while selector.get_map():
                now = time.monotonic()
                if now - started > timeout:
                    raise RuntimeError(f"Command timed out after {timeout}s: {argv[0]}")
                for key, _ in selector.select(timeout=1):
                    chunk = os.read(key.fileobj.fileno(), 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        break
                    private_append(TRANSCRIPT_PATH, chunk)
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.buffer.flush()
                    if len(output) + len(chunk) > 16 * 1024 * 1024:
                        raise RuntimeError("Command output exceeded the bounded capture limit")
                    output.extend(chunk)
                if now - last_heartbeat >= 20:
                    event("command_running", executable=argv[0], elapsed_seconds=round(now - started, 1))
                    last_heartbeat = now
            code = proc.wait(timeout=max(1, timeout - (time.monotonic() - started)))
    except BaseException:
        # Terminate only this foreground command's own group; do not leave an
        # apt/dpkg child running after a failed preparation stage.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        event("command_failed", executable=argv[0], elapsed_seconds=round(time.monotonic() - started, 3))
        raise
    finally:
        proc.stdout.close()
    event("command_exit", executable=argv[0], exit_code=code, elapsed_seconds=round(time.monotonic() - started, 3))
    result = subprocess.CompletedProcess(argv, code, output.decode("utf-8", errors="replace"))
    if check and code:
        raise RuntimeError(f"Command exited {code}: {argv[0]}; inspect the private transcript")
    return result


def read_owned_state(path, profile, account_exists):
    if not path.exists():
        if path.is_symlink() or account_exists:
            raise RuntimeError("Existing SSH account has no matching VoiceChat ownership record")
        return {"managed_by": MANAGER, "identity": profile["identity"], "ctid": profile["ctid"],
                "source_revision": profile["source_revision"], "ssh_user": profile["ssh_user"],
                "public_key_sha256": profile["public_key_sha256"], "phase": "account_pending"}
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        raise RuntimeError("SSH ownership record must be a private root-owned regular file")
    record = json.loads(path.read_text())
    expected = {"managed_by": MANAGER, "identity": profile["identity"], "ctid": profile["ctid"],
                "source_revision": profile["source_revision"], "ssh_user": profile["ssh_user"],
                "public_key_sha256": profile["public_key_sha256"]}
    if any(record.get(key) != value for key, value in expected.items()):
        raise RuntimeError("Existing SSH account ownership/key plan differs; it was not adopted")
    return record


def write_owned(path, content, marker, *, mode=0o644):
    root_directory(path.parent)
    if path.exists() or path.is_symlink():
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
                or path.read_text().splitlines()[:1] != [marker]):
            raise RuntimeError(f"Refusing an unowned configuration file: {path}")
    atomic_text(path, content, mode)


def owned_account_comment(identity):
    if not re.fullmatch(r"[0-9a-f]{32}", identity):
        raise ValueError("Invalid account ownership identity")
    # passwd's GECOS field cannot contain the ':' field delimiter.
    return "Managed by VoiceChat " + identity


def ensure_account(profile, record):
    user = profile["ssh_user"]
    comment = owned_account_comment(profile["identity"])
    home = Path("/home") / user
    try:
        account = pwd.getpwnam(user)
    except KeyError:
        if home.exists() or home.is_symlink():
            raise RuntimeError("Existing SSH home was not created by this account")
        try:
            grp.getgrnam(user)
        except KeyError:
            pass
        else:
            raise RuntimeError("An unrelated group already uses the requested SSH name")
        run(["useradd", "--create-home", "--user-group", "--shell", "/bin/bash", "--comment", comment, user])
        account = pwd.getpwnam(user)
    if (account.pw_uid < 1000 or account.pw_gid == 0 or account.pw_dir != str(home)
            or account.pw_shell != "/bin/bash" or account.pw_gecos != comment
            or ("uid" in record and record["uid"] != account.pw_uid)):
        raise RuntimeError("Existing SSH account does not match its saved identity/home/shell")
    if home.is_symlink() or not home.is_dir() or home.stat().st_uid != account.pw_uid or home.stat().st_mode & 0o022:
        raise RuntimeError("SSH home must be a real, user-owned directory without group/world write")
    render = grp.getgrnam("render")
    if render.gr_gid != profile["render_gid"]:
        raise RuntimeError("Render group changed after host device attachment")
    shared = grp.getgrgid(1000)
    run(["usermod", "--append", "--groups", f"{render.gr_name},{shared.gr_name}", user])
    # A locked password remains compatible with PAM/public-key login. No password
    # is generated or exposed; expire dates are cleared for this owned account.
    run(["usermod", "--lock", "--expiredate", "", user])
    run(["chage", "--inactive", "-1", "--maxdays", "-1", user])
    record.update(uid=account.pw_uid, gid=account.pw_gid, phase="account_ready")
    atomic_text(STATE_PATH, json.dumps(record, indent=2) + "\n")
    ssh = home / ".ssh"
    if not ssh.exists():
        ssh.mkdir(mode=0o700)
        os.chown(ssh, account.pw_uid, account.pw_gid)
    if ssh.is_symlink() or not ssh.is_dir() or ssh.stat().st_uid != account.pw_uid or ssh.stat().st_mode & 0o077:
        raise RuntimeError("SSH directory must be private and owned by the login account")
    keys = ssh / "authorized_keys"
    if keys.exists() or keys.is_symlink():
        info = keys.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != account.pw_uid or info.st_mode & 0o077
                or keys.read_text() != profile["authorized_keys"]):
            raise RuntimeError("Existing authorized_keys differs from the frozen access plan")
    atomic_text(keys, profile["authorized_keys"], uid=account.pw_uid, gid=account.pw_gid)
    return account


def ssh_configuration(user, identity):
    marker = f"# Managed by {MANAGER}: {identity}"
    text = marker + "\n" + "\n".join((
        "PermitRootLogin no", "PasswordAuthentication no", "KbdInteractiveAuthentication no",
        "PubkeyAuthentication yes", "AuthenticationMethods publickey", "UsePAM yes",
        "PermitEmptyPasswords no", "AllowUsers " + validate_ssh_user(user))) + "\n"
    return marker, text


def verify_account(profile, record):
    """Read the owned identity and access files without repairing drift."""
    user = profile["ssh_user"]
    account = pwd.getpwnam(user)
    home = Path("/home") / user
    if (account.pw_uid != record.get("uid") or account.pw_gid != record.get("gid")
            or account.pw_uid < 1000 or account.pw_gid == 0 or account.pw_dir != str(home)
            or account.pw_shell != "/bin/bash" or account.pw_gecos != owned_account_comment(profile["identity"])):
        raise RuntimeError("The owned SSH account has drifted; verify-only does not repair it")
    for directory in (home, home / ".ssh"):
        if (directory.is_symlink() or not directory.is_dir() or directory.stat().st_uid != account.pw_uid
                or directory.stat().st_mode & (0o077 if directory.name == ".ssh" else 0o022)):
            raise RuntimeError("The owned SSH home/directory permissions have drifted")
    keys = home / ".ssh/authorized_keys"
    if (keys.is_symlink() or not keys.is_file() or keys.stat().st_uid != account.pw_uid
            or keys.stat().st_mode & 0o077 or keys.read_text() != profile["authorized_keys"]):
        raise RuntimeError("The owned authorized_keys file differs from the frozen key plan")
    groups = os.getgrouplist(user, account.pw_gid)
    if not {1000, profile["render_gid"]}.issubset(groups):
        raise RuntimeError("The SSH account lost its render/shared-data group membership")
    if grp.getgrnam("render").gr_gid != profile["render_gid"]:
        raise RuntimeError("The render group identity has drifted")
    state = run(["passwd", "-S", user]).stdout.split()
    if len(state) < 2 or state[1] != "L":
        raise RuntimeError("The dedicated SSH account no longer has its password locked")
    marker, ssh_text = ssh_configuration(user, profile["identity"])
    expected = {Path("/etc/ssh/sshd_config.d/00-voicechat-omp.conf"): ssh_text,
                Path("/etc/sudoers.d/90-voicechat-omp"): marker + f"\n{user} ALL=(ALL:ALL) NOPASSWD: ALL\n"}
    for path, content in expected.items():
        if (path.is_symlink() or not path.is_file() or path.stat().st_uid != 0
                or path.stat().st_mode & 0o022 or path.read_text() != content):
            raise RuntimeError(f"Owned access configuration drifted: {path}")
    run(["visudo", "-c"])
    return account


def validate_effective_ssh(text, user):
    values = {}
    for line in text.splitlines():
        key, _, value = line.partition(" ")
        values.setdefault(key.lower(), []).append(value.strip())
    expected = {"permitrootlogin": "no", "passwordauthentication": "no", "kbdinteractiveauthentication": "no",
                "pubkeyauthentication": "yes", "authenticationmethods": "publickey", "usepam": "yes",
                "permitemptypasswords": "no", "allowusers": user, "port": "22"}
    for key, value in expected.items():
        if values.get(key) != [value]:
            raise RuntimeError(f"Effective SSH setting {key} differs from the key-only access plan")
    if "/etc/ssh/ssh_host_ed25519_key" not in values.get("hostkey", []):
        raise RuntimeError("The reported Ed25519 host key is not configured in sshd")
    return expected


def configure_ssh(profile):
    user = profile["ssh_user"]
    marker, ssh_text = ssh_configuration(user, profile["identity"])
    sudo_path = Path("/etc/sudoers.d/90-voicechat-omp")
    sudo_text = marker + f"\n{user} ALL=(ALL:ALL) NOPASSWD: ALL\n"
    root_directory(sudo_path.parent)
    fd, candidate = tempfile.mkstemp(prefix=".voicechat-sudo-", dir=sudo_path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(sudo_text)
        os.chmod(candidate, 0o440)
        run(["visudo", "-cf", candidate])
        write_owned(sudo_path, sudo_text, marker, mode=0o440)
    finally:
        Path(candidate).unlink(missing_ok=True)
    root_directory(Path("/run/sshd"), create=True)
    run(["ssh-keygen", "-A"])
    dropin = Path("/etc/ssh/sshd_config.d/00-voicechat-omp.conf")
    root_directory(dropin.parent, create=True)
    previous = dropin.read_text() if dropin.is_file() and not dropin.is_symlink() else None
    write_owned(dropin, ssh_text, marker)
    try:
        run(["/usr/sbin/sshd", "-t"])
        effective = run(["/usr/sbin/sshd", "-T", "-C", f"user={user},host=localhost,addr=127.0.0.1,laddr=127.0.0.1,lport=22"]).stdout
        result = validate_effective_ssh(effective, user)
    except BaseException:
        if dropin.read_text() == ssh_text:
            if previous is None:
                dropin.unlink()
            else:
                atomic_text(dropin, previous, 0o644)
        raise
    socket_unit = run(["systemctl", "cat", "ssh.socket"], check=False)
    if socket_unit.returncode == 0:
        run(["systemctl", "disable", "--now", "ssh.socket"])
    run(["systemctl", "enable", "ssh.service"])
    run(["systemctl", "restart", "ssh.service"])
    return verify_ssh(profile)


def verify_ssh(profile):
    user = profile["ssh_user"]
    run(["/usr/sbin/sshd", "-t"])
    effective = run(["/usr/sbin/sshd", "-T", "-C", f"user={user},host=localhost,addr=127.0.0.1,laddr=127.0.0.1,lport=22"]).stdout
    result = validate_effective_ssh(effective, user)
    run(["systemctl", "is-active", "--quiet", "ssh.service"])
    ssh_banner("127.0.0.1")
    run(["runuser", "-u", user, "--", "sudo", "-n", "true"])
    public = Path("/etc/ssh/ssh_host_ed25519_key.pub").read_text()
    host_key = parse_public_keys(public)
    return {"effective_settings": result, "service": "ssh.service", "loopback_banner": "SSH-2.0",
            "host_key": host_key["authorized_keys"].strip(), "host_key_fingerprint": host_key["fingerprints"][0],
            "sudo": "passwordless-root-in-guest", "client_login": "pending"}


def ssh_banner(address):
    with socket.create_connection((address, 22), timeout=5) as connection:
        connection.settimeout(5)
        if not connection.recv(256).startswith(b"SSH-2.0-"):
            raise RuntimeError("The declared SSH listener did not return an SSH2 banner")


def voice_command(argv, profile, *, timeout=120):
    voice = pwd.getpwnam("voice")
    runtime = Path(f"/run/voicechat-gpu-test-{profile['ctid']}")
    if not runtime.exists():
        runtime.mkdir(mode=0o700)
        os.chown(runtime, voice.pw_uid, voice.pw_gid)
    if runtime.is_symlink() or not runtime.is_dir() or runtime.stat().st_uid != voice.pw_uid or runtime.stat().st_mode & 0o077:
        raise RuntimeError("GPU runtime directory is not private to voice")
    return run(["runuser", "-u", "voice", "--", "env", "-i",
                "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG=C.UTF-8",
                "HOME=" + voice.pw_dir, "XDG_RUNTIME_DIR=" + str(runtime), "MESA_VK_DEVICE_SELECT=1002:731f!",
                *map(str, argv)], timeout=timeout)


def parse_vulkan_summary(text):
    devices = []
    for number, block in re.findall(r"GPU([0-9]+):\s*(.*?)(?=\nGPU[0-9]+:|\Z)", text, re.S):
        fields = dict(re.findall(r"^\s*([A-Za-z0-9_]+)\s*=\s*(.*?)\s*$", block, re.M))
        devices.append({"index": int(number), **fields})
    selected = [d for d in devices if d.get("vendorID", "").lower() == "0x1002"
                and d.get("deviceID", "").lower() == "0x731f"
                and d.get("driverID") == "DRIVER_ID_MESA_RADV"
                and "RADV NAVI10" in d.get("deviceName", "")
                and d.get("deviceType") == "PHYSICAL_DEVICE_TYPE_DISCRETE_GPU"]
    if len(selected) != 1:
        raise RuntimeError("Expected one physical RX5700XT/Navi10 RADV device; software Vulkan is not GPU evidence")
    return {"selected": selected[0], "listed_device_count": len(devices),
            "scope": "Physical-device enumeration and render-node access; inference remains untested"}


def verify_gpu(profile):
    node = Path(profile["render_node"])
    if not node.is_char_device() or node.stat().st_gid != profile["render_gid"]:
        raise RuntimeError("Managed render device or its guest ownership changed")
    opened = voice_command(["python3", "-c", "import os,sys; f=os.open(sys.argv[1],os.O_RDWR); os.close(f); print('render_open=ok')", node], profile)
    if "render_open=ok" not in opened.stdout:
        raise RuntimeError("The voice service account could not confirm render access")
    summary = voice_command(["vulkaninfo", "--summary"], profile).stdout
    atomic_text(VULKAN_PATH, summary)
    return {"render_node": str(node), "render_gid": node.stat().st_gid, "render_open_as_voice": True,
            **parse_vulkan_summary(summary), "native_inference": "pending"}


def verify_store(profile):
    store = Path("/opt/models")
    if store.resolve() != store or not store.is_dir() or store.stat().st_gid != 1000:
        raise RuntimeError("Expected the existing real models directory with GID1000")
    mounted = json.loads(run(["findmnt", "--json", "--mountpoint", "/opt/models", "--output", "TARGET,SOURCE,FSTYPE,OPTIONS"]).stdout)
    mounts = mounted.get("filesystems", [])
    if len(mounts) != 1 or mounts[0].get("target") != "/opt/models" or "rw" not in mounts[0].get("options", "").split(","):
        raise RuntimeError("/opt/models must be the expected writable mount")
    root = store / "voice-chat"
    for directory in (root, root / "gpu-tests", root / "gpu-tests" / str(profile["ctid"])):
        if directory.is_symlink():
            raise RuntimeError("The GPU test namespace must not traverse a symlink")
        if not directory.exists():
            directory.mkdir(mode=0o2770)
            os.chown(directory, 0, 1000)
            directory.chmod(0o2770)
        if not directory.is_dir() or directory.stat().st_gid != 1000:
            raise RuntimeError("An existing GPU test namespace has unexpected type/group; no ownership repair was performed")
    script = """import os,pathlib,sys,tempfile
root=pathlib.Path(sys.argv[1]); original=None; renamed=None
try:
    fd,name=tempfile.mkstemp(prefix='.voicechat-probe-',dir=root)
    original=pathlib.Path(name); payload=b'VoiceChat GPU test storage probe\\n'
    with os.fdopen(fd,'wb') as out: out.write(payload); out.flush(); os.fsync(out.fileno())
    renamed=original.with_name(original.name+'-renamed'); original.rename(renamed)
    if renamed.read_bytes()!=payload: raise RuntimeError('Storage readback differed')
    renamed.unlink(); print('store_create_read_rename_delete=ok')
finally:
    if original is not None: original.unlink(missing_ok=True)
    if renamed is not None: renamed.unlink(missing_ok=True)
"""
    result = voice_command(["python3", "-c", script, root / "gpu-tests" / str(profile["ctid"])], profile)
    if "store_create_read_rename_delete=ok" not in result.stdout:
        raise RuntimeError("Service-user model-store write probe did not complete")
    return {"mount": mounts[0], "group": 1000, "probe_namespace": str(root / "gpu-tests" / str(profile["ctid"])),
            "create_read_rename_delete_as_voice": True}


def guest_addresses():
    data = json.loads(run(["ip", "-j", "-4", "address", "show", "dev", "eth0"]).stdout)
    addresses = []
    for interface in data:
        for value in interface.get("addr_info", []):
            address = ipaddress.ip_address(value.get("local", ""))
            if value.get("scope") == "global" and not (address.is_loopback or address.is_link_local or address.is_unspecified):
                addresses.append(str(address))
    if not addresses:
        raise RuntimeError("No usable DHCP IPv4 address was found on eth0")
    return addresses


def base_report(profile):
    return {"schema_version": 1, "managed_by": MANAGER, "identity": profile["identity"], "ctid": profile["ctid"],
            "source_revision": profile["source_revision"], "ssh_user": profile["ssh_user"],
            "public_key_sha256": profile["public_key_sha256"], "client_key_fingerprints": profile["client_key_fingerprints"],
            "hostname": socket.gethostname(), "gpu_pci": profile["pci"], "status": "in_progress", "started_utc": utc_now(),
            "checks": {"ssh_client_login": "pending", "native_gpu_inference": "pending"},
            "logs": [str(LOG_PATH), str(TRANSCRIPT_PATH), str(VULKAN_PATH)],
            "pending": ["First authenticated connection from the actual OMP client", "Native TTS build and GPU inference",
                        "Windows/Firefox physical microphone, playback and listening acceptance"]}


def handoff_markdown(report):
    lines = ["# VoiceChat GPU test LXC handoff", "", f"Status: **{report['status']}**", "",
             f"CTID: `{report['ctid']}`; hostname: `{report['hostname']}`; source: `{report['source_revision']}`.",
             f"SSH user: `{report['ssh_user']}`. This account has passwordless sudo inside the unprivileged guest.", ""]
    ssh = report.get("ssh")
    if ssh:
        lines += [f"Guest Ed25519 host-key fingerprint: `{ssh['host_key_fingerprint']}`.",
                  "Obtain this report through the Proxmox provisioning channel and verify this identity before the first login.", "",
                  "Use the existing OMP client private key matching one of these supplied public-key fingerprints:", ""]
        lines.extend("- `" + fingerprint + "`" for fingerprint in report["client_key_fingerprints"])
        lines += ["", "Known-host entries to place in a dedicated client known_hosts file:", "", "```text"]
        lines.extend(address + " " + ssh["host_key"] for address in report.get("ipv4", []))
        lines += ["```", "", "Connect from the OMP machine using that private key and the prepared known_hosts file:", "", "```bash"]
        if report.get("ipv4"):
            lines.append(f"ssh -i /path/to/OMP_PRIVATE_KEY -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/path/to/voicechat-{report['ctid']}-known_hosts {report['ssh_user']}@{report['ipv4'][0]}")
        lines += ["```", "", "After connecting, record `id` and `sudo -n true`. Client authentication is still pending until this succeeds.", ""]
    lines += ["## Observed checks", ""]
    lines.extend(f"- {name}: `{value}`" for name, value in report["checks"].items())
    if report.get("error"):
        lines += ["", "Failure: " + report["error"]]
    lines += ["", "## OMP work", "",
              "This is the owner's explicitly authorized GPU-test LXC. Preserve the VM for source/package and destructive lifecycle tests.",
              "Reconcile the current project checkout with the published integration history before making application changes.",
              "Run GPU runtime preparation and non-destructive hardware/integration checks here. The application foundation is already installed.",
              "The shared /opt/models mount contains retained models and media; only the scoped gpu-tests namespace was used for the storage probe.",
              "Read /opt/voicechat/current/docs/GPU-TEST-LXC.md and the installed runtime instructions before starting.", "",
              "```bash", "sudo bash /opt/voicechat/current/scripts/prepare-runtime.sh --jobs 4 --install-service",
              "sudo python3 /opt/voicechat/current/scripts/prepare-stt.py --jobs 4 --threads 4 --install-service", "```", "",
              "Adjust jobs/threads to actual allocation. Configure the existing local LLM and trusted LAN HTTPS separately.",
              "Physical-device enumeration is not an inference benchmark. Keep client login, real inference and listening evidence distinct.", "",
              "## Pending", ""]
    lines.extend("- " + item for item in report["pending"])
    lines += ["", "## Private diagnostics", ""]
    lines.extend("- `" + path + "`" for path in report["logs"])
    return "\n".join(lines) + "\n"


def write_handoff(report):
    report["log_files_present"] = {name: Path(name).is_file() and not Path(name).is_symlink() for name in report["logs"]}
    data = json.dumps(report, indent=2) + "\n"
    markdown = handoff_markdown(report)
    # Root reads this receipt later; never place its authority in the voice-owned
    # /var/lib/voicechat directory, where the service user can replace names.
    root_directory(REPORT_PATH.parent)
    atomic_text(REPORT_PATH, data)
    atomic_text(REPORT_PATH.with_suffix(".md"), markdown)


def environment_preflight():
    if os.geteuid() != 0 or Path("/etc/pve").exists():
        raise RuntimeError("Run this helper as root only inside the owned Ubuntu guest, never on Proxmox")
    values = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
    if values.get("ID", "").strip('"') != "ubuntu" or values.get("VERSION_ID", "").strip('"') != "24.04":
        raise RuntimeError("This GPU-test helper requires Ubuntu24.04")
    if not Path("/run/systemd/system").is_dir() or not Path("/opt/voicechat/current/scripts/lifecycle.py").is_file():
        raise RuntimeError("The installed VoiceChat foundation and running systemd are required")
    root_directory(Path("/etc/voicechat"))
    root_directory(LOG_DIR, create=True, mode=0o700)
    account = pwd.getpwnam("voice")
    if account.pw_uid == 0 or account.pw_gid == 0:
        raise RuntimeError("The voice service identity must remain unprivileged")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true", help="Refresh current readiness without changing accounts/packages/SSH configuration")
    args = parser.parse_args(argv)
    environment_preflight()
    info = args.config.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077 or info.st_size > 131072:
        raise RuntimeError("Access profile must be a bounded private root-owned regular file")
    profile = validate_profile(json.loads(args.config.read_text()))
    try:
        pwd.getpwnam(profile["ssh_user"])
        exists = True
    except KeyError:
        exists = False
    if args.verify_only and not STATE_PATH.exists():
        raise RuntimeError("Verify-only requires the existing owned SSH preparation record")
    record = read_owned_state(STATE_PATH, profile, exists)
    if not args.verify_only:
        atomic_text(STATE_PATH, json.dumps(record, indent=2) + "\n")
    report = base_report(profile)
    stage = "packages"
    event("initialization", ctid=profile["ctid"], identity=profile["identity"], source_revision=profile["source_revision"],
          ssh_user=profile["ssh_user"], client_key_fingerprints=profile["client_key_fingerprints"])
    try:
        if not args.verify_only:
            env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
            run(["apt-get", "-o", "Acquire::Retries=3", "-o", "Acquire::http::Timeout=30", "-o", "Acquire::https::Timeout=30", "update"], timeout=600, env=env)
            run(["apt-get", "-y", "--no-install-recommends", "-o", "Acquire::Retries=3", "-o", "DPkg::Lock::Timeout=120", "install",
                 "openssh-server", "openssh-client", "sudo", "mesa-vulkan-drivers", "vulkan-tools", "pciutils", "git",
                 "python3-venv", "build-essential", "cmake", "ninja-build", "pkg-config"], timeout=1800, env=env)
        validate_profile(profile, verify_openssh=True)
        report["checks"][stage] = "not_modified_verify_only" if args.verify_only else "passed"
        stage = "account"
        account = verify_account(profile, record) if args.verify_only else ensure_account(profile, record)
        report["checks"][stage] = "passed"
        report["account"] = {"uid": account.pw_uid, "gid": account.pw_gid,
                             "supplementary_groups": run(["id", profile["ssh_user"]]).stdout.strip()}
        stage = "ssh_configuration_and_service"
        report["ssh"] = verify_ssh(profile) if args.verify_only else configure_ssh(profile)
        report["checks"][stage] = "passed"
        stage = "lan_address"
        report["ipv4"] = guest_addresses()
        ssh_banner(report["ipv4"][0])
        report["ssh"]["guest_lan_address_banner"] = "SSH-2.0"
        report["checks"][stage] = "passed"
        stage = "model_store"
        report["storage"] = verify_store(profile)
        report["checks"][stage] = "passed"
        stage = "physical_gpu_access"
        report["gpu"] = verify_gpu(profile)
        report["checks"][stage] = "passed"
        report.update(status="ready_for_omp", finished_utc=utc_now())
        if not args.verify_only:
            record["phase"] = "ready_for_omp"
            atomic_text(STATE_PATH, json.dumps(record, indent=2) + "\n")
        write_handoff(report)
        event("complete", status=report["status"], report=str(REPORT_PATH), pending=report["pending"])
    except BaseException as exc:
        report["checks"][stage] = "failed"
        report.update(status="failed", finished_utc=utc_now(), failed_stage=stage, error=str(exc))
        write_handoff(report)
        event("failed", stage=stage, error=str(exc), report=str(REPORT_PATH))
        raise


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"GPU-test guest setup stopped: {error}. Partial configuration and private diagnostics were retained.", file=sys.stderr)
        sys.exit(1)
