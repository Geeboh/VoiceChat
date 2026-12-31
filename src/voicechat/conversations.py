"""Private, bounded conversation snapshots with revision-checked updates.

Schema v1 records load unchanged and migrate atomically on their next write.
Older binaries reject v2 without replacing either file; upgrade again to read it.
"""
from __future__ import annotations

import copy
import hashlib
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


SCHEMA_VERSION = 2
LEGACY_SCHEMA_VERSION = 1
MAX_STORE_BYTES = 4 * 1024 * 1024
MAX_CONVERSATIONS = 50
MAX_TURNS = 40
MAX_TEXT = 4000
MAX_DELIVERY = 1000
MAX_TITLE = 120
MAX_SEARCH_QUERY = 200
_ID = re.compile(r"^[0-9a-f]{32}$")


class ConversationError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class _UnsupportedConversationVersion(ConversationError):
    pass


class ConversationStore:
    """Store user-owned text-only conversation snapshots beneath state_dir."""

    def __init__(self, state_dir):
        root = Path(state_dir)
        if ".." in root.parts:
            raise ConversationError("Conversation store path cannot contain parent traversal")
        if not root.is_absolute():
            root = Path.cwd() / root
        self.root = self._private_directory(root / "conversations")
        self.lock = threading.RLock()

    @staticmethod
    def _private_directory(path):
        if WINDOWS:
            try:
                private_mkdir(path, parents=True, exist_ok=True)
            except OSError as exc:
                raise ConversationError("Conversation directory is not private or safe", 500) from exc
            return path
        current = Path(path.anchor)
        for component in path.parts[1:]:
            current = current / component
            try:
                mode = os.lstat(current).st_mode
            except FileNotFoundError:
                try:
                    os.mkdir(current, 0o700)
                except FileExistsError:
                    pass
                mode = os.lstat(current).st_mode
            if linked(current) or not stat.S_ISDIR(mode):
                raise ConversationError("Conversation store path contains a symlink or non-directory", 500)
        if WINDOWS:
            private_directory(path)
        else:
            os.chmod(path, 0o700, follow_symlinks=False)
        return path

    @staticmethod
    def _check_directory_chain(path):
        current = Path(path.anchor)
        for component in path.parts[1:]:
            current = current / component
            mode = os.lstat(current).st_mode
            if linked(current) or not stat.S_ISDIR(mode):
                raise ConversationError("Conversation store path contains a symlink or non-directory", 500)

    def _paths(self, user_id):
        if not isinstance(user_id, str) or not user_id or len(user_id) > 256:
            raise ConversationError("Invalid conversation owner")
        self._check_directory_chain(self.root)
        filename = hashlib.sha256(user_id.encode("utf-8")).hexdigest() + ".json"
        path = self.root / filename
        return path, path.with_name(path.name + ".bak")

    @staticmethod
    def _read_file(path):
        fd = open_regular_fd(path)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ConversationError("Private conversation store is not a regular file", 500)
            raw = stream.read(MAX_STORE_BYTES + 1)
        if len(raw) > MAX_STORE_BYTES:
            raise ConversationError("Private conversation store exceeds its size limit", 500)
        return raw

    @classmethod
    def _decode(cls, raw):
        try:
            state = json.loads(raw)
        except (UnicodeError, ValueError) as exc:
            raise ConversationError("Private conversation store is corrupt", 500) from exc
        version = state.get("schema_version") if isinstance(state, dict) else None
        if type(version) is int and version > SCHEMA_VERSION:
            raise _UnsupportedConversationVersion("Private conversation store uses a newer schema version", 500)
        if (not isinstance(state, dict) or set(state) != {"schema_version", "conversations"} or
                type(version) is not int or version not in (LEGACY_SCHEMA_VERSION, SCHEMA_VERSION) or
                not isinstance(state["conversations"], dict) or len(state["conversations"]) > MAX_CONVERSATIONS):
            raise ConversationError("Private conversation store has an unsupported or invalid shape", 500)
        for identifier, item in state["conversations"].items():
            if (not isinstance(identifier, str) or not _ID.fullmatch(identifier) or
                    not isinstance(item, dict) or set(item) not in (
                        {"conversation_id", "revision", "created_at", "updated_at", "turns"},
                        {"conversation_id", "revision", "created_at", "updated_at", "turns", "title"}) or
                    item["conversation_id"] != identifier or type(item["revision"]) is not int or
                    item["revision"] < 1 or
                    any(not isinstance(item[key], str) or not item[key] or len(item[key]) > 40
                        for key in ("created_at", "updated_at")) or
                    not isinstance(item["turns"], list) or not 1 <= len(item["turns"]) <= MAX_TURNS):
                raise ConversationError("Private conversation store has an invalid record", 500)
            if "title" in item and (not isinstance(item["title"], str) or not item["title"] or
                                    len(item["title"]) > MAX_TITLE or
                                    any(not char.isprintable() for char in item["title"])):
                raise ConversationError("Private conversation store has an invalid title", 500)
            cls._validate_turns(item["turns"], store_error=True)
        return state

    @staticmethod
    def _validate_turns(turns, *, store_error=False):
        error = lambda message: ConversationError(
            "Private conversation store has an invalid turn" if store_error else message,
            500 if store_error else 400)
        if not isinstance(turns, list) or not 1 <= len(turns) <= MAX_TURNS:
            raise error(f"turns must contain 1 to {MAX_TURNS} turns")
        normalized = []
        for turn in turns:
            if not isinstance(turn, dict) or set(turn) - {"role", "text", "interrupted", "delivery"}:
                raise error("Each turn must contain only role, text, interrupted, and delivery")
            role, text = turn.get("role"), turn.get("text")
            if (role not in ("user", "assistant") or not isinstance(text, str) or len(text) > MAX_TEXT or
                    any(not char.isprintable() and char not in "\n\t\r" for char in text)):
                raise error(f"Turn role must be user or assistant and text must be printable, at most {MAX_TEXT} characters")
            item = {"role": role, "text": text}
            if "interrupted" in turn:
                if role != "assistant" or type(turn["interrupted"]) is not bool:
                    raise error("interrupted is allowed only as a boolean on assistant turns")
                item["interrupted"] = turn["interrupted"]
            if "delivery" in turn:
                delivery = turn["delivery"]
                if (role != "assistant" or not isinstance(delivery, dict) or set(delivery) != {"instruction"} or
                        not isinstance(delivery["instruction"], str) or len(delivery["instruction"]) > MAX_DELIVERY or
                        any(not char.isprintable() and char not in "\n\t\r" for char in delivery["instruction"])):
                    raise error("delivery must be separate assistant instruction metadata of at most 1000 characters")
                item["delivery"] = {"instruction": delivery["instruction"]}
            normalized.append(item)
        return normalized

    def _read(self, path, backup):
        self._check_directory_chain(self.root)
        try:
            return self._decode(self._read_file(path))
        except _UnsupportedConversationVersion:
            raise
        except FileNotFoundError:
            try:
                recovered = self._decode(self._read_file(backup))
            except FileNotFoundError:
                return {"schema_version": SCHEMA_VERSION, "conversations": {}}
            self._replace(path, self._encode(recovered))
            return recovered
        except (ConversationError, OSError) as primary_error:
            try:
                recovered = self._decode(self._read_file(backup))
            except (ConversationError, OSError, FileNotFoundError):
                raise primary_error
            self._replace(path, self._encode(recovered))
            return recovered

    @staticmethod
    def _encode(state):
        raw = json.dumps(state, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(raw) > MAX_STORE_BYTES:
            raise ConversationError("Conversation store size limit reached", 413)
        return raw

    def _replace(self, path, raw):
        self._check_directory_chain(self.root)
        fd, temporary = tempfile.mkstemp(prefix=".conversation-", dir=self.root)
        try:
            private_mode(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            replace_file(temporary, path)
            sync_directory(self.root)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _write(self, path, backup, state, *, redact_backup=False):
        state["schema_version"] = SCHEMA_VERSION
        raw = self._encode(state)
        if redact_backup:
            self._replace(backup, raw)
        else:
            try:
                previous = self._read_file(path)
            except FileNotFoundError:
                previous = None
            if previous is not None:
                self._replace(backup, previous)
        self._replace(path, raw)

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    @staticmethod
    def _conversation_id(value):
        if not isinstance(value, str) or not _ID.fullmatch(value):
            raise ConversationError("Invalid conversation ID")
        return value

    @staticmethod
    def _current(state, identifier):
        try:
            return state["conversations"][identifier]
        except KeyError as exc:
            raise ConversationError("Conversation not found", 404) from exc

    @staticmethod
    def _check_revision(item, expected_revision):
        if type(expected_revision) is not int or expected_revision != item["revision"]:
            raise ConversationError("Conversation revision conflict", 409)

    @staticmethod
    def _metadata(item, *, include_title=False):
        result = {"conversation_id": item["conversation_id"], "revision": item["revision"],
                  "created_at": item["created_at"], "updated_at": item["updated_at"],
                  "turn_count": len(item["turns"])}
        if include_title and "title" in item:
            result["title"] = item["title"]
        return result

    def list(self, user_id):
        path, backup = self._paths(user_id)
        with self.lock:
            state = self._read(path, backup)
            return {"conversations": [
                self._metadata(item)
                for item in sorted(state["conversations"].values(), key=lambda entry: entry["updated_at"], reverse=True)
            ]}

    def search(self, user_id, query):
        if (not isinstance(query, str) or len(query) > MAX_SEARCH_QUERY or
                any(not char.isprintable() for char in query)):
            raise ConversationError(f"query must be printable and at most {MAX_SEARCH_QUERY} characters")
        needle = query.strip().casefold()
        path, backup = self._paths(user_id)
        with self.lock:
            state = self._read(path, backup)
            matches = []
            for item in sorted(state["conversations"].values(),
                               key=lambda entry: entry["updated_at"], reverse=True):
                if (not needle or needle in item.get("title", "").casefold() or
                        any(needle in turn["text"].casefold() for turn in item["turns"])):
                    matches.append(self._metadata(item, include_title=True))
            return {"conversations": matches}

    def load(self, user_id, conversation_id):
        identifier = self._conversation_id(conversation_id)
        path, backup = self._paths(user_id)
        with self.lock:
            return copy.deepcopy(self._current(self._read(path, backup), identifier))

    @staticmethod
    def _title(value):
        if value is None:
            return None
        if not isinstance(value, str) or len(value) > MAX_TITLE or any(
                not char.isprintable() for char in value):
            raise ConversationError(f"title must be printable and at most {MAX_TITLE} characters")
        value = value.strip()
        return value or None

    def create(self, user_id, payload):
        if not isinstance(payload, dict) or set(payload) - {"turns", "title"} or "turns" not in payload:
            raise ConversationError("Conversation create requires turns and optional title")
        turns = self._validate_turns(payload["turns"])
        title = self._title(payload.get("title"))
        path, backup = self._paths(user_id)
        with self.lock:
            state = self._read(path, backup)
            records = state["conversations"]
            if len(records) >= MAX_CONVERSATIONS:
                raise ConversationError("Conversation limit reached", 413)
            now, identifier = self._now(), uuid.uuid4().hex
            item = {"conversation_id": identifier, "revision": 1, "created_at": now,
                    "updated_at": now, "turns": turns}
            if title:
                item["title"] = title
            records[identifier] = item
            self._write(path, backup, state)
            return copy.deepcopy(item)

    def update(self, user_id, conversation_id, expected_revision, payload):
        identifier = self._conversation_id(conversation_id)
        if not isinstance(payload, dict) or set(payload) - {"turns", "title"} or "turns" not in payload:
            raise ConversationError("Conversation update requires turns and optional title")
        turns = self._validate_turns(payload["turns"])
        title = self._title(payload["title"]) if "title" in payload else ...
        path, backup = self._paths(user_id)
        with self.lock:
            state = self._read(path, backup)
            item = self._current(state, identifier)
            self._check_revision(item, expected_revision)
            updated = {**item, "revision": item["revision"] + 1, "updated_at": self._now(), "turns": turns}
            if title is not ...:
                if title:
                    updated["title"] = title
                else:
                    updated.pop("title", None)
            state["conversations"][identifier] = updated
            self._write(path, backup, state)
            return copy.deepcopy(updated)

    def delete(self, user_id, conversation_id, expected_revision, confirmed):
        identifier = self._conversation_id(conversation_id)
        if confirmed is not True:
            raise ConversationError("Conversation deletion requires confirmation")
        path, backup = self._paths(user_id)
        with self.lock:
            state = self._read(path, backup)
            item = self._current(state, identifier)
            self._check_revision(item, expected_revision)
            del state["conversations"][identifier]
            self._write(path, backup, state, redact_backup=True)
            return {"deleted": True, "conversation_id": identifier}
