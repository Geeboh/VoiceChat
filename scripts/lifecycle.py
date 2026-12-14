#!/usr/bin/env python3
"""VoiceChat guest lifecycle. Fixed managed paths; user data survives uninstall."""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import grp
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import pwd
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

REPOSITORY = "Geeboh/VoiceChat"
MARKER = "# Managed by Geeboh/VoiceChat"
OWNED_UNITS = ("voicechat.service", "voicechat-tts.service", "voicechat-tts-base.service",
               "voicechat-stt.service", "voicechat-https.service")


class LifecycleError(RuntimeError):
    pass


class Layout:
    """The prefix exists for isolated tests; the public CLI always uses /."""
    def __init__(self, root: Path = Path("/")):
        self.root = root
        self.base = root / "opt/voicechat"
        self.releases = self.base / "releases"
        self.current = self.base / "current"
        self.previous = self.base / "previous"
        self.marker = self.base / "managed.json"
        self.config_dir = root / "etc/voicechat"
        self.config = self.config_dir / "config.json"
        self.state = root / "var/lib/voicechat"
        self.models = root / "opt/models"
        self.namespace = self.models / "voice-chat"
        self.assets = self.namespace / "voicechat-assets"
        self.units = root / "etc/systemd/system"
        self.ctl = root / "usr/local/bin/voicechatctl"
        self.proxy = root / "etc/apt/apt.conf.d/90voicechat-proxy"
        self.log_dir = root / "var/log/voicechat"


def log(stage: str, message: str, layout: Layout | None = None) -> None:
    event = {"utc": dt.datetime.now(dt.timezone.utc).isoformat(), "stage": stage, "message": message}
    print(json.dumps(event), flush=True)
    if layout and layout.log_dir.is_dir():
        with (layout.log_dir / "lifecycle.jsonl").open("a", encoding="utf-8") as output:
            output.write(json.dumps(event) + "\n")


def run(argv: list[str], *, timeout: int = 180, check: bool = True,
        env: dict | None = None, capture: bool = False) -> subprocess.CompletedProcess:
    result = subprocess.run(argv, timeout=timeout, check=False, text=True,
                            capture_output=capture, env=env)
    if check and result.returncode:
        raise LifecycleError(f"Command failed ({result.returncode}): {' '.join(argv)}")
    return result


def atomic_text(path: Path, content: str, mode: int = 0o644) -> None:
    if path.is_symlink():
        raise LifecycleError(f"Refusing symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".voicechat-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def atomic_link(path: Path, target: Path) -> None:
    if path.exists() and not path.is_symlink():
        raise LifecycleError(f"Expected managed symlink, found another entry: {path}")
    temp = path.with_name(f".{path.name}-{secrets.token_hex(6)}")
    os.symlink(target, temp)
    try:
        os.replace(temp, path)
    finally:
        if temp.is_symlink():
            temp.unlink()


def reject_link_components(path: Path) -> None:
    for part in (path, *path.parents):
        if part.is_symlink():
            raise LifecycleError(f"Unexpected symlink in managed path: {part}")


def validate_revision(revision: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise LifecycleError("The source revision must be a full lowercase Git commit SHA.")
    return revision


def verify_source(source: Path) -> dict[str, str]:
    reject_link_components(source)
    manifest = source / "MANIFEST.sha256"
    if not manifest.is_file() or manifest.is_symlink():
        raise LifecycleError("Source has no regular MANIFEST.sha256.")
    expected: dict[str, str] = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match:
            raise LifecycleError("Malformed source manifest.")
        digest, name = match.groups()
        rel = PurePosixPath(name)
        if (rel.is_absolute() or ".." in rel.parts or name in expected or
                name in {"MANIFEST.sha256", ".voicechat-source-revision", ".voicechat-installed.json"}):
            raise LifecycleError(f"Unsafe manifest path: {name}")
        target = source.joinpath(*rel.parts)
        reject_link_components(target)
        if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise LifecycleError(f"Source checksum mismatch: {name}")
        expected[name] = digest
    all_files = set()
    for path in source.rglob("*"):
        if path.is_symlink() or (not path.is_file() and not path.is_dir()):
            raise LifecycleError(f"Non-regular source entry: {path}")
        if path.is_file():
            all_files.add(str(path.relative_to(source)))
    allowed = {"MANIFEST.sha256", ".voicechat-source-revision", ".voicechat-installed.json"}
    if all_files - allowed != set(expected):
        raise LifecycleError("Source manifest does not cover exactly the packaged files.")
    for name in ("bootstrap.sh", "scripts/lifecycle.py", "src/voicechat/__main__.py",
                 "config/config.example.json", "deploy/systemd/voicechat.service"):
        if name not in expected:
            raise LifecycleError(f"Required package file is missing: {name}")
    return expected


def managed(layout: Layout, *, required: bool = True) -> bool:
    reject_link_components(layout.base)
    if not layout.marker.exists():
        if required:
            raise LifecycleError("No managed VoiceChat installation found.")
        if layout.base.exists() and any(layout.base.iterdir()):
            raise LifecycleError("/opt/voicechat exists without the ownership marker; refusing to adopt it.")
        return False
    reject_link_components(layout.marker)
    try:
        value = json.loads(layout.marker.read_text())
    except (OSError, ValueError) as error:
        raise LifecycleError("Invalid managed installation marker.") from error
    if value.get("repository") != REPOSITORY or value.get("schema") != 1:
        raise LifecycleError("Installation marker belongs to another application/version.")
    if layout.marker.stat().st_uid != 0 and layout.root == Path("/"):
        raise LifecycleError("Installation marker must be owned by root.")
    if layout.root == Path("/"):
        for path in (layout.base, layout.marker):
            info = path.stat()
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise LifecycleError(f"Managed code path must be root-owned and not group/world writable: {path}")
    return True


def release_target(link: Path, layout: Layout) -> Path | None:
    if not link.is_symlink():
        if link.exists():
            raise LifecycleError(f"Expected a managed symlink: {link}")
        return None
    target = Path(os.readlink(link))
    if not target.is_absolute():
        target = link.parent / target
    if target.parent != layout.releases or not re.fullmatch(r"[0-9a-f]{40}", target.name):
        raise LifecycleError(f"Release link leaves the managed releases directory: {link}")
    reject_link_components(target)
    if not target.is_dir():
        raise LifecycleError(f"Missing release target: {target}")
    return target


def ensure_guest(layout: Layout) -> None:
    if os.geteuid() != 0:
        raise LifecycleError("Run guest installation/maintenance as root or with sudo.")
    if (layout.root / "etc/pve").exists():
        raise LifecycleError("This is the Proxmox host. Use bootstrap.sh proxmox, or enter the Ubuntu guest first.")
    values = {}
    for line in (layout.root / "etc/os-release").read_text().splitlines():
        key, separator, value = line.partition("=")
        if separator:
            values[key] = value.strip('"')
    if values.get("ID") != "ubuntu" or values.get("VERSION_ID") != "24.04":
        raise LifecycleError("This bootstrap supports Ubuntu 24.04 guests.")
    if not (layout.root / "run/systemd/system").is_dir():
        raise LifecycleError("systemd is not running. Finish the LXC boot/nesting setup before installation.")


def validate_proxy(value: str) -> str:
    url = urllib.parse.urlsplit(value)
    try:
        port = url.port
    except ValueError as error:
        raise LifecycleError("Invalid proxy port.") from error
    if (url.scheme != "http" or not url.hostname or url.username or url.password or
            url.path not in ("", "/") or url.query or url.fragment or
            any(c in value for c in '\n\r"\\') or (port is not None and not 1 <= port <= 65535)):
        raise LifecycleError("APT proxy must be an HTTP origin without credentials, path, query, or fragment.")
    return value.rstrip("/")


def packages(layout: Layout, proxy: str | None, skip: bool) -> None:
    if proxy:
        value = validate_proxy(proxy)
        reject_link_components(layout.proxy)
        if layout.proxy.exists() and "// Managed by Geeboh/VoiceChat" not in layout.proxy.read_text():
            raise LifecycleError("APT proxy path exists but is not managed by VoiceChat.")
        atomic_text(layout.proxy, f'// {MARKER[2:]}\nAcquire::http::Proxy "{value}";\nAcquire::https::Proxy "DIRECT";\n')
    if skip:
        log("packages", "Package installation skipped by explicit option.", layout)
        return
    env = os.environ.copy()
    env["DEBIAN_FRONTEND"] = "noninteractive"
    required = ["python3", "curl", "ca-certificates", "ffmpeg", "openssl"]
    options = ["-o", "Acquire::Retries=2", "-o", "Acquire::http::Timeout=20",
               "-o", "Acquire::https::Timeout=20", "-o", "DPkg::Lock::Timeout=120"]
    for attempt in range(1, 4):
        log("packages", f"APT index/download attempt {attempt}/3.", layout)
        try:
            run(["apt-get", *options, "update"], timeout=480, env=env)
            run(["apt-get", *options, "install", "--download-only", "-y", "--no-install-recommends",
                 *required], timeout=600, env=env)
            break
        except (LifecycleError, subprocess.TimeoutExpired) as error:
            log("package_fetch_failed", f"Attempt {attempt}/3: {error}", layout)
            if attempt == 3:
                raise LifecycleError(f"Package download failed: {error}. Check DHCP and proxy reachability before resuming.") from error
            time.sleep(3 * attempt)
    log("package_install", "Installing cached packages; unpacking and configuration can take up to one hour.", layout)
    try:
        run(["apt-get", *options, "install", "--no-download", "-y", "--no-install-recommends",
             *required], timeout=3600, env=env)
    except (LifecycleError, subprocess.TimeoutExpired) as error:
        raise LifecycleError(f"Package installation failed: {error}. Check for active apt/dpkg processes. "
                             "If dpkg reports an interrupted transaction, finish it with sudo dpkg --configure -a "
                             "inside the guest before rerunning install. Do not remove lock files.") from error


def ensure_account() -> tuple[int, int]:
    try:
        account = pwd.getpwnam("voice")
    except KeyError:
        try:
            group = grp.getgrnam("voice")
        except KeyError:
            run(["groupadd", "--system", "voice"])
            group = grp.getgrnam("voice")
        run(["useradd", "--system", "--no-user-group", "--gid", str(group.gr_gid),
             "--create-home", "--home-dir", "/var/lib/voicechat", "--shell", "/usr/sbin/nologin", "voice"])
        account = pwd.getpwnam("voice")
    if account.pw_uid == 0 or account.pw_gid == 0:
        raise LifecycleError("The existing voice account must not be root or use the root group.")
    try:
        render_group = grp.getgrnam("render")
    except KeyError:
        run(["groupadd", "--system", "render"])
        render_group = grp.getgrnam("render")
    if render_group.gr_gid in (0, 1000):
        raise LifecycleError("The render group must be separate from root and shared GID1000.")
    try:
        data_group = grp.getgrgid(1000).gr_name
    except KeyError:
        try:
            occupied = grp.getgrnam("host-data")
        except KeyError:
            occupied = None
        if occupied:
            raise LifecycleError("host-data exists with a different GID; refusing to renumber it.")
        run(["groupadd", "--gid", "1000", "host-data"])
        data_group = "host-data"
    run(["usermod", "-aG", f"render,{data_group}", "voice"])
    return account.pw_uid, account.pw_gid


def create_data_dirs(layout: Layout, uid: int, gid: int) -> None:
    for path in (layout.config_dir, layout.state, layout.models, layout.namespace, layout.assets):
        reject_link_components(path)
    if not layout.models.is_dir():
        raise LifecycleError("/opt/models is missing. Mount the shared models array before installation.")
    layout.config_dir.mkdir(parents=True, exist_ok=True, mode=0o750)
    os.chown(layout.config_dir, 0, gid)
    os.chmod(layout.config_dir, 0o750)
    for path, group, mode in ((layout.state, gid, 0o750), (layout.namespace, 1000, 0o2770), (layout.assets, 1000, 0o2770)):
        if not path.exists():
            path.mkdir(parents=True, mode=mode)
            os.chown(path, uid, group)
            os.chmod(path, mode)
        elif not path.is_dir():
            raise LifecycleError(f"Expected a directory: {path}")
    # Do not recursively chown or chmod shared data. Test the actual service account.
    for path in (layout.state, layout.assets):
        run(["runuser", "-u", "voice", "--", "test", "-w", str(path)])
        run(["runuser", "-u", "voice", "--", "test", "-x", str(path)])


def install_config(layout: Layout, source: Path, gid: int) -> None:
    reject_link_components(layout.config)
    if not layout.config.exists():
        config = json.loads((source / "config/config.example.json").read_text())
        config["access_token"] = secrets.token_urlsafe(32)
        config["state_dir"] = "/var/lib/voicechat"
        config["audio_dir"] = "/opt/models/voice-chat/voicechat-assets"
        atomic_text(layout.config, json.dumps(config, indent=2) + "\n", 0o640)
        os.chown(layout.config, 0, gid)
    else:
        # Existing configuration is user-managed. Do not migrate secrets/settings silently.
        info = layout.config.stat()
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise LifecycleError("Existing config must be root-owned and not group/world writable.")


def stage_release(layout: Layout, source: Path, revision: str) -> Path:
    revision = validate_revision(revision)
    entries = verify_source(source)
    target = layout.releases / revision
    if target.exists():
        verify_source(target)
        if (target / "MANIFEST.sha256").read_bytes() != (source / "MANIFEST.sha256").read_bytes():
            raise LifecycleError("An installed release with this revision has different contents.")
        return target
    layout.releases.mkdir(parents=True, exist_ok=True, mode=0o755)
    temp = Path(tempfile.mkdtemp(prefix=".stage-", dir=layout.releases))
    try:
        for name in sorted(set(entries) | {"MANIFEST.sha256"}):
            original, output = source / name, temp / name
            output.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
            shutil.copyfile(original, output)
            output.chmod(0o755 if original.stat().st_mode & 0o111 else 0o644)
        atomic_text(temp / ".voicechat-installed.json", json.dumps({
            "repository": REPOSITORY, "revision": revision,
            "installed_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        }, indent=2) + "\n")
        verify_source(temp)
        # mkdtemp starts at 0700. The service must traverse its immutable release.
        for directory in temp.rglob("*"):
            if directory.is_dir():
                directory.chmod(0o755)
        temp.chmod(0o755)
        os.rename(temp, target)
    except BaseException:
        shutil.rmtree(temp)
        raise
    return target


def app_check(target: Path, config: Path) -> None:
    run(["runuser", "-u", "voice", "--", "env", "PYTHONDONTWRITEBYTECODE=1",
         f"PYTHONPATH={target / 'src'}", "/usr/bin/python3", "-m", "voicechat",
         "--self-check", "--config", str(config)], timeout=45)


def health_url(config: Path) -> str:
    value = json.loads(config.read_text())
    port = value.get("listen_port", 8765)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise LifecycleError("Invalid configured app port.")
    host = value.get("listen_host", "127.0.0.1")
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise LifecycleError("The managed web service must bind loopback; use the HTTPS proxy for LAN access.")
    return f"http://{'[::1]' if host == '::1' else '127.0.0.1'}:{port}/health"


def wait_healthy(config: Path, timeout: float = 30) -> None:
    url = health_url(config)
    until = time.monotonic() + timeout
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.monotonic() < until:
        try:
            with opener.open(url, timeout=2) as response:
                data = json.loads(response.read(65536))
            if data.get("status") == "ok" and data.get("application") == "voicechat":
                return
        except (OSError, ValueError, urllib.error.URLError):
            pass
        time.sleep(0.5)
    raise LifecycleError("Web service did not become healthy; inspect journalctl -u voicechat. This health check does not certify a TTS/LLM backend.")


def ensure_owned_unit(path: Path) -> None:
    reject_link_components(path)
    if path.exists() and MARKER not in path.read_text(encoding="utf-8"):
        raise LifecycleError(f"Refusing to replace or remove an unowned unit: {path}")


def ensure_port_available(config: Path) -> None:
    value = json.loads(config.read_text())
    host = value.get("listen_host", "127.0.0.1")
    family = socket.AF_INET6 if host == "::1" else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("::1" if family == socket.AF_INET6 else "127.0.0.1", value.get("listen_port", 8765)))
        except OSError as error:
            raise LifecycleError("The configured web port is occupied while the managed service is inactive. Identify its owner; the installer will not terminate another process.") from error


def assert_no_mounts_under(path: Path) -> None:
    """A code directory must never become a route to deleting a mounted dataset."""
    mountinfo = Path("/proc/self/mountinfo")
    if not mountinfo.is_file():
        raise LifecycleError("Cannot inspect mount boundaries; refusing code removal.")
    for line in mountinfo.read_text().splitlines():
        fields = line.split()
        if len(fields) < 6:
            raise LifecycleError("Unexpected mountinfo record; refusing code removal.")
        mount = Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[4]))
        if mount == path or mount.is_relative_to(path):
            raise LifecycleError(f"Mounted filesystem under managed code; refusing recursive removal: {mount}")


def wait_managed_healthy(config: Path) -> None:
    wait_healthy(config)
    if run(["systemctl", "is-active", "voicechat.service"], check=False, capture=True).returncode:
        raise LifecycleError("A health response was seen, but the managed service is not active.")


def switch_release(layout: Layout, target: Path, start: bool) -> None:
    """Keep previous code/unit until a replacement passed self-check and web health."""
    old = release_target(layout.current, layout)
    old_previous = release_target(layout.previous, layout)
    unit = layout.units / "voicechat.service"
    ensure_owned_unit(unit)
    old_unit = unit.read_text() if unit.exists() else None
    enabled = run(["systemctl", "is-enabled", "voicechat.service"], check=False, capture=True).returncode == 0
    active = run(["systemctl", "is-active", "voicechat.service"], check=False, capture=True).returncode == 0
    app_check(target, layout.config)
    health_url(layout.config)
    if start and not active:
        ensure_port_available(layout.config)
    try:
        atomic_text(unit, (target / "deploy/systemd/voicechat.service").read_text())
        atomic_link(layout.current, target)
        if old and old != target:
            atomic_link(layout.previous, old)
        run(["systemctl", "daemon-reload"])
        if start:
            run(["systemctl", "enable", "voicechat.service"])
            run(["systemctl", "restart", "voicechat.service"])
            wait_managed_healthy(layout.config)
        elif active:
            run(["systemctl", "stop", "voicechat.service"])
    except BaseException as switch_error:
        run(["systemctl", "stop", "voicechat.service"], check=False)
        if not enabled:
            run(["systemctl", "disable", "voicechat.service"], check=False)
        if old:
            atomic_link(layout.current, old)
        elif layout.current.is_symlink():
            layout.current.unlink()
        if old_previous:
            atomic_link(layout.previous, old_previous)
        elif layout.previous.is_symlink():
            layout.previous.unlink()
        if old_unit is not None:
            atomic_text(unit, old_unit)
        elif unit.exists():
            unit.unlink()
        try:
            run(["systemctl", "daemon-reload"])
            if active and old:
                run(["systemctl", "start", "voicechat.service"])
                wait_managed_healthy(layout.config)
                log("recovered", f"Previous release {old.name} is active and web-healthy.", layout)
        except (LifecycleError, OSError, ValueError, subprocess.TimeoutExpired) as recovery_error:
            raise LifecycleError(f"Switch failed: {switch_error}. Service recovery also failed: {recovery_error}") from recovery_error
        raise


def install(layout: Layout, args: argparse.Namespace) -> None:
    existed = managed(layout, required=False)
    if args.command == "update" and not existed:
        raise LifecycleError("Update requires an existing managed installation; use install first.")
    if args.source_root is None:
        raise LifecycleError("Use bootstrap.sh install/update so the source commit is resolved and verified.")
    source = args.source_root.absolute()
    revision = args.revision
    if not revision:
        marker = source / ".voicechat-source-revision"
        revision = marker.read_text().strip() if marker.is_file() else ""
    validate_revision(revision)
    verify_source(source)
    if layout.ctl.is_symlink() or (layout.ctl.exists() and MARKER not in layout.ctl.read_text()):
        raise LifecycleError("/usr/local/bin/voicechatctl already exists and is not managed by VoiceChat.")
    if not existed:
        layout.base.mkdir(parents=True, exist_ok=True, mode=0o755)
        atomic_text(layout.marker, json.dumps({"repository": REPOSITORY, "schema": 1}) + "\n")
    layout.log_dir.mkdir(parents=True, exist_ok=True, mode=0o750)
    log("start", f"{args.command} {revision}; state/config/shared data retained", layout)
    packages(layout, args.apt_proxy, args.skip_packages)
    uid, gid = ensure_account()
    create_data_dirs(layout, uid, gid)
    install_config(layout, source, gid)
    target = stage_release(layout, source, revision)
    log("candidate", f"Verified release at {target}", layout)
    switch_release(layout, target, not args.no_start)
    atomic_text(layout.base / "bootstrap.sh", (target / "bootstrap.sh").read_text(), 0o755)
    atomic_text(layout.ctl, f'#!/usr/bin/env bash\n{MARKER}\nexec bash /opt/voicechat/bootstrap.sh "$@"\n', 0o755)
    log("complete", f"Active code {revision}; web service {'not started by request' if args.no_start else 'healthy'}. Model services require their own setup/readiness check.", layout)
    print("Config: /etc/voicechat/config.json (contains the private access token).")
    print("Status: sudo voicechatctl doctor")


def rollback(layout: Layout, no_start: bool) -> None:
    managed(layout)
    target = release_target(layout.previous, layout)
    if target is None:
        raise LifecycleError("No previous release is available.")
    verify_source(target)
    switch_release(layout, target, not no_start)
    atomic_text(layout.base / "bootstrap.sh", (target / "bootstrap.sh").read_text(), 0o755)
    log("rollback", f"Restored code {target.name}; configuration and data were preserved.", layout)


def uninstall(layout: Layout) -> None:
    managed(layout)
    release_target(layout.current, layout)
    release_target(layout.previous, layout)
    assert_no_mounts_under(layout.base)
    # Check every deletion before stopping anything. Unknown units are left untouched.
    owned_units = []
    for name in OWNED_UNITS:
        path = layout.units / name
        if path.is_symlink():
            raise LifecycleError(f"Refusing a symlink unit: {path}")
        if path.exists():
            if MARKER in path.read_text():
                owned_units.append(path)
            else:
                raise LifecycleError(f"The {name} unit is no longer owned by VoiceChat.")
    if layout.ctl.is_symlink() or (layout.ctl.exists() and MARKER not in layout.ctl.read_text()):
        raise LifecycleError("voicechatctl is no longer owned by VoiceChat.")
    for path in owned_units:
        run(["systemctl", "disable", "--now", path.name])
    for path in owned_units:
        path.unlink()
    run(["systemctl", "daemon-reload"])
    if layout.ctl.exists():
        layout.ctl.unlink()
    # Exactly one fixed, marked application-code directory. No configuration path is used here.
    shutil.rmtree(layout.base)
    log("uninstall", "Removed managed application code and owned services. Preserved config, state, logs, models, audio, accounts, proxy, and optional runtime build directories.", layout)


def doctor(layout: Layout) -> dict:
    result = {"schema_version": 1, "repository": REPOSITORY, "installed": False,
              "web_health": "not_checked", "model_readiness": "not_checked",
              "data_preserved_on_uninstall": ["/etc/voicechat", "/var/lib/voicechat", "/opt/models"]}
    result["installed"] = managed(layout, required=False)
    if result["installed"]:
        current = release_target(layout.current, layout)
        previous = release_target(layout.previous, layout)
        result["current_revision"] = current.name if current else None
        result["previous_revision"] = previous.name if previous else None
        if current:
            verify_source(current)
            result["source_integrity"] = "verified"
        status = run(["systemctl", "is-active", "voicechat.service"], check=False, capture=True)
        result["service"] = status.stdout.strip()
        try:
            wait_healthy(layout.config, timeout=2)
            result["web_health"] = "ok"
        except (LifecycleError, OSError, ValueError) as error:
            result["web_health"] = "unavailable"
            result["health_detail"] = str(error)
    print(json.dumps(result, indent=2))
    return result


@contextlib.contextmanager
def install_lock(path: Path):
    reject_link_components(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise LifecycleError("Another VoiceChat lifecycle command is running.") from error
        yield


def main(argv: list[str] | None = None) -> int:
    # bootstrap.sh uses a private umask for downloads. Managed code must remain
    # traversable by the service user; private files get explicit modes below.
    os.umask(0o022)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("install", "update", "uninstall", "rollback", "doctor"))
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--revision")
    parser.add_argument("--apt-proxy")
    parser.add_argument("--skip-packages", action="store_true")
    parser.add_argument("--no-start", action="store_true")
    args = parser.parse_args(argv)
    layout = Layout()
    try:
        ensure_guest(layout)
        with install_lock(Path("/run/lock/voicechat-lifecycle.lock")):
            if args.command in ("install", "update"):
                install(layout, args)
            elif args.command == "uninstall":
                uninstall(layout)
            elif args.command == "rollback":
                rollback(layout, args.no_start)
            else:
                doctor(layout)
        return 0
    except (LifecycleError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        log("failed", str(error), layout)
        print("Installation is resumable. Inspect the named failure; existing shared data has not been removed.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
