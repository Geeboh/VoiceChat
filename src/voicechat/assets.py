"""App-owned assets. UUIDs are identifiers, never user-controlled filesystem paths."""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
from pathlib import Path
from .platform_storage import (WINDOWS, UnsafeFileError, linked, plain_path, canonical_plain_path, open_regular_fd,
                               private_directory, replace_file)
import re
import stat
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile


class AssetError(ValueError):
    pass


ID = re.compile(r"^[0-9a-f]{32}$")
MAX_METADATA_BYTES = 64 * 1024
CONTAINERS = {".wav": "wav", ".flac": "flac", ".ogg": "ogg", ".opus": "ogg",
              ".mp3": "mp3", ".m4a": "m4a", ".aac": "aac", ".webm": "webm"}
# Permit self-contained audio containers only. file/pipe protocols alone still
# allow concat/HLS playlists to read other local files through nested inputs.
MEDIA_INPUT_OPTIONS = ["-protocol_whitelist", "file,pipe", "-format_whitelist",
                       "wav,flac,ogg,mp3,mov,aac,matroska,webm"]


def digest(path):
    h = hashlib.sha256()
    with open_regular(path) as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(part)
    return h.hexdigest()


def open_regular(path):
    try:
        fd = open_regular_fd(path)
    except UnsafeFileError as exc:
        raise AssetError("Expected a regular asset file") from exc
    return os.fdopen(fd, "rb")


def run_media(args, timeout=90):
    try:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=timeout, check=False)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise AssetError("Install FFmpeg/ffprobe, or use a shorter audio file") from exc
    if result.returncode:
        # Do not leak local paths, reference transcripts or full uploaded metadata.
        raise AssetError("Audio validation or conversion failed; the source upload was not committed")
    return result.stdout


def probe(path, max_seconds):
    raw = run_media(["ffprobe", "-v", "error", *MEDIA_INPUT_OPTIONS, "-show_streams",
                     "-show_format", "-of", "json", str(path)], 30)
    try:
        result = json.loads(raw)
        streams = result["streams"]
        audio = [s for s in streams if s.get("codec_type") == "audio"]
        if len(audio) != 1 or any(s.get("codec_type") != "audio" for s in streams):
            raise AssetError("Upload one audio track without video or embedded cover art")
        extension = path.suffix.lower()
        if (CONTAINERS.get(extension) not in result["format"]["format_name"].split(",")
                or (extension == ".opus" and audio[0]["codec_name"] != "opus")):
            raise AssetError("The detected audio format does not match the filename extension")
        duration_value = result.get("format", {}).get("duration")
        if duration_value in (None, "N/A"):
            duration_value = audio[0].get("duration")
        if duration_value in (None, "N/A"):
            packets = run_media(["ffprobe", "-v", "error", *MEDIA_INPUT_OPTIONS, "-select_streams", "a:0",
                                 "-show_packets", "-show_entries", "packet=pts_time,duration_time",
                                 "-of", "csv=p=0", str(path)], 30)
            first = math.inf
            last = -math.inf
            for row in packets.splitlines():
                timestamp, packet_duration = (float(value) for value in row.split(b",", 1))
                if not math.isfinite(timestamp) or not math.isfinite(packet_duration) or packet_duration <= 0:
                    raise ValueError("invalid packet timing")
                first = min(first, timestamp)
                last = max(last, timestamp + packet_duration)
            duration = last - first
            if not math.isfinite(duration):
                raise ValueError("missing audio packet timing")
        else:
            duration = float(duration_value)
        if not 0 < duration <= max_seconds or int(audio[0]["channels"]) not in (1, 2):
            raise AssetError("Audio must be mono/stereo and within the configured duration limit")
        return {"codec": audio[0]["codec_name"], "sample_format": audio[0].get("sample_fmt", ""),
                "bits_per_raw_sample": audio[0].get("bits_per_raw_sample", ""),
                "sample_rate": int(audio[0]["sample_rate"]), "channels": int(audio[0]["channels"]),
                "duration_seconds": duration}
    except AssetError:
        raise
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        raise AssetError("Audio metadata is incomplete or unsupported") from exc


def pcm_hash(path):
    return run_media(["ffmpeg", "-nostdin", "-v", "error", *MEDIA_INPUT_OPTIONS,
                      "-i", str(path), "-map", "0:a:0", "-c:a", "pcm_s32le", "-f", "hash",
                      "-hash", "sha256", "-"], 90).strip()


def lossless_flac_source(info):
    return info["codec"] == "flac" or info["codec"] in {
        "pcm_s16le", "pcm_s16be", "pcm_u8", "pcm_s8", "pcm_s24le", "pcm_s24be"}


def convert(source, destination, fmt, info, max_seconds):
    args = ["ffmpeg", "-nostdin", "-v", "error", "-n", *MEDIA_INPUT_OPTIONS,
            "-i", str(source), "-map", "0:a:0", "-map_metadata", "-1", "-vn", "-t", str(max_seconds)]
    if fmt == "opus":
        args += ["-c:a", "libopus", "-b:a", "48k" if info["channels"] == 1 else "96k", "-vbr", "on"]
    elif fmt == "flac":
        if not lossless_flac_source(info):
            raise AssetError("Keep this source in its native format; FLAC export would require an unverified precision conversion")
        args += ["-c:a", "flac", "-compression_level", "8"]
    elif fmt == "wav":
        if info["sample_format"].startswith("dbl"):
            codec = "pcm_f64le"
        elif info["sample_format"].startswith("flt"):
            codec = "pcm_f32le"
        elif info["codec"].startswith("pcm_s32") or str(info.get("bits_per_raw_sample")) == "32":
            codec = "pcm_s32le"
        else:
            codec = "pcm_s24le"
        args += ["-c:a", codec]
    else:
        raise AssetError("Unsupported audio format")
    args.append(str(destination))
    run_media(args)
    if fmt == "flac" and pcm_hash(source) != pcm_hash(destination):
        raise AssetError("Lossless conversion verification failed")


class Assets:
    def __init__(self, root, max_seconds=600):
        self.root = Path(root).absolute()
        if WINDOWS:
            try:
                self.root = canonical_plain_path(self.root)
            except OSError as exc:
                raise AssetError("Managed asset root contains an unsafe or reparse-point path") from exc
        self.max_seconds = max_seconds
        self.lock = threading.RLock()
        self.plans = {}
        if not WINDOWS and self.root.resolve() != self.root:
            raise AssetError("The managed asset root and its ancestors must not be symlinks")
        self.root.mkdir(parents=True, mode=0o770, exist_ok=True)
        if WINDOWS:
            private_directory(self.root)
        for name in ("active", "trash", "tmp"):
            child = self.root / name
            child.mkdir(mode=0o770, exist_ok=True)
            if linked(child) or not child.is_dir():
                raise AssetError("A managed asset directory is not a real directory")

    def area_directory(self, name):
        path = self.root / name
        if WINDOWS:
            try:
                if canonical_plain_path(path) != path:
                    raise UnsafeFileError("Managed asset directory changed identity")
            except OSError as exc:
                raise AssetError("A managed asset directory changed or became a reparse point") from exc
        if linked(path) or (not WINDOWS and path.resolve() != path) or not path.is_dir():
            raise AssetError("A managed asset directory changed or became a symlink")
        return path

    def directory(self, identifier, trash=False):
        if not isinstance(identifier, str) or not ID.fullmatch(identifier):
            raise AssetError("Invalid asset ID")
        path = self.area_directory("trash" if trash else "active") / identifier
        if linked(path) or not path.is_dir():
            raise AssetError("Asset does not exist")
        return path

    def read(self, identifier, trash=False):
        path = self.directory(identifier, trash)
        try:
            with open_regular(path / "manifest.json") as stream:
                raw = stream.read(MAX_METADATA_BYTES + 1)
                if len(raw) > MAX_METADATA_BYTES:
                    raise ValueError("Metadata exceeds the supported size")
                data = json.loads(raw)
        except (OSError, ValueError) as exc:
            raise AssetError("Asset metadata is unreadable; retain it for inspection") from exc
        if not isinstance(data, dict):
            raise AssetError("Asset metadata is invalid; retain it for inspection")
        filename = data.get("file")
        if data.get("id") != identifier or not isinstance(filename, str) or not re.fullmatch(r"audio\.(wav|flac|ogg|opus|mp3|m4a|aac|webm)", filename):
            raise AssetError("Asset metadata is invalid; retain it for inspection")
        if not isinstance(data.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", data["sha256"]):
            raise AssetError("Asset checksum is missing")
        info = data.get("audio")
        if (data.get("schema_version") != 1 or not isinstance(data.get("title"), str)
                or len(data["title"]) > 160 or data.get("kind") not in {"reference", "generated", "recording"}
                or type(data.get("size_bytes")) is not int or data["size_bytes"] < 1
                or type(data.get("pinned")) is not bool or type(data.get("in_use")) is not bool
                or type(data.get("can_flac")) is not bool or not isinstance(info, dict)):
            raise AssetError("Asset metadata is incomplete; retain it for inspection")
        duration = info.get("duration_seconds")
        if (not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0
                or not isinstance(info.get("codec"), str) or not isinstance(info.get("sample_format"), str)
                or type(info.get("sample_rate")) is not int or info["sample_rate"] < 1
                or info.get("channels") not in (1, 2)
                or not isinstance(data.get("created_at"), (int, float)) or not math.isfinite(data["created_at"])):
            raise AssetError("Asset audio metadata is invalid; retain it for inspection")
        if linked(path / filename) or not (path / filename).is_file():
            raise AssetError("Asset audio is missing or is a symlink")
        return data

    @staticmethod
    def write_metadata(path, data):
        target = path / "manifest.json"
        fd, name = tempfile.mkstemp(prefix=".metadata-", dir=path)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
                stream.flush()
                if os.fstat(stream.fileno()).st_size > MAX_METADATA_BYTES:
                    raise AssetError("Asset metadata is too large; the previous version was retained")
                os.fsync(stream.fileno())
            os.chmod(name, 0o660)
            replace_file(name, target)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def inventory(self):
        result = {"active": [], "trash": [], "unknown_entries": 0, "automatic_cleanup": False}
        with self.lock:
            for area in ("active", "trash"):
                for path in self.area_directory(area).iterdir():
                    try:
                        item = self.read(path.name, area == "trash")
                    except (AssetError, OSError, TypeError):
                        result["unknown_entries"] += 1
                        continue
                    result[area].append(item)
                result[area].sort(key=lambda x: x.get("created_at", 0), reverse=True)
        return result

    def import_audio(self, body, filename, kind="reference", title="", consent=False, *,
                     provenance=None, transcript=None):
        extension = Path(filename).suffix.lower()
        if extension not in CONTAINERS or kind not in {"reference", "generated", "recording"}:
            raise AssetError("Unsupported audio extension or asset kind")
        identifier = uuid.uuid4().hex
        with self.lock, tempfile.TemporaryDirectory(prefix="import-", dir=self.area_directory("tmp")) as work:
            work = Path(work)
            source = work / ("source" + extension)
            source.write_bytes(body)
            info = probe(source, self.max_seconds)
            source_hash = digest(source)
            chosen = extension[1:]
            conversion = "native source retained"
            if kind == "recording":
                chosen, conversion = "opus", "lossy listening copy; source was not retained"
            elif extension != ".flac" and lossless_flac_source(info):
                chosen, conversion = "flac", "verified equal decoded integer PCM; source container was not retained"
            stage = work / "asset"
            stage.mkdir(mode=0o770)
            output = stage / ("audio." + chosen)
            if chosen == extension[1:] and kind != "recording":
                shutil.copyfile(source, output)
            else:
                convert(source, output, chosen, info, self.max_seconds)
            stored_info = probe(output, self.max_seconds)
            data = {"schema_version": 1, "id": identifier, "file": output.name,
                    "title": (title or Path(filename).name)[:160], "kind": kind,
                    "original_filename": Path(filename).name[:200], "source_sha256": source_hash,
                    "sha256": digest(output), "size_bytes": output.stat().st_size,
                    "created_at": time.time(), "pinned": kind == "reference", "in_use": False,
                    "consent_declared": bool(consent), "source_audio": info, "audio": stored_info,
                    "conversion": conversion, "can_flac": lossless_flac_source(stored_info)}
            if provenance is not None:
                data["provenance"] = dict(provenance)
            if transcript:
                data["annotations"] = {"transcript": transcript}
            os.chmod(output, 0o660)
            self.write_metadata(stage, data)
            os.rename(stage, self.area_directory("active") / identifier)
            return data

    def import_pack(self, body, max_bytes, *, consent=False):
        upload_limit = max_bytes + MAX_METADATA_BYTES + 1024
        if not isinstance(body, bytes) or not 0 < len(body) <= upload_limit:
            raise AssetError("Audio pack exceeds the configured upload limit or is empty")
        with self.lock, tempfile.TemporaryDirectory(prefix="pack-", dir=self.area_directory("tmp")) as work:
            work = Path(work)
            try:
                with zipfile.ZipFile(io.BytesIO(body)) as archive:
                    entries = archive.infolist()
                    names = [entry.filename for entry in entries]
                    if len(entries) != 3 or len(set(names)) != len(names):
                        raise AssetError("Audio pack must contain one audio file, manifest.json and SHA256SUMS")
                    if any(not name or name.startswith(("/", "\\")) or "\\" in name or
                           ".." in name.split("/") for name in names):
                        raise AssetError("Audio pack contains an unsafe path")
                    if any(entry.is_dir() or entry.flag_bits & 1 or
                           entry.compress_type != zipfile.ZIP_STORED or
                           stat.S_ISLNK(entry.external_attr >> 16) or
                           stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
                           for entry in entries):
                        raise AssetError("Audio pack contains a link, encrypted file or unsupported compression")
                    by_name = {entry.filename: entry for entry in entries}
                    if "manifest.json" not in by_name or "SHA256SUMS" not in by_name:
                        raise AssetError("Audio pack is missing its manifest or checksum file")
                    audio_entries = [entry for entry in entries
                                     if entry.filename not in {"manifest.json", "SHA256SUMS"}]
                    if len(audio_entries) != 1:
                        raise AssetError("Audio pack must contain exactly one audio file")
                    metadata, checksums = by_name["manifest.json"], by_name["SHA256SUMS"]
                    audio_entry = audio_entries[0]
                    if (metadata.file_size > MAX_METADATA_BYTES or checksums.file_size > 512 or
                            not 0 < audio_entry.file_size <= max_bytes or
                            sum(entry.file_size for entry in entries) > max_bytes + MAX_METADATA_BYTES + 512):
                        raise AssetError("Audio pack expands beyond the configured limit")
                    manifest_bytes = archive.read(metadata)
                    sums = archive.read(checksums).decode("ascii")
                    expected_sums = {}
                    for line in sums.splitlines():
                        match = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9_.-]+)", line)
                        if not match or match[2] in expected_sums:
                            raise AssetError("Audio pack checksum list is invalid")
                        expected_sums[match[2]] = match[1]
                    if set(expected_sums) != {"manifest.json", audio_entry.filename}:
                        raise AssetError("Audio pack checksum list does not match its files")
                    if hashlib.sha256(manifest_bytes).hexdigest() != expected_sums["manifest.json"]:
                        raise AssetError("Audio pack manifest checksum mismatch")
                    def unique_object(pairs):
                        result = {}
                        for key, value in pairs:
                            if key in result:
                                raise AssetError("Audio pack manifest contains duplicate fields")
                            result[key] = value
                        return result
                    data = json.loads(manifest_bytes, object_pairs_hook=unique_object)
                    identifier = data.get("id") if isinstance(data, dict) else None
                    filename = data.get("file") if isinstance(data, dict) else None
                    if (not isinstance(identifier, str) or not ID.fullmatch(identifier) or
                            not isinstance(filename, str) or filename != audio_entry.filename or
                            not re.fullmatch(r"audio\.(wav|flac|ogg|opus|mp3|m4a|aac|webm)", filename)):
                        raise AssetError("Audio pack asset identity or filename is invalid")
                    if (type(data.get("schema_version")) is not int or data["schema_version"] != 1 or
                            not isinstance(data.get("title"), str) or
                            len(data["title"]) > 160 or data.get("kind") not in {"reference", "generated", "recording"} or
                            type(data.get("size_bytes")) is not int or data["size_bytes"] != audio_entry.file_size or
                            not isinstance(data.get("sha256"), str) or data["sha256"] != expected_sums[filename] or
                            not isinstance(data.get("source_sha256"), str) or
                            not re.fullmatch(r"[0-9a-f]{64}", data["source_sha256"]) or
                            type(data.get("pinned")) is not bool or type(data.get("in_use")) is not bool or
                            type(data.get("can_flac")) is not bool or
                            type(data.get("consent_declared")) is not bool or
                            not isinstance(data.get("original_filename"), str) or len(data["original_filename"]) > 200 or
                            not isinstance(data.get("conversion"), str) or len(data["conversion"]) > 1000 or
                            not isinstance(data.get("created_at"), (int, float)) or
                            isinstance(data["created_at"], bool) or not math.isfinite(data["created_at"])):
                        raise AssetError("Audio pack manifest is incomplete or invalid")
                    annotations = data.get("annotations", {})
                    annotation_limits = {"transcript": 8000, "delivery": 32031, "voice": 120}
                    if (not isinstance(annotations, dict) or set(annotations) - set(annotation_limits) or
                            any(not isinstance(value, str) or len(value) > annotation_limits[key]
                                for key, value in annotations.items())):
                        raise AssetError("Audio pack annotations are invalid")
                    source_audio = data.get("source_audio")
                    def valid_audio_info(info):
                        duration = info.get("duration_seconds") if isinstance(info, dict) else None
                        return (isinstance(duration, (int, float)) and not isinstance(duration, bool) and
                                math.isfinite(duration) and 0 < duration <= self.max_seconds and
                                isinstance(info.get("codec"), str) and
                                isinstance(info.get("sample_format"), str) and
                                isinstance(info.get("bits_per_raw_sample"), str) and
                                type(info.get("sample_rate")) is int and info["sample_rate"] > 0 and
                                type(info.get("channels")) is int and info["channels"] in (1, 2))
                    if not valid_audio_info(source_audio):
                        raise AssetError("Audio pack source provenance is invalid")
                    provenance = data.get("provenance", {})
                    if (not isinstance(provenance, dict) or
                            any(not isinstance(key, str) or not isinstance(value, str)
                                for key, value in provenance.items())):
                        raise AssetError("Audio pack provenance is invalid")
                    stage = work / "asset"
                    stage.mkdir(mode=0o770)
                    audio_path = stage / filename
                    audio_hash = hashlib.sha256()
                    audio_size = 0
                    with archive.open(audio_entry) as source, audio_path.open("xb") as destination:
                        while chunk := source.read(1024 * 1024):
                            audio_size += len(chunk)
                            if audio_size > max_bytes or audio_size > audio_entry.file_size:
                                raise AssetError("Audio pack audio expands beyond the configured limit")
                            audio_hash.update(chunk)
                            destination.write(chunk)
                    if (audio_size != audio_entry.file_size or
                            audio_hash.hexdigest() != expected_sums[filename]):
                        raise AssetError("Audio pack audio checksum mismatch")
                    os.chmod(audio_path, 0o660)
                    actual = probe(audio_path, self.max_seconds)
                    if actual != data.get("audio") or not valid_audio_info(data.get("audio")):
                        raise AssetError("Audio pack media metadata does not match the audio")
                    data["audio"] = actual
                    data["in_use"] = False
                    data["can_flac"] = lossless_flac_source(actual)
                    if data["kind"] == "reference":
                        data["consent_declared"] = consent is True
                    manifest_bytes = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode()
                    if len(manifest_bytes) > MAX_METADATA_BYTES:
                        raise AssetError("Imported manifest exceeds its metadata cap")
                    with (stage / "manifest.json").open("xb") as stream:
                        stream.write(manifest_bytes)
                    os.chmod(stage / "manifest.json", 0o660)
                    active = self.area_directory("active") / identifier
                    trash = self.area_directory("trash") / identifier
                    if active.exists() or linked(active) or trash.exists() or linked(trash):
                        raise AssetError("An asset with this ID already exists; existing files were left untouched")
                    os.rename(stage, active)
                    return data
            except AssetError:
                raise
            except (OSError, RuntimeError, zipfile.BadZipFile, UnicodeError, ValueError, TypeError) as exc:
                raise AssetError("Audio pack is invalid or incomplete") from exc

    def pin(self, identifier, pinned):
        with self.lock:
            data = self.read(identifier)
            data["pinned"] = bool(pinned)
            self.write_metadata(self.directory(identifier), data)
            return data

    def annotate(self, identifier, annotations):
        limits = {"transcript": 8000, "delivery": 32031, "voice": 120}
        if set(annotations) - set(limits) or any(not isinstance(value, str) or len(value) > limits[key] for key, value in annotations.items()):
            raise AssetError("Invalid audio annotations")
        with self.lock:
            data = self.read(identifier)
            data["annotations"] = dict(annotations)
            self.write_metadata(self.directory(identifier), data)
            return data

    def trash(self, identifier):
        with self.lock:
            data = self.read(identifier)
            if data.get("pinned") or data.get("in_use"):
                raise AssetError("Pinned or referenced assets cannot be moved to Trash")
            destination = self.area_directory("trash") / identifier
            if destination.exists() or linked(destination):
                raise AssetError("A conflicting Trash entry exists")
            os.rename(self.directory(identifier), destination)
            return {"id": identifier, "trashed": True}

    def restore(self, identifier):
        with self.lock:
            self.read(identifier, True)
            destination = self.area_directory("active") / identifier
            if destination.exists() or linked(destination):
                raise AssetError("An active entry with this ID already exists")
            os.rename(self.directory(identifier, True), destination)
            return {"id": identifier, "restored": True}

    @property
    def permanent_removal_supported(self):
        return not WINDOWS

    def preview_purge(self, identifiers):
        if not self.permanent_removal_supported:
            raise AssetError("Permanent Trash removal is disabled on Windows; restore remains available")
        if not isinstance(identifiers, list) or not 1 <= len(identifiers) <= 100 or any(not isinstance(x, str) for x in identifiers) or len(set(identifiers)) != len(identifiers):
            raise AssetError("Select between 1 and 100 distinct Trash asset IDs")
        with self.lock:
            entries = []
            for identifier in identifiers:
                data = self.read(identifier, True)
                path = self.directory(identifier, True)
                if data.get("pinned") or data.get("in_use") or set(p.name for p in path.iterdir()) != {"manifest.json", data["file"]}:
                    raise AssetError("A pinned, referenced or unexpected entry blocks permanent removal")
                if digest(path / data["file"]) != data["sha256"]:
                    raise AssetError("An audio checksum changed; retain the asset for inspection")
                entries.append({"id": identifier, "file": data["file"], "title": data["title"],
                                "sha256": data["sha256"], "metadata_sha256": digest(path / "manifest.json"),
                                "bytes": data["size_bytes"]})
            plan = uuid.uuid4().hex
            self.plans = {k: v for k, v in self.plans.items() if v["expires"] > time.monotonic()}
            self.plans[plan] = {"entries": entries, "expires": time.monotonic() + 300}
            return {"plan_id": plan, "expires_in_seconds": 300, "entries": entries,
                    "total_bytes": sum(x["bytes"] for x in entries), "confirmation": "PURGE"}

    def purge(self, plan_id, confirmation):
        if not self.permanent_removal_supported:
            raise AssetError("Permanent Trash removal is disabled on Windows; data retained")
        with self.lock:
            plan = self.plans.get(plan_id)
            if confirmation != "PURGE" or not plan or plan["expires"] < time.monotonic():
                raise AssetError("A current preview and the exact confirmation PURGE are required")
            # Recheck every selected asset before deleting any. Unknown entries are never traversed.
            for entry in plan["entries"]:
                data = self.read(entry["id"], True)
                path = self.directory(entry["id"], True)
                if data.get("pinned") or data.get("in_use") or digest(path / "manifest.json") != entry["metadata_sha256"] or digest(path / entry["file"]) != entry["sha256"]:
                    raise AssetError("An asset changed after preview; create a new preview")
                if set(p.name for p in path.iterdir()) != {"manifest.json", entry["file"]}:
                    raise AssetError("Unexpected entries prevent permanent removal")
            removed = []
            for entry in plan["entries"]:
                path = self.directory(entry["id"], True)
                directory_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    os.unlink(entry["file"], dir_fd=directory_fd)
                    os.unlink("manifest.json", dir_fd=directory_fd)
                finally:
                    os.close(directory_fd)
                os.rmdir(path)
                removed.append(entry["id"])
            del self.plans[plan_id]
            return {"removed": removed}

    def export(self, identifier, fmt, destination):
        with self.lock:
            data = self.read(identifier)
            source = self.directory(identifier) / data["file"]
            if digest(source) != data["sha256"]:
                raise AssetError("Asset checksum mismatch; retain it for inspection")
            destination = Path(destination)
            if fmt == "pack":
                output = destination / (identifier + ".zip")
                with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_STORED) as archive:
                    archive.write(source, data["file"])
                    manifest = json.dumps(data, ensure_ascii=False, indent=2).encode()
                    archive.writestr("manifest.json", manifest)
                    archive.writestr("SHA256SUMS", f"{data['sha256']}  {data['file']}\n{hashlib.sha256(manifest).hexdigest()}  manifest.json\n")
                return output
            if fmt == "native":
                output = destination / (identifier + source.suffix)
                with open_regular(source) as src, output.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                return output
            if fmt not in {"flac", "opus", "wav"}:
                raise AssetError("Unsupported export format")
            output = destination / (identifier + "." + fmt)
            convert(source, output, fmt, data["audio"], self.max_seconds)
            return output

    def stt_wav(self, body, extension, destination):
        if extension not in CONTAINERS:
            raise AssetError("Unsupported microphone recording format")
        source = Path(destination) / ("recording" + extension)
        source.write_bytes(body)
        seconds = min(self.max_seconds, 300)
        probe(source, seconds)
        output = Path(destination) / "normalized.wav"
        run_media(["ffmpeg", "-nostdin", "-v", "error", "-n", *MEDIA_INPUT_OPTIONS, "-i", str(source),
                   "-map", "0:a:0", "-vn", "-map_metadata", "-1", "-t", str(seconds),
                   "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(output)])
        # Container duration is untrusted metadata; bound the decoded result too.
        byte_limit = int(seconds * 16000 * 2) + 4096
        with open_regular(output) as stream:
            wav = stream.read(byte_limit + 1)
        if len(wav) > byte_limit:
            raise AssetError("Normalized recording exceeds the decoded audio limit")
        return wav
