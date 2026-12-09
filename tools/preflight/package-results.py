#!/usr/bin/env python3
"""Package selected diagnostic reports, probe results, and optional audition WAVs.

Model weights and runtime source/build trees are never included. No network calls.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys
import uuid
import zipfile

AUDIO = {".wav", ".flac", ".opus", ".ogg", ".mp3", ".m4a", ".aac", ".wv", ".aif", ".aiff"}
COMPRESSED_AUDIO = AUDIO - {".wav", ".aif", ".aiff"}
ALLOWED = {".json", ".jsonl", ".txt", ".log", ".md", ".csv"} | AUDIO


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/var/lib/voice-preflight"))
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--without-audio", action="store_true")
    parser.add_argument("--max-file-mib", type=int, default=64)
    parser.add_argument("--max-total-mib", type=int, default=512)
    args = parser.parse_args()
    if args.max_file_mib < 1 or args.max_total_mib < 1:
        parser.error("size limits must be positive")
    root = args.root.resolve(strict=True)
    output_dir = (args.output_dir or root).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    candidates = []
    for name in ("reports", "results", "logs", "provenance"):
        directory = root / name
        if directory.is_dir() and not directory.is_symlink():
            candidates.extend(directory.rglob("*"))
    candidates.extend(root.glob("*provenance*.json"))
    candidates.extend(root.glob("*manifest*.json"))
    if (root / "vulkan-summary.txt").is_file():
        candidates.append(root / "vulkan-summary.txt")
    selected, skipped = [], []
    total = 0
    for path in sorted(set(candidates)):
        if not path.is_file() or path.is_symlink() or path.suffix.lower() not in ALLOWED:
            continue
        relative = str(path.relative_to(root))
        if not path.resolve().is_relative_to(root):
            skipped.append({"path": relative, "reason": "resolves outside results root"})
            continue
        if args.without_audio and path.suffix.lower() in AUDIO:
            continue
        size = path.stat().st_size
        if size > args.max_file_mib * 1024**2:
            skipped.append({"path": relative, "reason": "per-file size limit", "bytes": size})
            continue
        if total + size > args.max_total_mib * 1024**2:
            skipped.append({"path": relative, "reason": "total size limit", "bytes": size})
            continue
        selected.append((path, relative, size))
        total += size
    if not selected:
        print("No supported report or result files were found; run the preflight first.", file=sys.stderr)
        return 1
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive = output_dir / f"voice-results-{stamp}-{uuid.uuid4().hex[:6]}.zip"
    manifest = {
        "schema_version": 1,
        "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "audio_included": not args.without_audio,
        "scope": "Selected reports/results/logs/provenance only; no model weights, runtime source, environment dumps, or credentials.",
        "files": [], "skipped": skipped,
    }
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as bundle:
        for path, relative, size in selected:
            try:
                sha = digest(path)
                bundle.write(path, arcname=relative, compress_type=zipfile.ZIP_STORED if path.suffix.lower() in COMPRESSED_AUDIO else zipfile.ZIP_DEFLATED)
                manifest["files"].append({"path": relative, "bytes": size, "sha256": sha})
            except OSError as exc:
                skipped.append({"path": relative, "reason": str(exc)})
        bundle.writestr("bundle-manifest.json", json.dumps(manifest, indent=2) + "\n")
    print(f"Files included: {len(manifest['files'])}; source bytes: {total}; skipped: {len(skipped)}")
    print("Stop probes before packaging if a stable point-in-time capture is required.")
    print(f"RESULTS_ZIP={archive}")
    if skipped:
        print("Some files were omitted; see bundle-manifest.json.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f"Could not package results: {exc}", file=sys.stderr)
        raise SystemExit(1)
