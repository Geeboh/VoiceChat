#!/usr/bin/env python3
"""Build a source-only archive and its complete checksum manifest; stdlib only."""
from __future__ import annotations
import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "MANIFEST.sha256"
EXCLUDED_DIRS = {".audit", ".git", "__pycache__", ".venv", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".runtime", "dist", "build", "local", "node_modules"}
PRIVATE_SUFFIXES = {".gguf", ".safetensors", ".bin", ".wav", ".flac", ".opus", ".mp3", ".webm", ".m4a", ".ogg", ".key", ".pem", ".log", ".sqlite", ".sqlite3", ".db", ".zip", ".gz", ".tgz", ".tar", ".pyc", ".pyo"}
EXCLUDED_NAMES = {MANIFEST, ".voicechat-source-revision", ".voicechat-installed.json", "config.json", "secrets.env",
                  "tts-runtime.json", "stt-runtime.json", "tts-base-runtime.json", "tts-base-runtime-receipt.json"}


class PackageError(RuntimeError):
    pass


def ignore_rules(root):
    path = root / ".gitignore"
    rules = []
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("!") or "\\" in line:
                raise PackageError("Negated/escaped .gitignore patterns need explicit packaging support before publishing")
            rules.append(line)
    return rules


def ignored(relative, rules):
    path = PurePosixPath(relative)
    if any(part in EXCLUDED_DIRS for part in path.parts) or path.name in EXCLUDED_NAMES:
        return True
    if path.name.startswith(".env") or path.suffix.lower() in PRIVATE_SUFFIXES:
        return True
    for original in rules:
        anchored = original.startswith("/")
        pattern = original.lstrip("/").rstrip("/")
        if not pattern:
            continue
        if "/" in pattern or anchored:
            if fnmatch.fnmatchcase(relative, pattern) or relative.startswith(pattern + "/"):
                return True
        elif any(fnmatch.fnmatchcase(part, pattern) for part in path.parts):
            return True
    return False


def tracked_files(root):
    if shutil.which("git") is None:
        return set()
    result = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, timeout=15)
    if result.returncode:
        return set()
    return set(result.stdout.decode("utf-8").split("\0")) - {""}


def source_files(root=ROOT):
    root = root.resolve(strict=True)
    rules, result = ignore_rules(root), []
    tracked = tracked_files(root)
    for directory, dirs, names in os.walk(root, followlinks=False):
        parent = Path(directory)
        for name in list(dirs):
            child = parent / name
            relative = child.relative_to(root).as_posix()
            if ignored(relative, rules):
                dirs.remove(name)
                if any(item == relative or item.startswith(relative + "/") for item in tracked):
                    raise PackageError(f"Ignored/private directory contains tracked files and would break GitHub archive coverage: {relative}")
            elif child.is_symlink():
                raise PackageError(f"Source directory symlink refused: {relative}")
        for name in names:
            file = parent / name
            relative = file.relative_to(root).as_posix()
            if ignored(relative, rules):
                if relative in tracked and relative != MANIFEST:
                    raise PackageError(f"Ignored/private file is tracked; remove it from the public source tree: {relative}")
                continue
            if not re.fullmatch(r"[A-Za-z0-9_./@+-]+", relative) or ".." in PurePosixPath(relative).parts:
                raise PackageError(f"Unsupported source filename: {relative!r}")
            if file.is_symlink() or not file.is_file():
                raise PackageError(f"Non-regular source entry refused: {relative}")
            if file.stat().st_size > 32 * 1024 * 1024:
                raise PackageError(f"Source file exceeds the bootstrap package limit: {relative}")
            result.append(relative)
    return sorted(result)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest_text(root=ROOT):
    return "".join(f"{digest(root / name)}  {name}\n" for name in source_files(root))


def write_manifest(root=ROOT):
    target = root / MANIFEST
    if target.is_symlink():
        raise PackageError("Manifest must not be a symlink")
    text = manifest_text(root)
    fd, temporary = tempfile.mkstemp(prefix=".manifest-", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(text)
        os.chmod(temporary, 0o644)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return len(text.splitlines())


def check_manifest(root=ROOT):
    target = root / MANIFEST
    if not target.is_file() or target.is_symlink():
        raise PackageError("MANIFEST.sha256 is missing or linked; generate it after the final source edit")
    actual = target.read_text(encoding="utf-8")
    seen = set()
    for line in actual.splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match:
            raise PackageError("Malformed manifest entry")
        name = match[2]
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or name in seen or name == MANIFEST:
            raise PackageError("Unsafe, duplicate, or self-referential manifest entry")
        seen.add(name)
    expected = manifest_text(root)
    if actual != expected:
        raise PackageError("Manifest differs from current complete source; run package.py --manifest after reviewing changes")
    return len(seen)


def provenance(root=ROOT):
    result = {"repository": "https://github.com/Geeboh/VoiceChat", "revision": None,
              "revision_state": "unversioned", "immutable_release_claim": False}
    if shutil.which("git"):
        head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=15)
        if head.returncode == 0 and re.fullmatch("[0-9a-f]{40}", head.stdout.strip()):
            result["revision"] = head.stdout.strip()
            status = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=normal"], capture_output=True, text=True, timeout=15)
            result["revision_state"] = "clean_git_checkout" if status.returncode == 0 and not status.stdout.strip() else "dirty_git_worktree"
            return result
    marker = root / ".voicechat-source-revision"
    if marker.is_file() and re.fullmatch("[0-9a-f]{40}", marker.read_text().strip()):
        result["revision"] = marker.read_text().strip()
        result["revision_state"] = "bootstrap_revision_marker_not_independent_attestation"
    return result


def package(root, output_dir):
    root, output_dir = root.resolve(strict=True), output_dir.resolve()
    if output_dir == root or (output_dir.is_relative_to(root) and not output_dir.is_relative_to(root / "dist")):
        raise PackageError("Write archives under dist/ or outside the source tree")
    count = check_manifest(root)
    version = (root / "VERSION").read_text().strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}", version):
        raise PackageError("VERSION must be a safe version identifier")
    files = source_files(root) + [MANIFEST]
    hashes = {name: digest(root / name) for name in files}
    output_dir.mkdir(parents=True, exist_ok=True)
    archive = output_dir / f"VoiceChat-{version}.zip"
    receipt_path = output_dir / f"VoiceChat-{version}.provenance.json"
    sums = output_dir / "SHA256SUMS"
    for path in (archive, receipt_path, sums):
        if path.is_symlink():
            raise PackageError(f"Output path must not be a symlink: {path}")
    fd, temporary = tempfile.mkstemp(prefix=".archive-", dir=output_dir)
    os.close(fd)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as output:
            for name in sorted(files):
                content = (root / name).read_bytes()
                if hashlib.sha256(content).hexdigest() != hashes[name]:
                    raise PackageError(f"Source changed during packaging: {name}")
                info = zipfile.ZipInfo(f"VoiceChat-{version}/{name}", (1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.compress_type = zipfile.ZIP_DEFLATED
                mode = 0o755 if content.startswith(b"#!") else 0o644
                info.external_attr = (0o100000 | mode) << 16
                output.writestr(info, content)
        with zipfile.ZipFile(temporary) as check:
            if check.testzip() is not None:
                raise PackageError("Archive failed its CRC readback")
        os.chmod(temporary, 0o644)
        os.replace(temporary, archive)
    finally:
        Path(temporary).unlink(missing_ok=True)
    receipt = {"schema_version": 1, "package_kind": "source_bootstrap", "version": version,
               "generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
               "archive": archive.name, "archive_sha256": digest(archive), "archive_bytes": archive.stat().st_size,
               "manifest_sha256": hashes[MANIFEST], "manifest_files": count,
               "source": provenance(root), "contains_model_weights_or_user_audio": False,
               "notice": "Source archive with reproducible entry metadata; not a signed binary release or proof of native deployment."}
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n")
    sums.write_text(f"{receipt['archive_sha256']}  {archive.name}\n{digest(receipt_path)}  {receipt_path.name}\n")
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--manifest", action="store_true", help="Regenerate source manifest after reviewing all edits")
    group.add_argument("--check-manifest", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    args = parser.parse_args(argv)
    try:
        if args.manifest:
            print(f"Manifest written: {write_manifest()} source files")
        elif args.check_manifest:
            print(f"Manifest verified: {check_manifest()} source files")
        else:
            print(json.dumps(package(ROOT, args.output_dir), indent=2))
        return 0
    except (OSError, ValueError, PackageError, subprocess.SubprocessError) as error:
        print(f"Packaging failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
