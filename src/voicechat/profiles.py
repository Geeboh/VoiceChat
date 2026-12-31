"""Private durable metadata for user-named runtime voice presets."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
from .platform_storage import (private_mkdir, WINDOWS, linked, plain_path, open_regular_fd, private_mode, UnsafeFileError,
                               private_directory, replace_file, sync_directory, lock_open,
                               lock_exclusive, lock_release)
import stat
import re
import tempfile
import threading
import uuid
from datetime import datetime, timezone


SCHEMA_VERSION = 1
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_PROFILES = 256
MAX_REVISIONS = 64
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_ENTRY_FIELDS = {
    "schema_version", "item_id", "kind", "name", "revision", "created_at", "updated_at",
    "description", "tags", "owner_scope", "origin", "lineage", "label_provenance",
    "compatible_runtime_ids", "allowed_uses", "selection_policy", "retention", "unknown_fields",
}
_ENTRY_REQUIRED = {"schema_version", "item_id", "kind", "name", "revision", "created_at",
                   "updated_at", "owner_scope", "origin", "retention", "unknown_fields"}


class ProfileError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class ProfileStore:
    """Store immutable profile snapshots; caller supplies server-observed voices."""

    def __init__(self, path, *, runtime_id, model_revision):
        self.path = Path(path)
        self.backup = self.path.with_name(self.path.name + ".bak")
        self.runtime_id = self._provenance(runtime_id, "runtime_id")
        self.model_revision = self._provenance(model_revision, "model_revision")
        self.lock = threading.RLock()
        if WINDOWS:
            plain_path(self.path.parent)
        private_mkdir(self.path.parent, parents=True, exist_ok=True)
        if WINDOWS:
            private_directory(self.path.parent)
        if not self.path.exists():
            self._write({"schema_version": SCHEMA_VERSION, "profiles": {}})
        self._read()

    @staticmethod
    def _provenance(value, field):
        limit = 128 if field == "runtime_id" else 160
        valid_id = field != "runtime_id" or _ID.fullmatch(value) if isinstance(value, str) else False
        if (not isinstance(value, str) or not value or len(value) > limit or
                not value.isprintable() or value.strip() != value or not valid_id):
            raise ProfileError(f"A known {field} is required", 503)
        return value

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    @staticmethod
    def _voice(value, voices):
        if not isinstance(value, str) or not 1 <= len(value) <= 120 or not value.isprintable() or value.strip() != value:
            raise ProfileError("voice must be a runtime-listed preset name")
        if not isinstance(voices, (list, tuple)) or value not in voices:
            raise ProfileError("Voice preset is missing from the current runtime catalog", 404)
        return value

    @staticmethod
    def _read_file(path):
        try:
            fd = open_regular_fd(path)
        except UnsafeFileError as exc:
            raise ProfileError("Private voice profile path is not a regular file", 500) from exc
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ProfileError("Private voice profile path is not a regular file", 500)
            data = stream.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise ProfileError("Private voice profile store exceeds its size limit", 500)
        return data

    def _read(self):
        try:
            data = self._read_file(self.path)
        except ProfileError:
            raise
        except OSError as exc:
            raise ProfileError("Private voice profile store is unavailable", 500) from exc
        try:
            state = json.loads(data)
        except (UnicodeError, ValueError) as exc:
            raise ProfileError("Private voice profile store is corrupt; refusing to overwrite it", 500) from exc
        if (not isinstance(state, dict) or type(state.get("schema_version")) is not int or
                state.get("schema_version") != SCHEMA_VERSION):
            version = state.get("schema_version") if isinstance(state, dict) else None
            raise ProfileError(f"Unsupported voice profile store version {version!r}; refusing to overwrite it", 500)
        if set(state) != {"schema_version", "profiles"} or not isinstance(state["profiles"], dict):
            raise ProfileError("Private voice profile store has an invalid shape", 500)
        if len(state["profiles"]) > MAX_PROFILES:
            raise ProfileError("Private voice profile store exceeds its profile limit", 500)
        for item_id, record in state["profiles"].items():
            revisions = record.get("revisions") if isinstance(record, dict) else None
            if (not _ID.fullmatch(item_id) or not isinstance(record, dict) or
                    set(record) != {"revisions"} or not isinstance(revisions, list) or
                    not 1 <= len(revisions) <= MAX_REVISIONS):
                raise ProfileError("Private voice profile store has an invalid profile record", 500)
            for index, entry in enumerate(revisions, 1):
                lineage = entry.get("lineage") if isinstance(entry, dict) else None
                if (not isinstance(entry, dict) or _ENTRY_REQUIRED - set(entry) or
                        set(entry) - _ENTRY_FIELDS or type(entry["schema_version"]) is not int or
                        entry["schema_version"] != 1 or entry["item_id"] != item_id or
                        entry["kind"] != "voice_profile" or entry["revision"] != f"r{index}" or
                        not isinstance(lineage, dict) or
                        set(lineage) - {"source_ids", "method", "runtime_id", "model_revision", "human_selected"} or
                        {"source_ids", "method", "runtime_id", "model_revision"} - set(lineage) or
                        not isinstance(lineage.get("source_ids"), list) or len(lineage["source_ids"]) != 1 or
                        not isinstance(lineage["source_ids"][0], str) or
                        not _ID.fullmatch(lineage["source_ids"][0]) or
                        not isinstance(lineage.get("method"), str) or
                        not isinstance(lineage.get("runtime_id"), str) or
                        not isinstance(lineage.get("model_revision"), str)):
                    raise ProfileError("Private voice profile store has an invalid revision", 500)
        return state

    def _write(self, state):
        raw = json.dumps(state, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(raw) > MAX_FILE_BYTES:
            raise ProfileError("Voice profile store size limit reached", 413)
        if WINDOWS:
            plain_path(self.path.parent)
        private_mkdir(self.path.parent, parents=True, exist_ok=True)
        if WINDOWS:
            private_directory(self.path.parent)
        fd, temporary = tempfile.mkstemp(prefix=".voice-profiles-", dir=self.path.parent)
        try:
            private_mode(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                previous = self._read_file(self.path)
            except FileNotFoundError:
                previous = None
            if previous is not None:
                backup_fd, backup_temp = tempfile.mkstemp(prefix=".voice-profiles-backup-", dir=self.path.parent)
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

    @staticmethod
    def _validate_voice_list(voices):
        if not isinstance(voices, (list, tuple)) or len(voices) > 256 or any(
                not isinstance(v, str) or not v or len(v) > 120 or
                not v.isprintable() or v.strip() != v for v in voices):
            raise ProfileError("Current runtime voice catalog is invalid", 503)
        if len({v.casefold() for v in voices}) != len(voices):
            raise ProfileError("Current runtime voice catalog has ambiguous names", 503)
        return voices

    @staticmethod
    def _preset_id(name):
        return "runtime:" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:32]

    def _runtime_entry(self, entry, voices):
        self._validate_voice_list(voices)
        source_id = entry["lineage"]["source_ids"][0]
        voice = next((name for name in voices if self._preset_id(name) == source_id), None)
        entry["voice"] = voice
        entry["runtime_status"] = "listed" if voice is not None else "missing"
        entry["provenance_status"] = ("current" if entry["lineage"]["runtime_id"] == self.runtime_id and
                                      entry["lineage"]["model_revision"] == self.model_revision else "different")
        entry["qualification_status"] = "unqualified"
        return entry

    def list(self, voices):
        self._validate_voice_list(voices)
        with self.lock:
            state = self._read()
            rows = [self._runtime_entry(copy.deepcopy(record["revisions"][-1]), voices)
                    for record in state["profiles"].values()]
            return sorted(rows, key=lambda item: (item["name"].casefold(), item["item_id"]))

    def get(self, item_id, voices):
        if not isinstance(item_id, str) or not _ID.fullmatch(item_id):
            raise ProfileError("Invalid profile ID")
        self._validate_voice_list(voices)
        with self.lock:
            record = self._read()["profiles"].get(item_id)
            if record is None:
                raise ProfileError("Voice profile not found", 404)
            return self._runtime_entry(copy.deepcopy(record["revisions"][-1]), voices)

    def history(self, item_id):
        if not isinstance(item_id, str) or not _ID.fullmatch(item_id):
            raise ProfileError("Invalid profile ID")
        with self.lock:
            record = self._read()["profiles"].get(item_id)
            if record is None:
                raise ProfileError("Voice profile not found", 404)
            return copy.deepcopy(record["revisions"])

    def create(self, voice, name, voices, *, description=None, tags=None):
        voice = self._voice(voice, self._validate_voice_list(voices))
        name = self._text(name, "name", 120)
        description = self._text(description, "description", 4096, optional=True)
        tags = self._tags(tags)
        now = self._now()
        item_id = "profile:" + uuid.uuid4().hex
        entry = {"schema_version": 1, "item_id": item_id, "kind": "voice_profile",
                 "name": name, "revision": "r1", "created_at": now, "updated_at": now,
                 "tags": tags, "owner_scope": "user", "origin": "preset",
                 "lineage": {"source_ids": [self._preset_id(voice)], "method": "user_saved_runtime_preset",
                             "runtime_id": self.runtime_id, "model_revision": self.model_revision,
                             "human_selected": True},
                 "label_provenance": "user_supplied", "compatible_runtime_ids": [self.runtime_id],
                 "allowed_uses": ["assistant_voice", "persona_voice", "scene_actor", "audition"],
                 "selection_policy": "explicit_only",
                 "retention": {"scope": "saved", "pinned": False, "trashed": False},
                 "unknown_fields": []}
        if description is not None:
            entry["description"] = description
        with self.lock:
            state = self._read()
            if len(state["profiles"]) >= MAX_PROFILES:
                raise ProfileError("Voice profile limit reached", 413)
            state["profiles"][item_id] = {"revisions": [entry]}
            self._write(state)
        return self._runtime_entry(copy.deepcopy(entry), voices)

    def update(self, item_id, expected_revision, voices, **changes):
        return self._mutate(item_id, expected_revision, voices, changes, None)

    def restore(self, item_id, expected_revision, revision, voices):
        if not isinstance(revision, str) or not _ID.fullmatch(revision):
            raise ProfileError("Invalid target revision")
        return self._mutate(item_id, expected_revision, voices, {}, revision)

    def _mutate(self, item_id, expected_revision, voices, changes, restore_revision):
        if not isinstance(item_id, str) or not _ID.fullmatch(item_id):
            raise ProfileError("Invalid profile ID")
        if not isinstance(expected_revision, str) or not _ID.fullmatch(expected_revision):
            raise ProfileError("expected_revision is invalid")
        self._validate_voice_list(voices)
        allowed = {"name", "description", "tags"}
        if set(changes) - allowed:
            raise ProfileError("Only name, description and tags can be edited")
        with self.lock:
            state = self._read()
            record = state["profiles"].get(item_id)
            if record is None:
                raise ProfileError("Voice profile not found", 404)
            revisions = record["revisions"]
            current = revisions[-1]
            if current["revision"] != expected_revision:
                raise ProfileError("Voice profile revision conflict", 409)
            if len(revisions) >= MAX_REVISIONS:
                raise ProfileError("Voice profile revision limit reached", 413)
            if restore_revision is not None:
                source = next((item for item in revisions if item["revision"] == restore_revision), None)
                if source is None:
                    raise ProfileError("Target profile revision not found", 404)
                updated = copy.deepcopy(source)
            else:
                updated = copy.deepcopy(current)
            if not changes and restore_revision is None:
                raise ProfileError("Profile update has no changes")
            for key, value in changes.items():
                if key == "tags":
                    updated[key] = self._tags(value)
                elif key == "description" and value is None:
                    updated.pop(key, None)
                else:
                    updated[key] = self._text(value, key, 4096 if key == "description" else 120)
            updated["revision"] = "r" + str(len(revisions) + 1)
            updated["updated_at"] = self._now()
            updated["created_at"] = current["created_at"]
            updated["item_id"] = item_id
            revisions.append(updated)
            self._write(state)
            return self._runtime_entry(copy.deepcopy(updated), voices)

    @staticmethod
    def _text(value, field, maximum, *, optional=False):
        if optional and value is None:
            return None
        if not isinstance(value, str) or not value.strip() or len(value) > maximum:
            raise ProfileError(f"{field} must be a nonempty string of at most {maximum} characters")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ProfileError(f"{field} must be valid UTF-8") from exc
        return value.strip()

    @staticmethod
    def _tags(tags):
        if tags is None:
            return []
        if (not isinstance(tags, list) or len(tags) > 20 or
                any(not isinstance(tag, str) or not tag.strip() or len(tag) > 80 for tag in tags)):
            raise ProfileError("tags must contain at most 20 unique nonempty labels")
        normalized = [tag.strip() for tag in tags]
        if len({tag.casefold() for tag in normalized}) != len(normalized):
            raise ProfileError("tags must contain at most 20 unique nonempty labels")
        return normalized
