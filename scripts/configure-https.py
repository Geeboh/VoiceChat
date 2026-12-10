#!/usr/bin/env python3
"""Configure a dedicated local Caddy HTTPS service. Preview unless --apply."""
from __future__ import annotations
import argparse
import fcntl
import grp
import http.client
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time

MARKER = "# Managed by Geeboh/VoiceChat"
DIRECTORY = Path("/etc/voicechat-proxy")
STATE = Path("/var/lib/voicechat-proxy")
UNIT = Path("/etc/systemd/system/voicechat-https.service")
APP_UNIT = Path("/etc/systemd/system/voicechat.service")
APP_CONFIG = Path("/etc/voicechat/config.json")
LOCK = Path("/run/lock/voicechat-lifecycle.lock")


def run(args, *, check=True, timeout=300, **kwargs):
    return subprocess.run(args, check=check, timeout=timeout, **kwargs)


def reject_links(path):
    for item in (path, *path.parents):
        if item.is_symlink():
            raise ValueError(f"Refusing linked managed path: {item}")


def write_owned(path, text, gid, mode=0o640):
    reject_links(path)
    fd, temporary = tempfile.mkstemp(prefix=".voicechat-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        os.chown(temporary, 0, gid)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def valid_host(value):
    value = value.lower()
    if not value or len(value) > 253:
        raise ValueError("Use a plain LAN hostname or IPv4 address")
    if re.fullmatch(r"[0-9.]+", value):
        ipaddress.IPv4Address(value)
        return value
    for label in value.split("."):
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label):
            raise ValueError("Use a plain LAN hostname without URL, port, wildcard or whitespace")
    return value


def caddy_text(host, port, upstream_port, custom=False, cert_dir=None, upstream_host="127.0.0.1"):
    cert_dir = cert_dir or DIRECTORY
    tls = f"tls {cert_dir}/server.crt {cert_dir}/server.key" if custom else "tls internal"
    upstream = "[::1]" if upstream_host == "::1" else "127.0.0.1"
    # IP clients omit SNI, including the readiness check through loopback.
    default_sni = f"\n    default_sni {host}" if re.fullmatch(r"[0-9.]+", host) else ""
    return f"""{MARKER}
{{
    admin off
    auto_https disable_redirects
    skip_install_trust{default_sni}
}}
https://{host}:{port} {{
    {tls}
    reverse_proxy {upstream}:{upstream_port}
}}
"""


def service_state(name, operation):
    return run(["systemctl", operation, "--quiet", name], check=False, capture_output=True).returncode == 0


def ensure_binary():
    binary = shutil.which("caddy", path="/usr/bin:/usr/local/bin:/bin")
    if binary is None:
        existing = run(["systemctl", "cat", "caddy.service"], check=False, capture_output=True)
        if Path("/etc/caddy").exists() or existing.returncode == 0:
            raise ValueError("An existing Caddy installation/configuration needs review before installing its binary")
        env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
        run(["apt-get", "-o", "Acquire::Retries=3", "-o", "Acquire::http::Timeout=20", "-o", "APT::Update::Error-Mode=any", "update"], env=env)
        run(["apt-get", "-o", "DPkg::Lock::Timeout=120", "install", "-y", "--no-install-recommends", "caddy"], env=env, timeout=600)
        # Only a newly installed package's default unit is stopped. A pre-existing
        # Caddy binary/configuration is never reconfigured or stopped here.
        run(["systemctl", "disable", "--now", "caddy.service"])
        binary = shutil.which("caddy", path="/usr/bin:/usr/local/bin:/bin")
    if binary is None:
        raise ValueError("Caddy executable was not installed")
    path = Path(binary).resolve(strict=True)
    info = path.stat()
    if not re.fullmatch(r"/[A-Za-z0-9_./-]+", str(path)) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError("Caddy executable must be root-owned and not group/world writable")
    return str(path)


def ensure_account():
    try:
        group = grp.getgrnam("voicechat-proxy")
    except KeyError:
        run(["groupadd", "--system", "voicechat-proxy"])
        group = grp.getgrnam("voicechat-proxy")
    try:
        account = pwd.getpwnam("voicechat-proxy")
    except KeyError:
        run(["useradd", "--system", "--no-user-group", "--gid", str(group.gr_gid), "--home-dir", str(STATE), "--shell", "/usr/sbin/nologin", "voicechat-proxy"])
        account = pwd.getpwnam("voicechat-proxy")
    if account.pw_uid == 0 or group.gr_gid == 0:
        raise ValueError("Proxy account/group must be unprivileged")
    return account, group


def snapshot(paths):
    saved = {}
    for path in paths:
        reject_links(path)
        if path.exists():
            if not path.is_file():
                raise ValueError(f"Expected a regular managed file: {path}")
            info = path.stat()
            saved[path] = {"text": path.read_text(), "mode": info.st_mode & 0o777, "uid": info.st_uid, "gid": info.st_gid}
        else:
            saved[path] = None
    return saved


def restore(saved):
    for path, value in saved.items():
        if value is None:
            if path.exists():
                reject_links(path)
                path.unlink()
        else:
            write_owned(path, value["text"], value["gid"], value["mode"])
            os.chown(path, value["uid"], value["gid"])


def keep_backup(saved):
    root = DIRECTORY / "backups"
    reject_links(root)
    root.mkdir(mode=0o700, exist_ok=True)
    os.chmod(root, 0o700)
    backup = Path(tempfile.mkdtemp(prefix="before-https-", dir=root))
    records = []
    for index, (path, value) in enumerate(saved.items()):
        record = {"path": str(path), "existed": value is not None}
        if value is not None:
            name = f"{index:02d}-{path.name}"
            write_owned(backup / name, value["text"], 0, 0o600)
            record.update({"backup": name, "mode": oct(value["mode"]), "uid": value["uid"], "gid": value["gid"]})
        records.append(record)
    write_owned(backup / "restore-map.json", json.dumps(records, indent=2) + "\n", 0, 0o600)
    return backup


def probe_https(host, port, custom, timeout=25):
    # Listener/upstream readiness only for supplied certs: the guest may not trust
    # the user's private CA. Browser verification is never disabled. Internally
    # generated certificates are checked against our own newly exported public CA.
    if custom:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    else:
        context = ssl.create_default_context(cafile=str(DIRECTORY / "root-ca.crt"))
    deadline = time.monotonic() + timeout
    last_error = "no response received"
    while time.monotonic() < deadline:
        phase = "TCP connection"
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2) as raw:
                phase = "TLS handshake"
                with context.wrap_socket(raw, server_hostname=host) as tls:
                    phase = "HTTP request"
                    tls.sendall(f"GET /health HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n".encode("ascii"))
                    phase = "HTTP response"
                    response = http.client.HTTPResponse(tls)
                    response.begin()
                    body = json.loads(response.read(65536))
                    if response.status == 200 and isinstance(body, dict) and body.get("application") == "voicechat" and body.get("status") == "ok":
                        return
                    detail = "invalid health payload" if response.status == 200 else f"unexpected HTTP status {response.status}"
                    last_error = f"unexpected health response ({detail})"
        except (OSError, ValueError, http.client.HTTPException) as exc:
            last_error = f"{phase} failed ({type(exc).__name__})"
        time.sleep(0.5)
    raise RuntimeError(f"HTTPS did not successfully reach VoiceChat web health: {last_error}")


def apply_settings(args):
    for path in (DIRECTORY, STATE, UNIT, APP_UNIT, APP_CONFIG):
        reject_links(path)
    if not APP_CONFIG.is_file() or not APP_UNIT.is_file() or MARKER not in APP_UNIT.read_text():
        raise ValueError("Install VoiceChat first; expected its real config and owned application unit")
    if UNIT.exists() and MARKER not in UNIT.read_text():
        raise ValueError("Existing HTTPS unit is not owned by VoiceChat")
    config = json.loads(APP_CONFIG.read_text())
    app_port, app_host = config.get("listen_port", 8765), config.get("listen_host", "127.0.0.1")
    if type(app_port) is not int or not 1024 <= app_port <= 65535 or app_port == args.port or app_host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Application must have a separate valid loopback port")
    origins = config.get("allowed_origins", [])
    if not isinstance(origins, list) or not all(isinstance(x, str) for x in origins):
        raise ValueError("Application allowed_origins must be a list")
    origin = f"https://{args.host}:{args.port}"
    candidate_config = dict(config, allowed_origins=list(dict.fromkeys([*origins, origin])))
    settings, caddyfile = DIRECTORY / "settings.json", DIRECTORY / "Caddyfile"
    for file in (settings, caddyfile, DIRECTORY / "server.crt", DIRECTORY / "server.key"):
        reject_links(file)
    if caddyfile.exists() and MARKER not in caddyfile.read_text():
        raise ValueError("Existing proxy configuration is not owned by VoiceChat")
    old_settings = json.loads(settings.read_text()) if settings.exists() else None
    if old_settings is not None and old_settings.get("managed_by") != "Geeboh/VoiceChat":
        raise ValueError("Existing proxy settings are not owned by VoiceChat")
    owner_marker = DIRECTORY / "managed.json"
    reject_links(owner_marker)
    owned = owner_marker.is_file() and json.loads(owner_marker.read_text()).get("managed_by") == "Geeboh/VoiceChat"
    if not owned and not old_settings and ((DIRECTORY.exists() and any(DIRECTORY.iterdir())) or (STATE.exists() and any(STATE.iterdir()))):
        raise ValueError("Unmarked proxy directories contain data; inspect before adopting them")
    proxy_active = service_state(UNIT.name, "is-active")
    proxy_enabled = service_state(UNIT.name, "is-enabled")
    app_active = service_state(APP_UNIT.name, "is-active")
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("0.0.0.0", args.port))
        except OSError:
            if not (old_settings and old_settings.get("port") == args.port and UNIT.exists() and proxy_active):
                raise ValueError("HTTPS port is occupied by an unidentified service; nothing was stopped")
    certs = {}
    if args.cert:
        for path, name in ((args.cert, "server.crt"), (args.key, "server.key")):
            if not path.is_file():
                raise ValueError(f"Certificate input missing: {path}")
            certs[name] = path.read_text()
    binary = ensure_binary()
    account, group = ensure_account()
    voice_gid = pwd.getpwnam("voice").pw_gid
    DIRECTORY.mkdir(mode=0o750, exist_ok=True)
    os.chown(DIRECTORY, 0, group.gr_gid)
    os.chmod(DIRECTORY, 0o750)
    STATE.mkdir(mode=0o700, exist_ok=True)
    os.chown(STATE, account.pw_uid, group.gr_gid)
    os.chmod(STATE, 0o700)
    write_owned(owner_marker, json.dumps({"managed_by": "Geeboh/VoiceChat"}) + "\n", group.gr_gid)
    saved = snapshot((caddyfile, UNIT, APP_CONFIG, settings, DIRECTORY / "server.crt", DIRECTORY / "server.key", DIRECTORY / "root-ca.crt"))
    backup = keep_backup(saved)
    candidate = Path(tempfile.mkdtemp(prefix=".candidate-", dir=DIRECTORY))
    os.chown(candidate, 0, group.gr_gid)
    os.chmod(candidate, 0o750)
    app_fd, app_name = tempfile.mkstemp(prefix=".https-candidate-", dir=APP_CONFIG.parent)
    os.close(app_fd)
    app_candidate = Path(app_name)
    committed = False
    try:
        for name, text in certs.items():
            write_owned(candidate / name, text, group.gr_gid)
        write_owned(candidate / "Caddyfile", caddy_text(args.host, args.port, app_port, bool(certs), candidate, app_host), group.gr_gid)
        write_owned(app_candidate, json.dumps(candidate_config, indent=2) + "\n", voice_gid)
        run(["runuser", "-u", "voicechat-proxy", "--", "env", f"XDG_DATA_HOME={STATE}/data", f"XDG_CONFIG_HOME={STATE}/config", binary, "validate", "--config", str(candidate / "Caddyfile"), "--adapter", "caddyfile"])
        run(["runuser", "-u", "voice", "--", "env", "PYTHONDONTWRITEBYTECODE=1", "PYTHONPATH=/opt/voicechat/current/src", "/usr/bin/python3", "-m", "voicechat", "--self-check", "--config", str(app_candidate)])
        # Both candidates validate before active config, unit, or certificates change.
        committed = True
        for name, text in certs.items():
            write_owned(DIRECTORY / name, text, group.gr_gid)
        write_owned(caddyfile, caddy_text(args.host, args.port, app_port, bool(certs), upstream_host=app_host), group.gr_gid)
        unit = f"""{MARKER}
[Unit]
Description=VoiceChat LAN HTTPS proxy
After=network-online.target voicechat.service
Wants=network-online.target
[Service]
User=voicechat-proxy
Group=voicechat-proxy
WorkingDirectory={STATE}
Environment=XDG_DATA_HOME={STATE}/data
Environment=XDG_CONFIG_HOME={STATE}/config
ExecStart={binary} run --config {caddyfile} --adapter caddyfile
Restart=on-failure
RestartSec=5
TimeoutStopSec=10
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths={STATE}
[Install]
WantedBy=multi-user.target
"""
        write_owned(UNIT, unit, 0, 0o644)
        write_owned(APP_CONFIG, json.dumps(candidate_config, indent=2) + "\n", voice_gid)
        write_owned(settings, json.dumps({"managed_by": "Geeboh/VoiceChat", "origin": origin, "port": args.port}) + "\n", group.gr_gid)
        run(["systemctl", "daemon-reload"])
        run(["systemctl", "restart", APP_UNIT.name])
        run(["systemctl", "enable", UNIT.name])
        run(["systemctl", "restart", UNIT.name])
        run(["systemctl", "is-active", "--quiet", UNIT.name])
        if not certs:
            ca = STATE / "data/caddy/pki/authorities/local/root.crt"
            deadline = time.monotonic() + 20
            while not ca.is_file() and time.monotonic() < deadline:
                time.sleep(0.5)
            if not ca.is_file():
                raise RuntimeError("Proxy started, but its public CA certificate was not created")
            write_owned(DIRECTORY / "root-ca.crt", ca.read_text(), group.gr_gid, 0o644)
        probe_https(args.host, args.port, bool(certs))
    except BaseException:
        if committed:
            run(["systemctl", "stop", UNIT.name], check=False)
            if not proxy_enabled:
                run(["systemctl", "disable", UNIT.name], check=False)
            restore(saved)
            run(["systemctl", "daemon-reload"], check=False)
            run(["systemctl", "restart" if app_active else "stop", APP_UNIT.name], check=False)
            if proxy_active:
                run(["systemctl", "start", UNIT.name], check=False)
        print(f"HTTPS setup incomplete. Previous active files retained/restored; private recovery backup: {backup}", file=sys.stderr)
        raise
    finally:
        shutil.rmtree(candidate)
        app_candidate.unlink(missing_ok=True)
    if not certs:
        print(f"Public CA certificate: {DIRECTORY}/root-ca.crt. Import this public certificate into Windows/Firefox trust; never copy a .key file.")
    print(f"Service active: {origin}. Configure LAN DNS/reservation and complete browser trust/microphone acceptance.")
    print(f"Private pre-change backup: {backup}")


def main(argv=None):
    os.umask(0o022)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="LAN DNS name or reserved IPv4 address; configure DNS separately")
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--cert", type=Path)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    args.host = valid_host(args.host)
    if not 1024 <= args.port <= 65535:
        parser.error("Use an unprivileged HTTPS port between 1024 and 65535")
    if bool(args.cert) != bool(args.key):
        parser.error("Supply both --cert and --key, or neither for the local CA")
    print(f"HTTPS origin: https://{args.host}:{args.port}\nCertificate: {'supplied files' if args.cert else 'local Caddy CA; Windows/Firefox must trust its public root certificate'}")
    if not args.apply:
        print("Preview only. Add --apply to configure the dedicated HTTPS service.")
        return
    if os.geteuid() != 0 or Path("/etc/pve").exists():
        parser.error("Run --apply as root in the Ubuntu guest, not on the Proxmox host")
    reject_links(LOCK)
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        apply_settings(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
        print(f"HTTPS setup stopped: {exc}", file=sys.stderr)
        sys.exit(1)
