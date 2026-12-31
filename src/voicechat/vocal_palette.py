"""Private, voice-pinned associations for cached nonverbal audio assets.

The parent resolves the active saved profile through ProfileStore and combines
its immutable ID/revision with runtime/model pins from admin TTS config. HTTP
authorization and playback bytes remain parent responsibilities.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
from pathlib import Path
from .platform_storage import (private_mkdir, WINDOWS, linked, plain_path, canonical_plain_path, open_regular_fd, private_mode,
                               private_directory, replace_file, sync_directory, lock_open,
                               lock_exclusive, lock_release)
import re
import stat
import tempfile
import threading
import uuid
from .assets import digest, open_regular


SCHEMA_VERSION = 1
MAX_STORE_BYTES = 1024 * 1024
MAX_ASSOCIATIONS = 256
MAX_EVENT_SECONDS = 15
MAX_CUSTOM_LABEL = 48
MAX_LICENSE_CHARS = 240
EVENT_TYPES = frozenset({"cough", "sigh", "laughter", "sneeze", "groan", "yell"})
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_ASSET_ID = re.compile(r"^[0-9a-f]{32}$")
MAX_ASSET_MANIFEST_BYTES = 64 * 1024
MAX_PIN_CHARS = 160
_HASH = re.compile(r"^[0-9a-f]{64}$")


class VocalPaletteError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class VocalPaletteStore:
    """Store licensed generated/recording asset associations, never audio bytes."""

    def __init__(self, path, assets):
        self.path = Path(path).absolute()
        if WINDOWS:
            try:
                self.path = canonical_plain_path(self.path)
            except OSError as exc:
                raise VocalPaletteError("Vocal palette store path must not be a reparse point", 500) from exc
        self.backup = self.path.with_name(self.path.name + ".bak")
        self.assets = assets
        self.lock = threading.RLock()
        if WINDOWS:
            plain_path(self.path.parent)
        private_mkdir(self.path.parent, parents=True, exist_ok=True)
        if WINDOWS:
            private_directory(self.path.parent)
        if (not WINDOWS and self.path.parent.resolve() != self.path.parent) or linked(self.path):
            raise VocalPaletteError("Vocal palette store path must not be a symlink", 500)
        if not self.path.exists():
            self._write({"schema_version": SCHEMA_VERSION, "associations": {}})

    @staticmethod
    def _read_file(path):
        fd = open_regular_fd(path)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise VocalPaletteError("Vocal palette store is not a regular file", 500)
            raw = stream.read(MAX_STORE_BYTES + 1)
        if len(raw) > MAX_STORE_BYTES:
            raise VocalPaletteError("Vocal palette store exceeds its size limit", 500)
        return raw

    @classmethod
    def _decode(cls, raw):
        try:
            state = json.loads(raw)
        except (UnicodeError, ValueError) as exc:
            raise VocalPaletteError("Vocal palette store is corrupt; refusing to overwrite it", 500) from exc
        if (not isinstance(state, dict) or type(state.get("schema_version")) is not int or
                state.get("schema_version") != SCHEMA_VERSION or
                set(state) != {"schema_version", "associations"} or
                not isinstance(state["associations"], dict) or
                len(state["associations"]) > MAX_ASSOCIATIONS):
            raise VocalPaletteError("Vocal palette store has an unsupported or invalid shape", 500)
        for identifier, item in state["associations"].items():
            if not isinstance(identifier, str) or not _ID.fullmatch(identifier) or not cls._valid_record(identifier, item):
                raise VocalPaletteError("Vocal palette store contains an invalid association", 500)
        return state

    @staticmethod
    def _valid_record(identifier, item):
        if not isinstance(item, dict) or set(item) != {
                "association_id", "event", "asset", "voice", "grant"}:
            return False
        event, asset, voice, grant = (item.get(key) for key in ("event", "asset", "voice", "grant"))
        if (item.get("association_id") != identifier or not isinstance(event, dict) or
                set(event) != {"type", "label"} or not isinstance(asset, dict) or
                set(asset) != {"asset_id", "manifest_sha256", "media_sha256", "size_bytes",
                               "duration_seconds", "file"} or not isinstance(voice, dict) or
                set(voice) != {"item_id", "revision", "runtime_id", "model_revision"} or
                not isinstance(grant, dict) or set(grant) != {"authorized", "license"} or
                grant.get("authorized") is not True or not isinstance(grant.get("license"), str) or
                not grant["license"].strip() or len(grant["license"]) > MAX_LICENSE_CHARS or
                not grant["license"].isprintable()):
            return False
        if not isinstance(event.get("type"), str):
            return False
        if event["type"] == "custom":
            if (not isinstance(event["label"], str) or not 1 <= len(event["label"]) <= MAX_CUSTOM_LABEL or
                    event["label"] != event["label"].strip() or not event["label"].isprintable()):
                return False
        elif event["type"] not in EVENT_TYPES or event["label"] is not None:
            return False
        if (not isinstance(asset["asset_id"], str) or not _ASSET_ID.fullmatch(asset["asset_id"]) or
                not isinstance(asset["manifest_sha256"], str) or not _HASH.fullmatch(asset["manifest_sha256"]) or
                not isinstance(asset["media_sha256"], str) or not _HASH.fullmatch(asset["media_sha256"]) or
                type(asset["size_bytes"]) is not int or asset["size_bytes"] < 1 or
                not isinstance(asset["duration_seconds"], (int, float)) or
                isinstance(asset["duration_seconds"], bool) or not math.isfinite(asset["duration_seconds"]) or
                not 0 < asset["duration_seconds"] <= MAX_EVENT_SECONDS or
                not isinstance(asset["file"], str) or not re.fullmatch(r"audio\.(wav|flac|ogg|opus|mp3|m4a|aac|webm)", asset["file"])):
            return False
        return (all(isinstance(voice[key], str) and _ID.fullmatch(voice[key])
                    for key in ("item_id", "revision")) and
                all(isinstance(voice[key], str) and 1 <= len(voice[key]) <= MAX_PIN_CHARS and
                    voice[key] == voice[key].strip() and voice[key].isprintable()
                    for key in ("runtime_id", "model_revision")))

    def _load(self):
        try:
            return self._decode(self._read_file(self.path))
        except VocalPaletteError:
            raise
        except OSError as exc:
            raise VocalPaletteError("Vocal palette store is unavailable", 500) from exc

    def _atomic_replace(self, raw, *, backup_current):
        if len(raw) > MAX_STORE_BYTES:
            raise VocalPaletteError("Vocal palette store size limit reached", 413)
        fd, temporary = tempfile.mkstemp(prefix=".vocal-palette-", dir=self.path.parent)
        try:
            private_mode(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            if backup_current:
                try:
                    previous = self._read_file(self.path)
                except FileNotFoundError:
                    previous = None
                if previous is not None:
                    backup_fd, backup_temp = tempfile.mkstemp(prefix=".vocal-palette-backup-", dir=self.path.parent)
                    try:
                        private_mode(backup_fd, 0o600)
                        with os.fdopen(backup_fd, "wb") as stream:
                            stream.write(previous)
                            stream.flush()
                            os.fsync(stream.fileno())
                        replace_file(backup_temp, self.backup)
                    finally:
                        if os.path.exists(backup_temp):
                            os.unlink(backup_temp)
            replace_file(temporary, self.path)
            sync_directory(self.path.parent)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _write(self, state):
        raw = json.dumps(state, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        self._atomic_replace(raw, backup_current=True)

    @staticmethod
    def _event(value):
        if not isinstance(value, dict) or set(value) != {"type", "label"}:
            raise VocalPaletteError("Event must be a typed nonverbal event")
        kind, label = value["type"], value["label"]
        if not isinstance(kind, str):
            raise VocalPaletteError("Unsupported nonverbal event type")
        if kind == "custom":
            if (not isinstance(label, str) or not 1 <= len(label) <= MAX_CUSTOM_LABEL or
                    label != label.strip() or not label.isprintable()):
                raise VocalPaletteError(f"Custom event label must be printable and at most {MAX_CUSTOM_LABEL} characters")
        elif kind not in EVENT_TYPES or label is not None:
            raise VocalPaletteError("Unsupported nonverbal event type")
        return {"type": kind, "label": label}

    @staticmethod
    def _voice(resolved_voice):
        if not isinstance(resolved_voice, dict) or set(resolved_voice) != {
                "item_id", "revision", "runtime_id", "model_revision"}:
            raise VocalPaletteError("A server-resolved voice and current runtime/model pin tuple is required", 503)
        voice = dict(resolved_voice)
        if (not isinstance(voice["item_id"], str) or not _ID.fullmatch(voice["item_id"]) or
                not isinstance(voice["revision"], str) or not _ID.fullmatch(voice["revision"]) or
                any(not isinstance(voice[key], str) or not 1 <= len(voice[key]) <= MAX_PIN_CHARS or
                    voice[key] != voice[key].strip() or not voice[key].isprintable()
                    for key in ("runtime_id", "model_revision"))):
            raise VocalPaletteError("Resolved voice profile pins are invalid", 503)
        return voice

    def _asset_snapshot(self, asset_id):
        if not isinstance(asset_id, str) or not _ASSET_ID.fullmatch(asset_id):
            raise VocalPaletteError("Invalid library asset ID")
        try:
            metadata = self.assets.read(asset_id)
            if metadata.get("kind") not in {"generated", "recording"}:
                raise VocalPaletteError("Only explicitly licensed generated or recording assets can be associated")
            duration = metadata["audio"]["duration_seconds"]
            if (not isinstance(duration, (int, float)) or isinstance(duration, bool) or
                    not math.isfinite(duration) or not 0 < duration <= MAX_EVENT_SECONDS):
                raise VocalPaletteError(f"Nonverbal assets must be at most {MAX_EVENT_SECONDS} seconds")
            directory = self.assets.directory(asset_id)
            with open_regular(directory / "manifest.json") as stream:
                manifest = stream.read(MAX_ASSET_MANIFEST_BYTES + 1)
            if len(manifest) > MAX_ASSET_MANIFEST_BYTES:
                raise VocalPaletteError("Library asset metadata exceeds its size limit", 409)
            media_path = directory / metadata["file"]
            media_hash = digest(media_path)
            if media_path.stat().st_size != metadata["size_bytes"]:
                raise VocalPaletteError("Library asset media changed size; remove and re-add it after review", 409)
            if media_hash != metadata["sha256"]:
                raise VocalPaletteError("Library asset media changed; remove and re-add it after review", 409)
            return {"asset_id": asset_id,
                    "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
                    "media_sha256": media_hash, "size_bytes": metadata["size_bytes"],
                    "duration_seconds": duration, "file": metadata["file"]}
        except VocalPaletteError:
            raise
        except Exception as exc:
            raise VocalPaletteError("Library asset is missing, trashed, changed, or unreadable", 404) from exc

    @staticmethod
    def _grant(value):
        if (not isinstance(value, dict) or set(value) != {"authorized", "license"} or
                value.get("authorized") is not True or not isinstance(value.get("license"), str) or
                not 1 <= len(value["license"].strip()) <= MAX_LICENSE_CHARS or
                not value["license"].isprintable()):
            raise VocalPaletteError("An explicit user license and playback-rights grant is required")
        return {"authorized": True, "license": value["license"].strip()}

    def list(self):
        with self.lock:
            state = self._load()
            return {"items": [copy.deepcopy(item) for item in sorted(
                state["associations"].values(), key=lambda row: row["association_id"])]}

    def add(self, event, asset_id, resolved_voice, grant):
        event, voice, grant = self._event(event), self._voice(resolved_voice), self._grant(grant)
        asset = self._asset_snapshot(asset_id)
        with self.lock:
            state = self._load()
            for item in state["associations"].values():
                if item["event"] == event and item["voice"] == voice:
                    raise VocalPaletteError("This event is already associated with the selected voice revision", 409)
            if len(state["associations"]) >= MAX_ASSOCIATIONS:
                raise VocalPaletteError("Vocal palette association limit reached", 413)
            identifier = uuid.uuid4().hex
            item = {"association_id": identifier, "event": event, "asset": asset,
                    "voice": voice, "grant": grant}
            state["associations"][identifier] = item
            self._write(state)
            return copy.deepcopy(item)

    def remove(self, association_id):
        if not isinstance(association_id, str) or not _ID.fullmatch(association_id):
            raise VocalPaletteError("Invalid vocal palette association ID")
        with self.lock:
            state = self._load()
            if state["associations"].pop(association_id, None) is None:
                raise VocalPaletteError("Vocal palette association not found", 404)
            self._write(state)

    def resolve(self, association_id, resolved_voice):
        if not isinstance(association_id, str) or not _ID.fullmatch(association_id):
            raise VocalPaletteError("Invalid vocal palette association ID")
        voice = self._voice(resolved_voice)
        with self.lock:
            state = self._load()
            item = state["associations"].get(association_id)
            if item is None:
                raise VocalPaletteError("Vocal palette association not found", 404)
            if item["voice"] != voice:
                raise VocalPaletteError("Vocal palette association does not match the exact active voice and runtime/model pins", 409)
            asset = self._asset_snapshot(item["asset"]["asset_id"])
            if asset != item["asset"]:
                raise VocalPaletteError("Associated media or metadata changed; re-authorize the library asset", 409)
            event = copy.deepcopy(item["event"])
            return {"record_type": "nonverbal_event_receipt", "schema_version": 1,
                    "event": event, "duration_seconds": asset["duration_seconds"],
                    "voice_identity": copy.deepcopy(voice), "asset_id": asset["asset_id"],
                    "provenance": {"kind": "user_granted_licensed_library_asset",
                                   "license": item["grant"]["license"],
                                   "asset_sha256": asset["media_sha256"],
                                   "asset_manifest_sha256": asset["manifest_sha256"],
                                   "cache_status": "verified"}}

    def restore_backup(self):
        """Explicitly restore the last atomic pre-write snapshot; never auto-recover."""
        with self.lock:
            try:
                raw = self._read_file(self.backup)
            except (OSError, VocalPaletteError) as exc:
                raise VocalPaletteError("No readable vocal palette backup is available", 409) from exc
            self._decode(raw)
            self._atomic_replace(raw, backup_current=False)
            return self.list()
