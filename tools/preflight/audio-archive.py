#!/usr/bin/env python3
"""Manual, manifest-aware audio cleanup. Preview, Trash, restore, then purge.

Run as the voice account. This helper only manages audio-assets.py records;
it never scans or removes model files, arbitrary uploads, or external originals.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import uuid

VERSION = "0.2.0"
KINDS = {"reference": "refs", "generated": "generated", "recording": "recordings"}
IDENTIFIER = re.compile(r"[0-9a-f]{32}")
FILENAME = re.compile(r"[A-Za-z0-9_.-]+")
MAX_METADATA = 256 * 1024
MAX_ITEMS = 10000
UTC = dt.timezone.utc


class ArchiveError(Exception):
    pass


def now() -> str:
    return dt.datetime.now(UTC).isoformat(timespec="seconds")


def timestamp(value) -> dt.datetime:
    if not isinstance(value, str):
        raise ArchiveError("Missing record timestamp")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timezone required")
        return parsed.astimezone(UTC)
    except ValueError as exc:
        raise ArchiveError("Invalid record timestamp") from exc


def metadata(path: Path) -> dict:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_METADATA:
        raise ArchiveError(f"Missing, oversized, or symlinked metadata: {path.name}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"), parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ArchiveError(f"Invalid JSON: {path.name}") from exc
    if not isinstance(value, dict) or value.get("schema_version") != VERSION:
        raise ArchiveError(f"Unknown record schema: {path.name}")
    return value


def atomic_metadata(path: Path, value: dict) -> None:
    data = (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    if len(data) > MAX_METADATA:
        raise ArchiveError("Updated metadata exceeds size limit")
    handle, temporary_name = tempfile.mkstemp(prefix=".archive-", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(handle, "wb") as stream:
            os.fchmod(stream.fileno(), 0o660)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def checksum(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def real_directory(path: Path) -> None:
    if path.is_symlink() or not path.is_dir() or path.resolve() != path:
        raise ArchiveError(f"Expected a real directory without symlink components: {path}")


@contextlib.contextmanager
def lock(directory: Path, *, exclusive: bool, name: str = ".lock", create: bool = False):
    real_directory(directory)
    path = directory / name
    if not path.exists() and not path.is_symlink() and not create:
        yield
        return
    flags = os.O_RDWR | os.O_NOFOLLOW | (os.O_CREAT if create else 0)
    descriptor = os.open(path, flags, 0o660)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ArchiveError("Unsafe lock file")
        fcntl.flock(descriptor, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield
    finally:
        os.close(descriptor)


def safe_name(name) -> str:
    if not isinstance(name, str) or not FILENAME.fullmatch(name) or name in {".", ".."}:
        raise ArchiveError("Invalid filename in registry")
    return name


def protection(record: dict, kind: str) -> list[str]:
    reasons = []
    if kind == "reference":
        reasons.append("clone_reference")
    if not isinstance(record.get("pinned", False), bool):
        raise ArchiveError("Invalid pin state")
    if record.get("pinned"):
        reasons.append("pinned")
    for key in ("referenced_by", "used_by"):
        entries = record.get(key, [])
        if not isinstance(entries, list) or any(not isinstance(value, str) for value in entries):
            raise ArchiveError(f"Invalid usage tracking: {key}")
        if entries:
            reasons.append(key)
    return reasons


def load_item(directory: Path, root: str, relative: str, *, verify: bool = False) -> dict:
    real_directory(directory)
    parts = Path(relative).parts
    if root == "library":
        if len(parts) != 2 or parts[0] not in KINDS.values() or not IDENTIFIER.fullmatch(parts[1]):
            raise ArchiveError("Invalid managed asset location")
        name = "manifest.json"
        record = metadata(directory / name)
        kind = next(kind for kind, folder in KINDS.items() if folder == parts[0])
        if record.get("asset_id") != parts[1] or record.get("kind") != kind:
            raise ArchiveError("Asset identity does not match its directory")
        files = record.get("files")
        identifier = parts[1]
    elif root == "exports":
        if len(parts) != 1 or not re.fullmatch(r"(?:export|pack)-[0-9a-f]{32}", parts[0]):
            raise ArchiveError("Invalid managed export location")
        is_pack = parts[0].startswith("pack-")
        name = "pack-export.json" if is_pack else "export.json"
        record = metadata(directory / name)
        key = "pack_id" if is_pack else "export_id"
        if record.get(key) != parts[0].split("-", 1)[1]:
            raise ArchiveError("Export identity does not match its directory")
        filename = safe_name(record.get("file"))
        files = {filename: {"bytes": record.get("bytes"), "sha256": record.get("sha256")}
                 if is_pack else record.get("checksum")}
        identifier, kind = parts[0], "export"
    else:
        raise ArchiveError("Unknown registry root")
    if not isinstance(files, dict) or not 1 <= len(files) <= 100:
        raise ArchiveError("Invalid registered file inventory")
    registered = {name, ".lock"}
    for filename, entry in files.items():
        safe_name(filename)
        if filename in {name, ".lock"} or not isinstance(entry, dict):
            raise ArchiveError("Conflicting registered filename")
        path = directory / filename
        size, digest = entry.get("bytes"), entry.get("sha256")
        if (type(size) is not int or size < 0 or not isinstance(digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or path.is_symlink() or not path.is_file() or path.stat().st_size != size):
            raise ArchiveError(f"Missing or changed registered file: {filename}")
        if verify and checksum(path) != digest:
            raise ArchiveError(f"Checksum mismatch: {filename}")
        registered.add(filename)
    total = 0
    for child in directory.iterdir():
        if child.name not in registered or child.is_symlink() or not child.is_file():
            raise ArchiveError("Unregistered or unsafe content in managed directory; left untouched")
        total += child.stat().st_size
    created = timestamp(record.get("created_utc"))
    return {"path": directory, "root": root, "relative": relative, "id": identifier,
            "kind": kind, "metadata_name": name, "record": record, "bytes": total,
            "created": created, "protection": protection(record, kind)}


def public(item: dict) -> dict:
    record = item["record"]
    return {"id": item["id"], "kind": item["kind"], "title": record.get("title", item["id"]),
            "bytes": item["bytes"], "created_utc": record["created_utc"],
            "protected_by": item["protection"], "path": str(item["path"])}


def scan(args) -> tuple[list[dict], list[dict]]:
    items, skipped = [], []
    locations = [(args.library / folder, "library", folder) for folder in KINDS.values()]
    locations.append((args.exports, "exports", ""))
    examined = 0
    for location, root, prefix in locations:
        if not location.exists() and not location.is_symlink():
            continue
        try:
            real_directory(location)
        except (OSError, ArchiveError) as exc:
            skipped.append({"path": str(location), "reason": str(exc)})
            continue
        for directory in sorted(location.iterdir()):
            if directory.name == ".archive.lock":
                continue
            examined += 1
            if examined > MAX_ITEMS:
                raise ArchiveError("Inventory exceeds 10,000 entries; no cleanup performed")
            relative = f"{prefix}/{directory.name}" if prefix else directory.name
            try:
                with lock(directory, exclusive=False):
                    items.append(load_item(directory, root, relative))
            except (OSError, ArchiveError) as exc:
                skipped.append({"path": str(directory), "reason": str(exc)})
    return items, skipped


def locate(args, identifier: str) -> dict:
    if IDENTIFIER.fullmatch(identifier):
        matches = [(args.library / folder / identifier, "library", f"{folder}/{identifier}")
                   for folder in KINDS.values() if (args.library / folder / identifier).exists()]
    elif re.fullmatch(r"(?:export|pack)-[0-9a-f]{32}", identifier):
        matches = [(args.exports / identifier, "exports", identifier)]
    else:
        raise ArchiveError("Use an asset UUID, export-UUID, or pack-UUID from the inventory")
    if len(matches) != 1:
        raise ArchiveError("Identifier is missing or ambiguous")
    return load_item(*matches[0])


def trash_record(args, directory: Path, *, verify: bool = False) -> tuple[dict, dict]:
    real_directory(directory)
    if not IDENTIFIER.fullmatch(directory.name):
        raise ArchiveError("Invalid Trash identifier")
    names = {path.name for path in directory.iterdir()}
    if names != {"trash.json", "payload"}:
        raise ArchiveError("Incomplete or unregistered Trash entry; left untouched")
    tombstone = metadata(directory / "trash.json")
    if (tombstone.get("trash_id") != directory.name
            or tombstone.get("library") != str(args.library)
            or tombstone.get("exports") != str(args.exports)):
        raise ArchiveError("Trash record belongs to different storage roots")
    timestamp(tombstone.get("trashed_utc"))
    item = load_item(directory / "payload", tombstone.get("root"), tombstone.get("relative", ""), verify=verify)
    if item["id"] != tombstone.get("item_id"):
        raise ArchiveError("Trash payload identity differs from its record")
    return tombstone, item


def trash_inventory(args, verify: bool = False) -> tuple[list[dict], list[dict]]:
    root = args.library / ".trash"
    if not root.exists() and not root.is_symlink():
        return [], []
    real_directory(root)
    result, skipped = [], []
    directories = sorted(root.iterdir())
    if len(directories) > MAX_ITEMS:
        raise ArchiveError("Trash inventory exceeds 10,000 entries")
    for directory in directories:
        try:
            tombstone, item = trash_record(args, directory, verify=verify)
            result.append({"directory": directory, "tombstone": tombstone, "item": item})
        except (OSError, ArchiveError) as exc:
            skipped.append({"path": str(directory), "reason": str(exc)})
    return result, skipped


def stats(args) -> dict:
    items, skipped = scan(args)
    trash, trash_skipped = trash_inventory(args)
    categories = {kind: {"count": 0, "bytes": 0, "protected_count": 0, "protected_bytes": 0}
                  for kind in (*KINDS, "export")}
    for item in items:
        row = categories[item["kind"]]
        row["count"] += 1
        row["bytes"] += item["bytes"]
        if item["protection"]:
            row["protected_count"] += 1
            row["protected_bytes"] += item["bytes"]
    return {"categories": categories, "trash_count": len(trash),
            "trash_bytes": sum(row["item"]["bytes"] + (row["directory"] / "trash.json").stat().st_size for row in trash),
            "filesystem_free_bytes": shutil.disk_usage(args.library).free,
            "items": [public(item) for item in items], "skipped": skipped + trash_skipped,
            "notes": ["Counts use logical file bytes, not filesystem allocation or snapshots.",
                      "Trash still occupies space; only purge can release its files.",
                      "Unregistered files are reported and never cleaned. Model storage is outside this inventory."]}


def pin(args) -> dict:
    item = locate(args, args.identifier)
    with lock(item["path"], exclusive=True, create=True):
        item = load_item(item["path"], item["root"], item["relative"])
        record = item["record"]
        record["pinned"] = not args.off
        record["updated_utc"] = now()
        atomic_metadata(item["path"] / item["metadata_name"], record)
    return {"id": item["id"], "pinned": not args.off}


def eligible(item: dict, args, cutoff: dt.datetime) -> bool:
    return (item["kind"] in args.kinds and not item["protection"]
            and item["created"] <= cutoff and item["bytes"] >= args.min_mib * 1024 * 1024)


def cleanup(args) -> dict:
    cutoff = dt.datetime.now(UTC) - dt.timedelta(days=args.older_than_days)
    items, skipped = scan(args)
    candidates = sorted((item for item in items if eligible(item, args, cutoff)), key=lambda item: item["created"])
    result = {"mode": "move_to_trash" if args.apply else "preview", "cutoff_utc": cutoff.isoformat(),
              "candidates": [public(item) for item in candidates],
              "candidate_bytes": sum(item["bytes"] for item in candidates),
              "protected": [public(item) for item in items if item["protection"]],
              "moved": [], "skipped": skipped, "bytes_freed": 0}
    if not args.apply:
        return result
    trash_root = args.library / ".trash"
    trash_root.mkdir(mode=0o2770, exist_ok=True)
    real_directory(trash_root)
    for candidate in candidates:
        destination = None
        moved = False
        try:
            with lock(candidate["path"], exclusive=True, create=True):
                item = load_item(candidate["path"], candidate["root"], candidate["relative"], verify=True)
                if not eligible(item, args, cutoff):
                    raise ArchiveError("Eligibility changed after preview")
                identifier = uuid.uuid4().hex
                destination = trash_root / identifier
                destination.mkdir(mode=0o2770)
                tombstone = {"schema_version": VERSION, "trash_id": identifier, "trashed_utc": now(),
                    "library": str(args.library), "exports": str(args.exports),
                    "root": item["root"], "relative": item["relative"], "item_id": item["id"],
                    "bytes_at_removal": item["bytes"]}
                atomic_metadata(destination / "trash.json", tombstone)
                # Deliberately no copy-and-delete fallback across filesystems.
                os.rename(item["path"], destination / "payload")
                moved = True
                result["moved"].append({"id": item["id"], "trash_id": identifier, "bytes": item["bytes"]})
        except (OSError, ArchiveError) as exc:
            result["skipped"].append({"id": candidate["id"], "reason": str(exc)})
        finally:
            if destination is not None and not moved:
                # A signal can arrive after rename succeeds but before moved is
                # assigned. Never erase the recovery record for an existing payload.
                payload = destination / "payload"
                if not payload.exists() and not payload.is_symlink():
                    (destination / "trash.json").unlink(missing_ok=True)
                    destination.rmdir()
    return result


def show_trash(args) -> dict:
    rows, skipped = trash_inventory(args)
    return {"trash": [{**public(row["item"]), "trash_id": row["tombstone"]["trash_id"],
                       "trashed_utc": row["tombstone"]["trashed_utc"]} for row in rows], "skipped": skipped}


def restore(args) -> dict:
    if not IDENTIFIER.fullmatch(args.trash_id):
        raise ArchiveError("Invalid Trash identifier")
    root = args.library / ".trash"
    real_directory(root)
    directory = root / args.trash_id
    tombstone, item = trash_record(args, directory)
    with lock(item["path"], exclusive=True, create=True):
        tombstone, item = trash_record(args, directory, verify=True)
        base = args.library if item["root"] == "library" else args.exports
        destination = base / item["relative"]
        real_directory(destination.parent)
        if destination.exists() or destination.is_symlink():
            raise ArchiveError("Restore destination already exists; it will not be overwritten")
        os.rename(item["path"], destination)
        (directory / "trash.json").unlink()
        directory.rmdir()
    return {"restored": item["id"], "path": str(destination)}


def purge(args) -> dict:
    cutoff = dt.datetime.now(UTC) - dt.timedelta(days=args.older_than_days)
    rows, skipped = trash_inventory(args)
    candidates, protected = [], []
    for row in rows:
        entry = {**public(row["item"]), "trash_id": row["tombstone"]["trash_id"],
                 "trashed_utc": row["tombstone"]["trashed_utc"]}
        if row["item"]["protection"]:
            protected.append(entry)
        elif timestamp(row["tombstone"]["trashed_utc"]) <= cutoff:
            candidates.append((row, entry))
    result = {"mode": "permanent_purge" if args.apply else "preview", "cutoff_utc": cutoff.isoformat(),
              "candidates": [entry for _, entry in candidates], "protected": protected,
              "candidate_bytes": sum(entry["bytes"] for _, entry in candidates),
              "purged": [], "deleted_logical_bytes": 0, "skipped": skipped,
              "note": "Actual free space also depends on snapshots, open file handles, compression, and filesystem allocation."}
    if not args.apply:
        return result
    if not shutil.rmtree.avoids_symlink_attacks:
        raise ArchiveError("This Python/platform cannot safely purge directory trees")
    free_before = shutil.disk_usage(args.library).free
    for row, entry in candidates:
        try:
            with lock(row["item"]["path"], exclusive=True, create=True):
                tombstone, item = trash_record(args, row["directory"], verify=True)
                if item["protection"] or timestamp(tombstone["trashed_utc"]) > cutoff:
                    raise ArchiveError("Purge eligibility changed after preview")
                total = item["bytes"] + (row["directory"] / "trash.json").stat().st_size
                shutil.rmtree(row["directory"])
                result["purged"].append(entry["trash_id"])
                result["deleted_logical_bytes"] += total
        except (OSError, ArchiveError) as exc:
            result["skipped"].append({"trash_id": entry["trash_id"], "reason": str(exc)})
    result["filesystem_free_change_bytes"] = shutil.disk_usage(args.library).free - free_before
    return result


def finite_nonnegative(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed) or parsed < 0 or parsed > 365000:
        raise argparse.ArgumentTypeError("Value must be finite and between 0 and 365000")
    return parsed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, default=Path("/opt/models/voice-chat/audio"))
    parser.add_argument("--exports", type=Path, default=Path("/opt/models/voice-chat/exports"))
    parser.add_argument("--version", action="version", version=VERSION)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("stats", help="Logical sizes, protections, items, and unmanaged entries")
    pin_parser = commands.add_parser("pin", help="Protect a managed asset/export, or --off to unpin")
    pin_parser.add_argument("identifier")
    pin_parser.add_argument("--off", action="store_true")
    clean_parser = commands.add_parser("cleanup", help="Preview age/size-filtered cleanup; --apply moves to Trash")
    clean_parser.add_argument("--older-than-days", type=finite_nonnegative, required=True)
    clean_parser.add_argument("--min-mib", type=finite_nonnegative, default=0)
    clean_parser.add_argument("--kinds", choices=["generated", "recording", "export"], nargs="+", default=["generated", "recording", "export"])
    clean_parser.add_argument("--apply", action="store_true")
    commands.add_parser("trash", help="List recoverable Trash entries")
    restore_parser = commands.add_parser("restore", help="Restore one Trash entry without overwriting anything")
    restore_parser.add_argument("trash_id")
    purge_parser = commands.add_parser("purge", help="Preview Trash expiry; --apply permanently deletes eligible entries")
    purge_parser.add_argument("--older-than-days", type=finite_nonnegative, required=True)
    purge_parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    os.umask(0o007)
    try:
        if os.geteuid() == 0:
            raise ArchiveError("Run as the non-root voice account, not root")
        for name in ("library", "exports"):
            path = Path(os.path.abspath(getattr(args, name).expanduser()))
            real_directory(path)
            setattr(args, name, path)
        if args.library == args.exports or args.library in args.exports.parents or args.exports in args.library.parents:
            raise ArchiveError("Audio library and exports must be separate, non-overlapping directories")
        mutating = args.command in {"pin", "restore"} or bool(getattr(args, "apply", False))
        with lock(args.library, exclusive=mutating, name=".archive.lock", create=mutating):
            result = {"stats": stats, "pin": pin, "cleanup": cleanup, "trash": show_trash,
                      "restore": restore, "purge": purge}[args.command](args)
        print(json.dumps({"schema_version": VERSION, "generated_utc": now(), **result}, indent=2, ensure_ascii=False, allow_nan=False))
        return 0
    except (OSError, ArchiveError, ValueError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(json.dumps({"error": "Interrupted. Earlier moves or purges may have completed; inspect stats and trash before retrying."}), file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
