"""Private, user-owned persona metadata bound to immutable saved profile revisions."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from .platform_storage import (private_mkdir, WINDOWS, linked, plain_path, open_regular_fd, private_mode,
                               private_directory, replace_file, sync_directory, lock_open,
                               lock_exclusive, lock_release)
import re
import stat
import tempfile
import threading
import uuid
from datetime import datetime, timezone


SCHEMA_VERSION = 1
MAX_STORE_BYTES = 4 * 1024 * 1024
MAX_PERSONAS = 256
MAX_REVISIONS = 64
MAX_TEXT = 4096
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_REVISION = re.compile(r"^r[1-9][0-9]*$")


class PersonaError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class PersonaStore:
    """Store revisioned character preferences; profile data stays in ProfileStore."""

    def __init__(self, path, profile_store):
        self.path = Path(path)
        self.backup = self.path.with_name(self.path.name + ".bak")
        self.profile_store = profile_store
        self.lock = threading.RLock()
        if WINDOWS:
            plain_path(self.path.parent)
        private_mkdir(self.path.parent, parents=True, exist_ok=True)
        if WINDOWS:
            private_directory(self.path.parent)
        if not self.path.exists():
            self._write({"schema_version": SCHEMA_VERSION, "personas": {}})
        self._read()

    @staticmethod
    def _read_file(path):
        fd = open_regular_fd(path)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise PersonaError("Private persona store is not a regular file", 500)
            raw = stream.read(MAX_STORE_BYTES + 1)
        if len(raw) > MAX_STORE_BYTES:
            raise PersonaError("Private persona store exceeds its size limit", 500)
        return raw

    @classmethod
    def _decode(cls, raw):
        try:
            state = json.loads(raw)
        except (UnicodeError, ValueError) as exc:
            raise PersonaError("Private persona store is corrupt; refusing to overwrite it", 500) from exc
        if (not isinstance(state, dict) or type(state.get("schema_version")) is not int or
                state["schema_version"] != SCHEMA_VERSION or set(state) != {"schema_version", "personas"} or
                not isinstance(state["personas"], dict) or len(state["personas"]) > MAX_PERSONAS):
            raise PersonaError("Private persona store has an unsupported or invalid shape", 500)
        for persona_id, record in state["personas"].items():
            revisions = record.get("revisions") if isinstance(record, dict) else None
            if (not isinstance(persona_id, str) or not _ID.fullmatch(persona_id) or
                    not isinstance(record, dict) or set(record) != {"revisions"} or
                    not isinstance(revisions, list) or not 1 <= len(revisions) <= MAX_REVISIONS):
                raise PersonaError("Private persona store has an invalid record", 500)
            binding = None
            for index, entry in enumerate(revisions, 1):
                if (not isinstance(entry, dict) or set(entry) != {
                        "schema_version", "persona_id", "revision", "created_at", "updated_at", "name",
                        "description", "personality", "profile_id", "profile_revision"} or
                        type(entry["schema_version"]) is not int or entry["schema_version"] != SCHEMA_VERSION or
                        entry["persona_id"] != persona_id or entry["revision"] != f"r{index}" or
                        any(not isinstance(entry[key], str) or not entry[key] or len(entry[key]) > 40
                            for key in ("created_at", "updated_at")) or
                        not isinstance(entry["profile_id"], str) or not _ID.fullmatch(entry["profile_id"]) or
                        not isinstance(entry["profile_revision"], str) or not _REVISION.fullmatch(entry["profile_revision"]) or
                        not isinstance(entry["name"], str) or not entry["name"].strip() or
                        entry["name"] != entry["name"].strip() or len(entry["name"]) > 120 or
                        any(not char.isprintable() for char in entry["name"]) or
                        any(not isinstance(entry[key], str) or len(entry[key]) > MAX_TEXT or
                            any(not char.isprintable() and char not in "\n\t" for char in entry[key])
                            for key in ("description", "personality"))):
                    raise PersonaError("Private persona store has an invalid revision", 500)
                if binding is None:
                    binding = (entry["profile_id"], entry["profile_revision"])
                elif binding != (entry["profile_id"], entry["profile_revision"]):
                    raise PersonaError("Persona profile binding changed between revisions", 500)
        return state

    def _read(self):
        try:
            return self._decode(self._read_file(self.path))
        except PersonaError:
            raise
        except OSError as exc:
            raise PersonaError("Private persona store is unavailable", 500) from exc

    def _write(self, state):
        raw = json.dumps(state, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(raw) > MAX_STORE_BYTES:
            raise PersonaError("Persona store size limit reached", 413)
        if WINDOWS:
            plain_path(self.path.parent)
        private_mkdir(self.path.parent, parents=True, exist_ok=True)
        if WINDOWS:
            private_directory(self.path.parent)
        fd, temporary = tempfile.mkstemp(prefix=".personas-", dir=self.path.parent)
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
                backup_fd, backup_temp = tempfile.mkstemp(prefix=".personas-backup-", dir=self.path.parent)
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
    def _text(value, field, *, optional=False, maximum=MAX_TEXT):
        if optional and value is None:
            return ""
        if (not isinstance(value, str) or len(value) > maximum or
                any(not char.isprintable() and char not in "\n\t" for char in value)):
            raise PersonaError(f"{field} must be printable text of at most {maximum} characters")
        value = value.strip()
        if not optional and not value:
            raise PersonaError(f"{field} must be nonempty")
        return value

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    @staticmethod
    def _persona_id(value):
        if not isinstance(value, str) or not _ID.fullmatch(value):
            raise PersonaError("Invalid persona ID")
        return value

    def _profile_revision(self, profile_id, revision):
        if not isinstance(profile_id, str) or not _ID.fullmatch(profile_id):
            raise PersonaError("Invalid saved profile ID")
        if not isinstance(revision, str) or not _REVISION.fullmatch(revision):
            raise PersonaError("Invalid saved profile revision")
        try:
            history = self.profile_store.history(profile_id)
        except (KeyError, ValueError) as exc:
            raise PersonaError("Saved voice profile is unavailable", 404) from exc
        selected = next((item for item in history if item.get("revision") == revision), None)
        if selected is None:
            raise PersonaError("Saved voice profile revision is unavailable", 404)
        return selected

    @staticmethod
    def _public(entry, *, include_text):
        result = copy.deepcopy(entry)
        if not include_text:
            result.pop("description")
            result.pop("personality")
        return result

    def create(self, profile_id, profile_revision, name, *, description=None, personality=None):
        self._profile_revision(profile_id, profile_revision)
        name = self._text(name, "name", maximum=120)
        description = self._text(description, "description", optional=True)
        personality = self._text(personality, "personality", optional=True)
        now = self._now()
        persona_id = "persona:" + uuid.uuid4().hex
        entry = {"schema_version": SCHEMA_VERSION, "persona_id": persona_id, "revision": "r1",
                 "created_at": now, "updated_at": now, "name": name, "description": description,
                 "personality": personality, "profile_id": profile_id, "profile_revision": profile_revision}
        with self.lock:
            state = self._read()
            if len(state["personas"]) >= MAX_PERSONAS:
                raise PersonaError("Persona limit reached", 413)
            state["personas"][persona_id] = {"revisions": [entry]}
            self._write(state)
        return self._public(entry, include_text=True)

    def list(self):
        with self.lock:
            state = self._read()
            return {"personas": [self._public(record["revisions"][-1], include_text=False)
                                 for record in sorted(state["personas"].values(),
                                                      key=lambda item: (item["revisions"][-1]["name"].casefold(),
                                                                        item["revisions"][-1]["persona_id"]))]}

    def get(self, persona_id):
        persona_id = self._persona_id(persona_id)
        with self.lock:
            entry = self._current(self._read(), persona_id)
            return self._public(entry, include_text=True)

    def history(self, persona_id):
        persona_id = self._persona_id(persona_id)
        with self.lock:
            record = self._read()["personas"].get(persona_id)
            if record is None:
                raise PersonaError("Persona not found", 404)
            return {"revisions": [self._public(entry, include_text=False) for entry in record["revisions"]]}

    @staticmethod
    def _current(state, persona_id):
        record = state["personas"].get(persona_id)
        if record is None:
            raise PersonaError("Persona not found", 404)
        return record["revisions"][-1]

    def update(self, persona_id, expected_revision, **changes):
        persona_id = self._persona_id(persona_id)
        if not isinstance(expected_revision, str) or not _REVISION.fullmatch(expected_revision):
            raise PersonaError("expected_revision is invalid")
        if set(changes) - {"name", "description", "personality"}:
            raise PersonaError("Only name, description and personality can be revised")
        normalized = {key: self._text(value, key, optional=key != "name",
                                      maximum=120 if key == "name" else MAX_TEXT)
                      for key, value in changes.items()}
        if not normalized:
            raise PersonaError("Persona update has no changes")
        with self.lock:
            state = self._read()
            current = self._current(state, persona_id)
            revisions = state["personas"][persona_id]["revisions"]
            if current["revision"] != expected_revision:
                raise PersonaError("Persona revision conflict", 409)
            if len(revisions) >= MAX_REVISIONS:
                raise PersonaError("Persona revision limit reached", 413)
            updated = copy.deepcopy(current)
            updated.update(normalized)
            updated["revision"] = f"r{len(revisions) + 1}"
            updated["updated_at"] = self._now()
            revisions.append(updated)
            self._write(state)
            return self._public(updated, include_text=True)

    def restore(self, persona_id, expected_revision, revision):
        persona_id = self._persona_id(persona_id)
        if not isinstance(expected_revision, str) or not _REVISION.fullmatch(expected_revision):
            raise PersonaError("expected_revision is invalid")
        if not isinstance(revision, str) or not _REVISION.fullmatch(revision):
            raise PersonaError("Invalid target revision")
        with self.lock:
            state = self._read()
            current = self._current(state, persona_id)
            revisions = state["personas"][persona_id]["revisions"]
            if current["revision"] != expected_revision:
                raise PersonaError("Persona revision conflict", 409)
            if len(revisions) >= MAX_REVISIONS:
                raise PersonaError("Persona revision limit reached", 413)
            source = next((item for item in revisions if item["revision"] == revision), None)
            if source is None:
                raise PersonaError("Target persona revision not found", 404)
            restored = copy.deepcopy(source)
            restored["revision"] = f"r{len(revisions) + 1}"
            restored["updated_at"] = self._now()
            revisions.append(restored)
            self._write(state)
            return self._public(restored, include_text=True)

    def resolve_for_activation(self, persona_id, voices):
        """Resolve a fresh, nonpersisted snapshot; callers must honor user-first instruction priority."""
        persona = self.get(persona_id)
        saved = self._profile_revision(persona["profile_id"], persona["profile_revision"])
        try:
            current = self.profile_store.get(persona["profile_id"], voices)
        except (KeyError, ValueError) as exc:
            raise PersonaError("Bound voice profile is unavailable", 409) from exc
        lineage = saved.get("lineage")
        if (not isinstance(lineage, dict) or lineage != current.get("lineage") or
                current.get("runtime_status") != "listed" or current.get("provenance_status") != "current"):
            raise PersonaError("Bound voice profile provenance is unavailable for this runtime", 409)
        return {"persona_id": persona["persona_id"], "revision": persona["revision"],
                "name": persona["name"], "description": persona["description"],
                "personality": persona["personality"],
                "profile": {"item_id": persona["profile_id"], "revision": persona["profile_revision"],
                            "voice": current["voice"], "runtime_id": lineage["runtime_id"],
                            "model_revision": lineage["model_revision"]}}
