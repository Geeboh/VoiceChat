#!/usr/bin/env python3
"""Prepare a dedicated OMP key inside an existing client LXC; export public data.

The Proxmox host never opens the client private key. Only the source-controlled
client program below, delivered through pct stdin, may create or derive that key.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import errno
import fcntl
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
MANAGER = "Geeboh/VoiceChat OMP client key"
MAX_OUTPUT = 65536
RECEIPT_FIELDS = {"schema_version", "client_ctid", "client_user", "target_ctid", "private_key_path",
                  "public_key_sha256", "client_key_fingerprints", "public_key_path"}


class KeyErrorSafe(RuntimeError):
    """Only fixed, non-secret messages cross the client/host boundary."""


def public_key_info(text):
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_OUTPUT or "\x00" in text:
        raise KeyErrorSafe("Invalid public-key input")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) != 1 or "PRIVATE KEY" in text:
        raise KeyErrorSafe("Expected one Ed25519 public key")
    parts = lines[0].split(None, 2)
    if len(parts) < 2 or parts[0] != "ssh-ed25519":
        raise KeyErrorSafe("Expected one plain Ed25519 public key without options")
    try:
        blob = base64.b64decode(parts[1], validate=True)
        prefix = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32)
        if len(blob) != len(prefix) + 32 or not blob.startswith(prefix):
            raise ValueError("wire format")
    except (ValueError, binascii.Error):
        raise KeyErrorSafe("Malformed Ed25519 public key") from None
    canonical = "ssh-ed25519 " + base64.b64encode(blob).decode("ascii") + "\n"
    return {"public_key": canonical, "public_key_sha256": hashlib.sha256(canonical.encode("ascii")).hexdigest(),
            "client_key_fingerprints": ["SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")]}


def checked_path(value):
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise KeyErrorSafe("Managed paths must be absolute and contain no parent traversal")
    return path


def secure_directory(path, *, owner_uid=0, create=False, allow_missing=False, private=False):
    """Check every parent before creating only explicitly requested directories."""
    path = checked_path(path)
    for current in [*reversed(path.parents), path]:
        try:
            info = current.lstat()
        except FileNotFoundError:
            if create:
                try:
                    current.mkdir(mode=0o700)
                except FileExistsError:
                    pass
                info = current.lstat()
            elif allow_missing:
                return False
            else:
                raise KeyErrorSafe("A managed parent directory is missing") from None
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in {0, owner_uid}
                or info.st_mode & 0o022):
            raise KeyErrorSafe("A managed parent is not a real owner-controlled directory")
    if path.lstat().st_uid != owner_uid or (private and stat.S_IMODE(path.lstat().st_mode) != 0o700):
        raise KeyErrorSafe("Managed directory ownership or private permissions do not match")
    return True


def read_regular(path, *, owner_uid=0, private=True, limit=MAX_OUTPUT):
    """Read public metadata only. Never call this on the private-key path."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner_uid or info.st_nlink != 1
                or info.st_mode & (0o077 if private else 0o022) or info.st_size > limit):
            raise KeyErrorSafe("Managed metadata must be a bounded, owned, regular file with safe permissions")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise KeyErrorSafe("Managed metadata exceeds its size limit")
    return data


def create_file(path, data):
    """Atomic create-if-absent; an existing destination is never overwritten."""
    path = Path(path)
    fd, name = tempfile.mkstemp(prefix=".voicechat-key-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(name, path, follow_symlinks=False)
    finally:
        Path(name).unlink(missing_ok=True)


def replace_marker(path, marker, *, owner_uid=0):
    read_regular(path, owner_uid=owner_uid)
    fd, name = tempfile.mkstemp(prefix=".voicechat-marker-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(marker, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def directory_lock(path, *, timeout=30):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except OSError as exc:
                if exc.errno not in {errno.EACCES, errno.EAGAIN}:
                    raise
                if time.monotonic() >= deadline:
                    raise KeyErrorSafe("Another key preparation is still running") from None
                time.sleep(0.1)
    except BaseException:
        os.close(fd)
        raise


def keygen(arguments):
    executable = "/usr/bin/ssh-keygen"
    if not os.access(executable, os.X_OK):
        raise KeyErrorSafe("OpenSSH client tools are missing inside the client LXC; nothing was installed")
    try:
        result = subprocess.run([executable, *arguments], capture_output=True, text=True,
                                stdin=subprocess.DEVNULL, timeout=30, check=False)
    except subprocess.TimeoutExpired:
        raise KeyErrorSafe("Client ssh-keygen exceeded its 30-second limit") from None
    if result.returncode != 0 or len(result.stdout.encode("utf-8")) > MAX_OUTPUT:
        raise KeyErrorSafe("Client ssh-keygen failed; existing key material was preserved")
    return result.stdout


def prepare_client_pair(home, target_ctid, expected_sha256=None, *, owner_uid=0):
    """Client-only operation. Tests supply a private temporary home inside the VM."""
    home = checked_path(home)
    key_dir = home / ".ssh" / "voicechat" / ("ct-" + str(target_ctid))
    private_path = key_dir / "id_ed25519"
    public_path = key_dir / "id_ed25519.pub"
    marker_path = key_dir / "managed.json"
    exists = secure_directory(key_dir, owner_uid=owner_uid, allow_missing=True, private=True)
    if expected_sha256 and (not exists or not os.path.lexists(private_path)):
        raise KeyErrorSafe("Frozen client key is missing; refusing to generate a replacement")
    created_directory = False
    if not exists:
        secure_directory(key_dir.parent, owner_uid=owner_uid, create=True, private=True)
        try:
            key_dir.mkdir(mode=0o700)
            created_directory = True
        except FileExistsError:
            pass
    secure_directory(key_dir, owner_uid=owner_uid, private=True)
    lock = directory_lock(key_dir)
    try:
        identity = {"schema_version": 1, "manager": MANAGER, "client_user": "root",
                    "target_ctid": target_ctid, "private_key_path": str(private_path)}
        if not os.path.lexists(marker_path):
            if not created_directory or list(key_dir.iterdir()):
                raise KeyErrorSafe("Existing client key directory is unowned; refusing adoption")
            marker = {**identity, "phase": "creating", "public_key_sha256": None}
            create_file(marker_path, (json.dumps(marker, sort_keys=True) + "\n").encode())
        else:
            try:
                marker = json.loads(read_regular(marker_path, owner_uid=owner_uid))
            except (UnicodeError, ValueError):
                raise KeyErrorSafe("Client key ownership marker is invalid") from None
            if (not isinstance(marker, dict) or set(marker) != {*identity, "phase", "public_key_sha256"}
                    or any(marker.get(name) != value for name, value in identity.items())
                    or marker.get("phase") not in {"creating", "ready"}
                    or (marker["phase"] == "creating" and marker["public_key_sha256"] is not None)
                    or (marker["phase"] == "ready" and not re.fullmatch(r"[0-9a-f]{64}", str(marker["public_key_sha256"])) )):
                raise KeyErrorSafe("Client key directory is owned by a different or invalid preparation")
        has_private, has_public = os.path.lexists(private_path), os.path.lexists(public_path)
        if not has_private and has_public:
            raise KeyErrorSafe("Client has a public-only key; refusing private-key replacement")
        if not has_private and (expected_sha256 or marker["phase"] == "ready"):
            raise KeyErrorSafe("Previously recorded client private key is missing; refusing replacement")
        generated = False
        if not has_private:
            if set(item.name for item in key_dir.iterdir()) != {"managed.json"}:
                raise KeyErrorSafe("Unexpected files exist in the managed client key directory")
            keygen(["-q", "-t", "ed25519", "-N", "", "-C", "", "-f", str(private_path)])
            generated = True
        private_stat = private_path.lstat()
        if (not stat.S_ISREG(private_stat.st_mode) or private_stat.st_uid != owner_uid
                or private_stat.st_nlink != 1 or stat.S_IMODE(private_stat.st_mode) != 0o600):
            raise KeyErrorSafe("Client private key is not an owned regular file with mode 0600")
        derived = public_key_info(keygen(["-y", "-P", "", "-f", str(private_path)]))
        for expected in (expected_sha256, marker["public_key_sha256"]):
            if expected and expected != derived["public_key_sha256"]:
                raise KeyErrorSafe("Client key differs from the frozen identity; nothing was exported")
        had_public = os.path.lexists(public_path)
        if had_public:
            observed = public_key_info(read_regular(public_path, owner_uid=owner_uid, private=False).decode("utf-8"))
            if observed != derived:
                raise KeyErrorSafe("Client public and private keys do not match; existing files were preserved")
        else:
            create_file(public_path, derived["public_key"].encode("ascii"))
        if generated:
            public_path.chmod(0o600)
        ready = {**identity, "phase": "ready", "public_key_sha256": derived["public_key_sha256"]}
        if marker != ready:
            replace_marker(marker_path, ready, owner_uid=owner_uid)
        return {"schema_version": 1, "client_user": "root", "target_ctid": target_ctid,
                "private_key_path": str(private_path), **derived,
                "action": "created" if generated else ("reused" if had_public else "recovered_public")}
    finally:
        os.close(lock)


def client_entry(request):
    try:
        if os.geteuid() != 0:
            raise KeyErrorSafe("Client key preparation must run as root inside the client LXC")
        os.umask(0o077)
        result = prepare_client_pair(Path("/root"), request["target_ctid"], request.get("expected_sha256"))
        print(json.dumps(result, sort_keys=True), flush=True)
    except KeyErrorSafe as exc:
        print(json.dumps({"error": str(exc)}), flush=True)
        raise SystemExit(1)
    except Exception:
        print(json.dumps({"error": "Client key filesystem or command operation failed; partial state was preserved"}), flush=True)
        raise SystemExit(1)


def client_program(target_ctid, expected_sha256):
    imports = "import base64, binascii, errno, fcntl, hashlib, json, os, re, stat, struct, subprocess, tempfile, time\nfrom pathlib import Path\n"
    selected = (KeyErrorSafe, public_key_info, checked_path, secure_directory, read_regular, create_file,
                replace_marker, directory_lock, keygen, prepare_client_pair, client_entry)
    code = imports + "MANAGER = " + repr(MANAGER) + "\nMAX_OUTPUT = " + str(MAX_OUTPUT) + "\n\n"
    code += "\n\n".join(inspect.getsource(item) for item in selected)
    request = json.dumps({"target_ctid": target_ctid, "expected_sha256": expected_sha256})
    return code + "\nclient_entry(json.loads(" + repr(request) + "))\n"


def bounded_command(argv, *, program=None, timeout=120):
    """Bound both output streams and wall time without echoing transport output."""
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE if program is not None else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    streams = {"stdout": bytearray(), "stderr": bytearray()}
    started = time.monotonic()
    last_notice = started
    payload = memoryview(program.encode("utf-8")) if program is not None else None
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ, "stdout")
            selector.register(proc.stderr, selectors.EVENT_READ, "stderr")
            if payload is not None:
                os.set_blocking(proc.stdin.fileno(), False)
                selector.register(proc.stdin, selectors.EVENT_WRITE, "stdin")
            while selector.get_map():
                if time.monotonic() - started >= timeout:
                    raise KeyErrorSafe("Client transport exceeded its time limit")
                for key, _ in selector.select(timeout=0.25):
                    if key.data == "stdin":
                        try:
                            written = os.write(key.fileobj.fileno(), payload[:8192])
                            payload = payload[written:]
                        except BrokenPipeError:
                            payload = memoryview(b"")
                        if not payload:
                            selector.unregister(key.fileobj)
                            key.fileobj.close()
                        continue
                    chunk = os.read(key.fileobj.fileno(), 8192)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    if len(streams[key.data]) + len(chunk) > MAX_OUTPUT:
                        raise KeyErrorSafe("Client transport output exceeded 64 KiB")
                    streams[key.data].extend(chunk)
                if time.monotonic() - last_notice >= 20:
                    print("[omp-client-key] Waiting for the existing client LXC...", file=sys.stderr, flush=True)
                    last_notice = time.monotonic()
        proc.wait(timeout=max(0.1, timeout - (time.monotonic() - started)))
        return proc.returncode, bytes(streams["stdout"]), bytes(streams["stderr"])
    except BaseException:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=2)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=2)
        raise
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()


def validate_client_result(raw, target_ctid, expected_sha256=None):
    if len(raw) > MAX_OUTPUT:
        raise KeyErrorSafe("Client result exceeds 64 KiB")
    try:
        result = json.loads(raw)
    except (UnicodeError, ValueError):
        raise KeyErrorSafe("Client returned invalid public metadata") from None
    required = {"schema_version", "client_user", "target_ctid", "private_key_path", "public_key",
                "public_key_sha256", "client_key_fingerprints", "action"}
    if (not isinstance(result, dict) or set(result) != required or type(result["schema_version"]) is not int
            or result["schema_version"] != 1 or result["client_user"] != "root"
            or type(result["target_ctid"]) is not int or result["target_ctid"] != target_ctid
            or result["private_key_path"] != f"/root/.ssh/voicechat/ct-{target_ctid}/id_ed25519"
            or result["action"] not in {"created", "reused", "recovered_public"}):
        raise KeyErrorSafe("Client public metadata does not match the requested scope")
    keys = public_key_info(result["public_key"])
    if any(result[name] != value for name, value in keys.items()):
        raise KeyErrorSafe("Client public-key identity metadata is inconsistent")
    if expected_sha256 and result["public_key_sha256"] != expected_sha256:
        raise KeyErrorSafe("Client public key differs from the frozen identity")
    return result


def validate_receipt(receipt, client_ctid, target_ctid, public_path):
    if (not isinstance(receipt, dict) or set(receipt) != RECEIPT_FIELDS
            or type(receipt["schema_version"]) is not int or receipt["schema_version"] != 1
            or type(receipt["client_ctid"]) is not int or receipt["client_ctid"] != client_ctid
            or type(receipt["target_ctid"]) is not int or receipt["target_ctid"] != target_ctid
            or receipt["client_user"] != "root" or client_ctid == target_ctid
            or receipt["private_key_path"] != f"/root/.ssh/voicechat/ct-{target_ctid}/id_ed25519"
            or receipt["public_key_path"] != str(public_path)
            or not re.fullmatch(r"[0-9a-f]{64}", str(receipt["public_key_sha256"]))
            or not isinstance(receipt["client_key_fingerprints"], list) or len(receipt["client_key_fingerprints"]) != 1
            or not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", str(receipt["client_key_fingerprints"][0]))):
        raise KeyErrorSafe("Existing client receipt does not match the requested identity and paths")
    return receipt


def inspect_outputs(public_path, receipt_path, client_ctid, target_ctid, expected_sha256=None, *, owner_uid=0):
    for path in (public_path, receipt_path):
        secure_directory(path.parent, owner_uid=owner_uid, allow_missing=True)
    observed_key = None
    prior_receipt = None
    digests = {expected_sha256} if expected_sha256 else set()
    if os.path.lexists(public_path):
        observed_key = public_key_info(read_regular(public_path, owner_uid=owner_uid).decode("utf-8"))
        digests.add(observed_key["public_key_sha256"])
    if os.path.lexists(receipt_path):
        prior_receipt = validate_receipt(json.loads(read_regular(receipt_path, owner_uid=owner_uid)), client_ctid, target_ctid, public_path)
        digests.add(prior_receipt["public_key_sha256"])
        if observed_key and observed_key["client_key_fingerprints"] != prior_receipt["client_key_fingerprints"]:
            raise KeyErrorSafe("Existing public export and client receipt disagree")
    if len(digests) > 1:
        raise KeyErrorSafe("Existing public export, receipt or frozen plan identifies a different key")
    return next(iter(digests), None), prior_receipt


def publish_outputs(public_path, receipt_path, keys, receipt, *, owner_uid=0):
    """Never replace an existing public export or receipt, even on a racing writer."""
    for path in (public_path, receipt_path):
        secure_directory(path.parent, owner_uid=owner_uid, create=True)
    for path, data in ((public_path, keys["public_key"].encode("ascii")),
                       (receipt_path, (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("utf-8"))):
        if not os.path.lexists(path):
            try:
                create_file(path, data)
            except FileExistsError:
                pass
        observed = read_regular(path, owner_uid=owner_uid)
        matches = (public_key_info(observed.decode("utf-8")) == keys if path == public_path else json.loads(observed) == receipt)
        if not matches:
            raise KeyErrorSafe("Existing host output differs; nothing at that destination was overwritten")


def prepare_on_host(client_ctid, target_ctid, public_path, receipt_path, expected_sha256=None, *, owner_uid=0, transport=bounded_command):
    public_path, receipt_path = checked_path(public_path), checked_path(receipt_path)
    if public_path == receipt_path:
        raise KeyErrorSafe("Public key and receipt must use different paths")
    expected_sha256, _ = inspect_outputs(public_path, receipt_path, client_ctid, target_ctid, expected_sha256, owner_uid=owner_uid)
    print("[omp-client-key] Checking the existing client LXC", file=sys.stderr, flush=True)
    rc, status, _ = transport(["pct", "status", str(client_ctid)], timeout=30)
    if rc != 0 or status.decode("utf-8", "replace").strip() != "status: running":
        raise KeyErrorSafe("OMP client LXC is not running; it was not started or changed")
    print("[omp-client-key] Preparing the dedicated key inside the client LXC", file=sys.stderr, flush=True)
    rc, raw, _ = transport(["pct", "exec", str(client_ctid), "--", "python3", "-I", "-"],
                           program=client_program(target_ctid, expected_sha256), timeout=120)
    if rc != 0:
        # A controlled client failure is useful; never echo arbitrary transport output.
        try:
            error = json.loads(raw)
        except (UnicodeError, ValueError):
            error = None
        known_errors = {"Frozen client key is missing; refusing to generate a replacement",
                        "Client has a public-only key; refusing private-key replacement",
                        "Previously recorded client private key is missing; refusing replacement",
                        "Client public and private keys do not match; existing files were preserved",
                        "Client key differs from the frozen identity; nothing was exported",
                        "Existing client key directory is unowned; refusing adoption",
                        "Another key preparation is still running",
                        "OpenSSH client tools are missing inside the client LXC; nothing was installed",
                        "Invalid public-key input",
                        "Expected one Ed25519 public key",
                        "Expected one plain Ed25519 public key without options",
                        "Malformed Ed25519 public key",
                        "Managed paths must be absolute and contain no parent traversal",
                        "A managed parent directory is missing",
                        "A managed parent is not a real owner-controlled directory",
                        "Managed directory ownership or private permissions do not match",
                        "Managed metadata must be a bounded, owned, regular file with safe permissions",
                        "Managed metadata exceeds its size limit",
                        "Client ssh-keygen exceeded its 30-second limit",
                        "Client ssh-keygen failed; existing key material was preserved",
                        "Client key ownership marker is invalid",
                        "Client key directory is owned by a different or invalid preparation",
                        "Unexpected files exist in the managed client key directory",
                        "Client private key is not an owned regular file with mode 0600",
                        "Client key preparation must run as root inside the client LXC",
                        "Client key filesystem or command operation failed; partial state was preserved"}
        if isinstance(error, dict) and set(error) == {"error"} and isinstance(error["error"], str) and error["error"] in known_errors:
            raise KeyErrorSafe(error["error"])
        raise KeyErrorSafe("Client key preparation failed; no host key export was replaced and client state was preserved")
    result = validate_client_result(raw, target_ctid, expected_sha256)
    keys = public_key_info(result["public_key"])
    receipt = {"schema_version": 1, "client_ctid": client_ctid, "client_user": "root", "target_ctid": target_ctid,
               "private_key_path": result["private_key_path"], "public_key_sha256": keys["public_key_sha256"],
               "client_key_fingerprints": keys["client_key_fingerprints"], "public_key_path": str(public_path)}
    # Recheck after the client operation, before any host publication.
    inspect_outputs(public_path, receipt_path, client_ctid, target_ctid, keys["public_key_sha256"], owner_uid=owner_uid)
    print("[omp-client-key] Publishing public key and private metadata receipt (" + result["action"] + ")", file=sys.stderr, flush=True)
    publish_outputs(public_path, receipt_path, keys, receipt, owner_uid=owner_uid)
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-ctid", required=True, type=int)
    parser.add_argument("--target-ctid", required=True, type=int)
    parser.add_argument("--public-key", required=True, type=Path)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--expected-sha256")
    args = parser.parse_args(argv)
    if os.geteuid() != 0 or not Path("/etc/pve/lxc").is_dir() or shutil.which("pct") is None:
        parser.error("Run this helper as root on the Proxmox node")
    if (not 100 <= args.client_ctid <= 999999999 or not 100 <= args.target_ctid <= 999999999
            or args.client_ctid == args.target_ctid):
        parser.error("Use distinct valid client and target CT IDs")
    if args.expected_sha256 and not re.fullmatch(r"[0-9a-f]{64}", args.expected_sha256):
        parser.error("Expected SHA256 must be 64 lowercase hexadecimal characters")
    os.umask(0o077)
    try:
        receipt = prepare_on_host(args.client_ctid, args.target_ctid, args.public_key, args.receipt, args.expected_sha256)
        print(json.dumps(receipt, sort_keys=True), flush=True)
        return 0
    except (KeyErrorSafe, OSError, ValueError, subprocess.SubprocessError) as exc:
        # OSError/JSON diagnostics may contain input text; report only controlled messages.
        message = str(exc) if isinstance(exc, KeyErrorSafe) else "Filesystem or transport operation failed; existing key material was preserved"
        print("[omp-client-key] FAILED: " + message, file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
