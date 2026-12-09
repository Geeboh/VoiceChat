#!/usr/bin/env python3
"""Local audio import/export/pack helper. Run as service user voice.

Python standard library only; installed ffmpeg and ffprobe are required.
This is a Linux CLI, not a web upload/download service. Source files stay untouched.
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
import resource
import selectors
import shutil
import stat
import subprocess
import sys
import time
import uuid
import zipfile

VERSION = "0.2.0"
KINDS = {"reference": "refs", "generated": "generated", "recording": "recordings"}
FORMATS = "wav,flac,ogg,mp3,matroska,webm,mov,aac,aiff,caf,w64,wv,ape"
MAX_PACK = 2 * 1024**3
MAX_TEXT = 1024**2
MAX_METADATA = 256 * 1024


class AssetError(Exception):
    pass


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def json_bytes(value) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024**2), b""):
            result.update(chunk)
    return result.hexdigest()


def write_new(path: Path, data: bytes) -> None:
    with path.open("xb") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def publish_json(path: Path, value) -> None:
    pending = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".pending")
    try:
        write_new(pending, json_bytes(value))
        os.link(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def copy_new(source: Path, destination: Path, max_bytes: int) -> None:
    count = 0
    with source.open("rb") as original, destination.open("xb") as output:
        for chunk in iter(lambda: original.read(1024**2), b""):
            count += len(chunk)
            if count > max_bytes:
                raise AssetError("File size exceeds the configured cap.")
            output.write(chunk)
        output.flush()
        os.fsync(output.fileno())


def tool(command: list[str], timeout: float, *, hash_stdout: bool = False,
         max_stdout: int = MAX_TEXT, max_file: int | None = None):
    """Bound execution, captured output, and files written by a codec process."""
    def limit_file():
        resource.setrlimit(resource.RLIMIT_FSIZE, (max_file, max_file))
    environment = dict(os.environ)
    environment.pop("FFREPORT", None)
    environment["AV_LOG_FORCE_NOCOLOR"] = "1"
    try:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=environment, preexec_fn=limit_file if max_file else None)
    except OSError as exc:
        raise AssetError(f"Cannot run {command[0]}; install ffmpeg and ffprobe.") from exc
    outputs = {"stdout": bytearray(), "stderr": bytearray()}
    counts = {"stdout": 0, "stderr": 0}
    hashed = hashlib.sha256()
    deadline = time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as selector:
            for stream, label in ((process.stdout, "stdout"), (process.stderr, "stderr")):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, label)
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssetError(f"{command[0]} exceeded its {timeout:g}-second deadline.")
                for key, _ in selector.select(min(remaining, 0.2)):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    label = key.data
                    counts[label] += len(chunk)
                    if counts[label] > (max_stdout if label == "stdout" else 32768):
                        raise AssetError(f"{command[0]} exceeded its diagnostic/decoded-output cap.")
                    if label == "stdout" and hash_stdout:
                        hashed.update(chunk)
                    else:
                        outputs[label].extend(chunk)
            try:
                code = process.wait(timeout=max(0.01, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise AssetError(f"{command[0]} exceeded its deadline.") from None
        if code:
            detail = outputs["stderr"].decode("utf-8", "replace")[-3000:].strip()
            raise AssetError(f"{command[0]} failed ({code}): {detail}")
        return (hashed.hexdigest(), counts["stdout"]) if hash_stdout else bytes(outputs["stdout"])
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()
        process.stderr.close()


def input_options() -> list[str]:
    return ["-protocol_whitelist", "file,pipe", "-format_whitelist", FORMATS]


def probe(path: Path, args) -> dict:
    size = path.stat().st_size
    if not path.is_file() or not 0 < size <= args.max_bytes:
        raise AssetError("Audio must be a nonempty regular file within --max-mib.")
    raw = tool(["ffprobe", "-v", "error", *input_options(), "-show_entries",
        "stream=codec_type,codec_name,sample_fmt,sample_rate,channels,bits_per_sample,bits_per_raw_sample,duration:format=format_name,duration",
        "-of", "json", str(path)], min(30, args.timeout_seconds))
    try:
        info = json.loads(raw)
        streams = info.get("streams", [])
        if len(streams) != 1 or streams[0].get("codec_type") != "audio":
            raise AssetError("Exactly one audio stream and no other streams are required.")
        stream = streams[0]
        duration = float(info.get("format", {}).get("duration") or stream.get("duration") or 0)
        rate, channels = int(stream["sample_rate"]), int(stream["channels"])
        bits = int(stream.get("bits_per_raw_sample") or stream.get("bits_per_sample") or 0)
        if not bits and stream.get("sample_fmt", "").rstrip("p") == "s16":
            bits = 16
        if not math.isfinite(duration) or not 0 < duration <= args.max_seconds:
            raise AssetError("Missing/invalid duration, or audio exceeds --max-seconds.")
        if not 8000 <= rate <= 192000 or not 1 <= channels <= 8:
            raise AssetError("Supported range: 8–192 kHz and 1–8 channels.")
        codec = stream.get("codec_name", "unknown")
        linear_pcm = bool(re.fullmatch(r"pcm_[su](?:8|16|24|32|64)(?:le|be)?", codec))
        lossless = linear_pcm or codec.startswith("pcm_f") or codec in {"flac", "alac", "wavpack", "ape"}
        integer_safe = stream.get("sample_fmt", "").rstrip("p") in {"u8", "s16", "s32"} and 0 < bits <= 24
        return {"codec": codec, "container": info.get("format", {}).get("format_name"),
                "sample_format": stream.get("sample_fmt"), "sample_rate": rate, "channels": channels,
                "bits_per_sample": bits or None, "duration_seconds": duration, "bytes": size,
                "source_codec_lossy": not lossless, "linear_integer_pcm": linear_pcm,
                "flac_precision_safe": integer_safe}
    except (KeyError, ValueError, TypeError) as exc:
        raise AssetError("ffprobe returned incomplete or invalid audio metadata.") from exc


def pcm_hash(path: Path, info: dict, args) -> dict:
    width = 2 if info["bits_per_sample"] <= 16 else 4
    sample_format = "s16le" if width == 2 else "s32le"
    cap = math.ceil((info["duration_seconds"] + 1) * info["sample_rate"] * info["channels"] * width)
    checksum, size = tool(["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", *input_options(),
        "-i", str(path), "-map", "0:a:0", "-c:a", "pcm_" + sample_format,
        "-f", sample_format, "pipe:1"], args.timeout_seconds, hash_stdout=True, max_stdout=cap)
    return {"sha256": checksum, "decoded_bytes": size, "canonical_pcm": sample_format}


def transcode(source: Path, target: Path, format_name: str, info: dict, args) -> tuple[dict, dict]:
    settings = {"format": format_name, "normalization": False, "silence_trimming": False}
    codec_args = []
    if format_name == "flac":
        if not info["flac_precision_safe"] and not args.allow_precision_conversion:
            raise AssetError("FLAC would change floating/unknown/high precision. Use --format original, or explicitly --allow-precision-conversion for 24-bit integer FLAC.")
        bits = 16 if info["flac_precision_safe"] and info["bits_per_sample"] <= 16 else 24
        codec_args = ["-c:a", "flac", "-compression_level", "8", "-sample_fmt", "s16" if bits == 16 else "s32",
                      "-bits_per_raw_sample", str(bits)]
        settings.update(output_bits=bits, resampling=False,
                        precision_conversion=not info["flac_precision_safe"])
    elif format_name == "opus":
        if info["channels"] > 2:
            raise AssetError("Opus export/import supports mono or stereo only. Use --format original; no automatic downmix is performed.")
        bitrate = args.opus_kbps or (48 if info["channels"] == 1 else 96)
        codec_args = ["-c:a", "libopus", "-b:a", f"{bitrate}k", "-vbr", "on",
                      "-application", "audio", "-ar", "48000"]
        settings.update(lossy=True, bitrate_kbps=bitrate, output_sample_rate=48000,
                        resampling=info["sample_rate"] != 48000)
    elif format_name == "wav":
        fmt = (info.get("sample_format") or "").rstrip("p")
        if fmt in {"flt", "dbl"}:
            codec = "pcm_f32le" if fmt == "flt" else "pcm_f64le"
        else:
            bits = info["bits_per_sample"] or 32
            codec = "pcm_s16le" if bits <= 16 else "pcm_s24le" if bits <= 24 else "pcm_s32le" if bits <= 32 else "pcm_s64le"
        codec_args = ["-c:a", codec]
        settings.update(codec=codec, resampling=False)
    tool(["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-n", *input_options(),
          "-i", str(source), "-map", "0:a:0", "-map_metadata", "-1", "-vn", "-sn", "-dn",
          *codec_args, str(target)], args.timeout_seconds, max_file=args.max_bytes)
    output = probe(target, args)
    if output["channels"] != info["channels"]:
        raise AssetError("Converted audio unexpectedly changed channel count.")
    if format_name != "opus" and output["sample_rate"] != info["sample_rate"]:
        raise AssetError("Converted audio unexpectedly changed sample rate.")
    if abs(output["duration_seconds"] - info["duration_seconds"]) > 0.15:
        raise AssetError("Converted duration differs unexpectedly; output was rejected.")
    if format_name == "flac" and info["flac_precision_safe"]:
        before, after = pcm_hash(source, info, args), pcm_hash(target, info, args)
        if before != after:
            raise AssetError("FLAC decoded PCM hash/length verification failed; no asset was committed.")
        settings["decoded_pcm_equality_verified"] = before
    else:
        settings["decoded_pcm_equality_verified"] = False
    return output, settings


def file_record(path: Path, role: str) -> dict:
    return {"role": role, "bytes": path.stat().st_size, "sha256": digest(path)}


def new_directory(root: Path, prefix: str = "") -> tuple[str, Path]:
    root.mkdir(parents=True, exist_ok=True, mode=0o2770)
    for _ in range(3):
        identifier = uuid.uuid4().hex
        target = root / (prefix + identifier)
        try:
            target.mkdir(mode=0o2770)
            return identifier, target
        except FileExistsError:
            continue
    raise AssetError("Could not reserve a unique asset/export identifier.")


@contextlib.contextmanager
def locked(directory: Path, exclusive: bool = False):
    with (directory / ".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield


def read_metadata(path: Path) -> dict:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_METADATA:
        raise AssetError("Missing, oversized, or symlinked metadata file.")
    try:
        value = json.loads(path.read_text(encoding="utf-8"), parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise AssetError("Metadata must be a finite JSON object.") from exc
    if not isinstance(value, dict):
        raise AssetError("Metadata must be a JSON object.")
    return value


def locate(library: Path, identifier: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", identifier):
        raise AssetError("Asset ID must be exactly 32 lowercase hexadecimal characters.")
    matches = [library / folder / identifier for folder in KINDS.values()
               if (library / folder / identifier / "manifest.json").is_file()]
    if len(matches) != 1 or matches[0].is_symlink() or not matches[0].resolve().is_relative_to(library):
        raise AssetError("Asset not found, ambiguous, or outside the managed library.")
    return matches[0]


def asset_manifest(directory: Path) -> dict:
    value = read_metadata(directory / "manifest.json")
    if value.get("asset_id") != directory.name or value.get("kind") not in KINDS:
        raise AssetError("Asset manifest identity is invalid.")
    return value


def asset_file(directory: Path, manifest: dict, name: str) -> Path:
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in {".", ".."}:
        raise AssetError("Invalid managed filename.")
    path = directory / name
    record = manifest.get("files", {}).get(name)
    if not record or path.is_symlink() or not path.is_file() or path.resolve().parent != directory.resolve():
        raise AssetError("Missing or invalid managed asset file.")
    if path.stat().st_size != record.get("bytes") or digest(path) != record.get("sha256"):
        raise AssetError("Asset file checksum/size mismatch.")
    return path


def import_asset(args) -> dict:
    source = Path(args.input).expanduser().resolve(strict=True)
    before_stat = source.stat()
    if not stat.S_ISREG(before_stat.st_mode):
        raise AssetError("Import source must be a local regular file.")
    info = probe(source, args)
    original_hash = digest(source)
    chosen = args.format
    if chosen == "auto":
        if args.kind == "recording":
            chosen = "original" if info["codec"] == "opus" and args.opus_kbps is None else "opus"
        else:
            chosen = "flac" if info["linear_integer_pcm"] and info["flac_precision_safe"] else "original"
    kind_root = args.library / KINDS[args.kind]
    if kind_root.is_symlink() or (kind_root.exists() and kind_root.resolve().parent != args.library):
        raise AssetError("Asset kind directory must stay inside the managed library.")
    identifier, directory = new_directory(kind_root)
    committed = False
    try:
        with locked(directory, True):
            suffix = source.suffix.lower().lstrip(".")
            suffix = suffix if re.fullmatch(r"[a-z0-9]{1,8}", suffix) else "bin"
            master = directory / ("master." + (suffix if chosen == "original" else chosen))
            if chosen == "original":
                copy_new(source, master, args.max_bytes)
                output, settings = info, {"format": "original", "byte_identical_source": True,
                                         "normalization": False, "resampling": False, "silence_trimming": False}
            else:
                output, settings = transcode(source, master, chosen, info, args)
            files = {master.name: file_record(master, "master")}
            original_file = master.name if chosen == "original" else None
            if args.keep_original and not original_file:
                original = directory / ("original." + suffix)
                copy_new(source, original, args.max_bytes)
                files[original.name] = file_record(original, "original")
                original_file = original.name
            for key, limit in (("transcript", MAX_TEXT), ("settings", MAX_METADATA)):
                external = getattr(args, key)
                if not external:
                    continue
                external_path = Path(external).expanduser().resolve(strict=True)
                if not external_path.is_file() or external_path.stat().st_size > limit:
                    raise AssetError(f"{key} is not a regular file within its size cap.")
                if key == "settings":
                    data = json_bytes(read_metadata(external_path))
                    name = "settings.json"
                else:
                    data = external_path.read_bytes()
                    data.decode("utf-8")
                    name = "transcript.txt"
                write_new(directory / name, data)
                files[name] = file_record(directory / name, key)
            after_stat = source.stat()
            if (before_stat.st_size, before_stat.st_mtime_ns, before_stat.st_ino) != (after_stat.st_size, after_stat.st_mtime_ns, after_stat.st_ino) or digest(source) != original_hash:
                raise AssetError("Source changed during import; asset was rejected.")
            if original_file and files[original_file]["sha256"] != original_hash:
                raise AssetError("Original-copy checksum verification failed.")
            manifest = {"schema_version": VERSION, "asset_id": identifier, "kind": args.kind,
                "title": args.title or source.stem, "created_utc": now(),
                "pinned": False, "referenced_by": [], "used_by": [],
                "source": {"filename": source.name, "sha256": original_hash, "audio": info,
                           "stored_original_file": original_file, "external_source_untouched": True},
                "master": {"file": master.name, "audio": output, "conversion": settings},
                "files": files, "provenance": {"helper_version": VERSION,
                    "ffmpeg_version": tool(["ffmpeg", "-version"], 10).decode("utf-8", "replace").splitlines()[0]},
                "notes": ["Lossy source quality is not restored by FLAC/WAV conversion.",
                          "PCM equality describes decoded samples, not original container metadata or byte identity.",
                          "Reference audio/settings are portable; engine-specific voice embeddings are not supplied or guaranteed portable."]}
            data = json_bytes(manifest)
            if len(data) > MAX_METADATA:
                raise AssetError("Manifest exceeds its metadata cap.")
            temporary = directory / ".manifest.pending"
            write_new(temporary, data)
            # Atomic, no-overwrite commit: readers only discover manifest.json.
            os.link(temporary, directory / "manifest.json")
            temporary.unlink()
            committed = True
        return {"asset_id": identifier, "kind": args.kind, "directory": str(directory), "master": master.name,
                "format": chosen, "original_file_retained": original_file is not None,
                "pcm_equality_verified": bool(settings.get("decoded_pcm_equality_verified"))}
    finally:
        if not committed:
            shutil.rmtree(directory)


def export_asset(args) -> dict:
    directory = locate(args.library, args.asset_id)
    identifier, destination = new_directory(args.exports, "export-")
    committed = False
    try:
        with locked(directory):
            manifest = asset_manifest(directory)
            name = manifest["source"].get("stored_original_file") if args.format == "original" else manifest["master"]["file"]
            if not name:
                raise AssetError("Native original bytes were not retained. Export FLAC/WAV, or import with --keep-original next time; the external source remains untouched.")
            source = asset_file(directory, manifest, name)
            info = probe(source, args)
            same = args.format == "original" or (args.format == "flac" and info["codec"] == "flac") or (args.format == "opus" and info["codec"] == "opus" and args.opus_kbps is None)
            output = destination / ("audio" + source.suffix if args.format == "original" else "audio." + args.format)
            if same:
                copy_new(source, output, args.max_bytes)
                converted, settings = info, {"byte_identical_copy": True, "format": args.format}
            else:
                converted, settings = transcode(source, output, args.format, info, args)
            record = {"schema_version": VERSION, "export_id": identifier, "asset_id": args.asset_id,
                "created_utc": now(), "file": output.name, "audio": converted, "conversion": settings,
                "pinned": False, "referenced_by": [], "used_by": [],
                "checksum": file_record(output, "export"), "source_file": name,
                "source_sha256": manifest["files"][name]["sha256"], "source_codec_lossy": manifest["source"]["audio"]["source_codec_lossy"]}
            publish_json(destination / "export.json", record)
            committed = True
            return {"export_id": identifier, "asset_id": args.asset_id, "audio": str(output), "metadata": str(destination / "export.json")}
    finally:
        if not committed:
            shutil.rmtree(destination)


def pack_assets(args) -> dict:
    identifiers = list(dict.fromkeys(args.asset_ids))
    if not 1 <= len(identifiers) <= 100:
        raise AssetError("Pack requires 1–100 unique asset IDs.")
    directories = [(identifier, locate(args.library, identifier)) for identifier in identifiers]
    pack_id, destination = new_directory(args.exports, "pack-")
    committed = False
    try:
        checksum_lines, included, total = [], [], 0
        archive = destination / "audio-pack.zip"
        with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as bundle:
            for identifier, directory in directories:
                with locked(directory):
                    manifest = asset_manifest(directory)
                    names = {manifest["master"]["file"]}
                    names.update(name for name, record in manifest["files"].items() if record["role"] in {"transcript", "settings"})
                    original = manifest["source"].get("stored_original_file")
                    if args.include_originals and original:
                        names.add(original)
                    prefix = f"assets/{identifier}/"
                    for name in sorted(names):
                        path = asset_file(directory, manifest, name)
                        total += path.stat().st_size
                        if total > MAX_PACK:
                            raise AssetError("Selected pack content exceeds 2 GiB; select fewer assets.")
                        role = manifest["files"][name]["role"]
                        codec = (manifest["master"]["audio"]["codec"] if role == "master" else
                                 manifest["source"]["audio"]["codec"] if role == "original" else "")
                        mode = zipfile.ZIP_STORED if codec and not codec.startswith("pcm_") else zipfile.ZIP_DEFLATED
                        bundle.write(path, prefix + name, compress_type=mode)
                        checksum_lines.append(f"{manifest['files'][name]['sha256']}  {prefix}{name}\n")
                    data = json_bytes(manifest)
                    bundle.writestr(prefix + "manifest.json", data)
                    checksum_lines.append(f"{hashlib.sha256(data).hexdigest()}  {prefix}manifest.json\n")
                    included.append({"asset_id": identifier, "kind": manifest["kind"], "included_files": sorted(names),
                                     "native_original_included": bool(original and original in names)})
            pack = {"schema_version": VERSION, "pack_id": pack_id, "created_utc": now(), "assets": included,
                    "uncompressed_audio_and_sidecar_bytes": total,
                    "notes": ["Compressed media use ZIP_STORED; JSON/text and uncompressed media use DEFLATE.",
                              "Checksums cover every entry except checksums.sha256 itself.",
                              "Only selected files are included; source hashes do not imply native originals were included.",
                              "No model weights, runtime voice embeddings, or complete voice-clone runtime are included."]}
            data = json_bytes(pack)
            bundle.writestr("pack.json", data)
            checksum_lines.append(f"{hashlib.sha256(data).hexdigest()}  pack.json\n")
            bundle.writestr("checksums.sha256", "".join(checksum_lines))
        record = {"schema_version": VERSION, "pack_id": pack_id, "asset_ids": identifiers, "created_utc": now(),
                  "pinned": False, "referenced_by": [], "used_by": [],
                  "file": archive.name, "bytes": archive.stat().st_size, "sha256": digest(archive)}
        publish_json(destination / "pack-export.json", record)
        committed = True
        return {**record, "archive": str(archive), "assets": len(identifiers)}
    finally:
        if not committed:
            shutil.rmtree(destination)


def list_assets(args) -> dict:
    rows = []
    for kind, folder in KINDS.items():
        if args.kind and kind != args.kind:
            continue
        location = args.library / folder
        if not location.is_dir() or location.is_symlink() or location.resolve().parent != args.library:
            continue
        for directory in sorted(location.iterdir()):
            if len(rows) >= args.limit:
                break
            if not re.fullmatch(r"[0-9a-f]{32}", directory.name) or directory.is_symlink() or not (directory / "manifest.json").is_file():
                continue
            with locked(directory):
                manifest = asset_manifest(directory)
                rows.append({"asset_id": manifest["asset_id"], "kind": kind, "title": manifest["title"],
                    "created_utc": manifest["created_utc"], "master": manifest["master"],
                    "pinned": bool(manifest.get("pinned")), "referenced_by": manifest.get("referenced_by", []),
                    "used_by": manifest.get("used_by", []),
                    "original_file_retained": bool(manifest["source"].get("stored_original_file")),
                    "files": manifest["files"]})
    return {"assets": rows, "returned": len(rows), "limit": args.limit}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--library", type=Path, default=Path("/opt/models/voice-chat/audio"))
    parser.add_argument("--exports", type=Path, default=Path("/opt/models/voice-chat/exports"), help="Operator-controlled managed export root")
    parser.add_argument("--max-mib", type=int, default=512, help="Input/output file cap, 1–4096 MiB; default 512")
    parser.add_argument("--max-seconds", type=float, default=3600, help="Audio duration cap, default one hour")
    parser.add_argument("--timeout-seconds", type=float, default=300, help="Each codec/hash job deadline; ffprobe at most 30 s")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("import", help="Import a local file without changing its source")
    add.add_argument("input")
    add.add_argument("--kind", required=True, choices=KINDS)
    add.add_argument("--format", default="auto", choices=("auto", "flac", "opus", "original"))
    add.add_argument("--title")
    add.add_argument("--transcript", help="Optional UTF-8 transcript file, maximum 1 MiB")
    add.add_argument("--settings", help="Optional JSON object containing voice/model/settings/performance provenance, maximum 256 KiB")
    add.add_argument("--keep-original", action="store_true", help="Keep native source bytes as well as a converted master; identical files are not duplicated")
    export = commands.add_parser("export", help="Write a new managed download directory")
    export.add_argument("asset_id")
    export.add_argument("--format", required=True, choices=("flac", "opus", "wav", "original"))
    for command in (add, export):
        command.add_argument("--opus-kbps", type=int, help="24–256 kbps; defaults 48 mono / 96 stereo")
        command.add_argument("--allow-precision-conversion", action="store_true", help="Explicitly permit float/high/unknown precision to become 24-bit integer FLAC")
    pack = commands.add_parser("pack", help="ZIP selected masters, transcripts, settings, manifests and checksums")
    pack.add_argument("asset_ids", nargs="+")
    pack.add_argument("--include-originals", action="store_true", help="Include retained native originals where available; never recreate missing native source bytes")
    listing = commands.add_parser("list", help="List committed asset metadata as JSON")
    listing.add_argument("--kind", choices=KINDS)
    listing.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    if not 1 <= args.max_mib <= 4096 or not 0 < args.max_seconds <= 86400 or not 1 <= args.timeout_seconds <= 3600:
        parser.error("Caps must be: 1–4096 MiB, duration >0 and <=86400 seconds, timeout 1–3600 seconds")
    if getattr(args, "opus_kbps", None) is not None and not 24 <= args.opus_kbps <= 256:
        parser.error("--opus-kbps must be 24–256")
    if getattr(args, "title", None) is not None and (not args.title.strip() or len(args.title) > 240):
        parser.error("--title must contain 1–240 characters")
    if args.command == "list" and not 1 <= args.limit <= 1000:
        parser.error("--limit must be 1–1000")
    args.max_bytes = args.max_mib * 1024**2
    args.library = args.library.expanduser().resolve()
    args.exports = args.exports.expanduser().resolve()
    os.umask(0o007)
    try:
        result = {"import": import_asset, "export": export_asset, "pack": pack_assets, "list": list_assets}[args.command](args)
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return 0
    except (AssetError, OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('{"error": "Interrupted; incomplete output was removed."}', file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
