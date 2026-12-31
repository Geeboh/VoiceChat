"""Private, literal-only pronunciation rules for TTS input."""
from __future__ import annotations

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
import unicodedata
import uuid

SCHEMA_VERSION = 1
MAX_FILE_BYTES = 64 * 1024
MAX_RULES = 100
MAX_TEXT = 4000
MAX_SOURCE = 64
MAX_REPLACEMENT = 128
_MAX_WORDS = 5

_PROTECTED = re.compile(
    r"```[\s\S]*?```|`[^`\r\n]*`|(?:https?://|www\.)[^\s<>]+|"
    r"\b[\w.-]+/[\w./-]+|\b[\w.-]+\\[^\s<>]+|\b[\w.-]+\.[A-Za-z0-9]{1,8}\b|"
    r"\b[A-Za-z0-9]+_[A-Za-z0-9_]+\b|"
    r"\b[A-Za-z_][\w]*\([^()\r\n]*\)"
)
_CODE_LINE = re.compile(
    r"^\s*(?:def|class|import|from|return|const|let|var)\b|"
    r"(?:=>|==|!=|:=|&&|\|\||[{}])|\w+\s*=\s*\S|"
    r"\w+\s*[+*<>]\s*\w+",
    re.MULTILINE,
)


class PronunciationError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _word_char(char: str) -> bool:
    return char.isalpha() or char.isnumeric() or unicodedata.category(char).startswith("M")

def _boundary_char(char: str) -> bool:
    return char == "_" or _word_char(char)

def _term(value: object, field: str, maximum: int, *, words_only: bool = False) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum or value.strip() != value:
        raise PronunciationError(f"{field} must be a nonempty string of at most {maximum} characters")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise PronunciationError(f"{field} must be valid UTF-8") from exc
    if not all(char.isprintable() for char in value):
        raise PronunciationError(f"{field} must contain printable text only")
    if words_only:
        _validate_words(value, field)
    return value


def _validate_words(value: str, field: str) -> None:
    count = 0
    in_word = False
    for index, char in enumerate(value):
        if _word_char(char):
            if not in_word:
                count += 1
                in_word = True
            continue
        if char in "'-" and index > 0 and index + 1 < len(value) and _word_char(value[index - 1]) and _word_char(value[index + 1]):
            continue
        if char == " " and index > 0 and index + 1 < len(value) and value[index - 1] != " " and value[index + 1] != " ":
            in_word = False
            continue
        raise PronunciationError(f"{field} may contain words and single spaces only")
    if count > _MAX_WORDS:
        raise PronunciationError(f"{field} may contain at most {_MAX_WORDS} words")


def _rule(source: object, replacement: object, rule_id: str) -> dict:
    source = _term(source, "source", MAX_SOURCE, words_only=True)
    replacement = _term(replacement, "replacement", MAX_REPLACEMENT, words_only=True)
    return {"id": rule_id, "source": source, "replacement": replacement}


def _ordered(rules: list[dict]) -> list[dict]:
    return sorted(rules, key=lambda rule: (-len(rule["source"].split()), -len(rule["source"]),
                                           rule["source"].casefold(), rule["id"]))


def _apply(text: str, rules: list[dict]) -> tuple[str, list[dict]]:
    if not rules or len(text) > MAX_TEXT or _CODE_LINE.search(text):
        return text, []
    ordered = _ordered(rules)
    alternatives, by_group = [], {}
    for index, rule in enumerate(ordered):
        words = rule["source"].split(" ")
        group = f"rule_{index}"
        alternatives.append(f"(?P<{group}>(?<!\\w)" + r"\s+".join(re.escape(word) for word in words) + r"(?!\w))")
        by_group[group] = rule
    matcher = re.compile("(?:" + "|".join(alternatives) + ")", re.IGNORECASE)
    counts = {rule["id"]: 0 for rule in ordered}

    def render_segment(segment: str, offset: int) -> str:
        def replace(match: re.Match) -> str:
            start, end = offset + match.start(), offset + match.end()
            if ((start and _boundary_char(text[start - 1])) or
                    (end < len(text) and _boundary_char(text[end]))):
                return match.group(0)
            rule = by_group[match.lastgroup]
            counts[rule["id"]] += 1
            return rule["replacement"]
        return matcher.sub(replace, segment)

    output, cursor = [], 0
    for protected in _PROTECTED.finditer(text):
        output.append(render_segment(text[cursor:protected.start()], cursor))
        output.append(protected.group(0))
        cursor = protected.end()
    output.append(render_segment(text[cursor:], cursor))
    audit = [{"rule_id": rule["id"], "source": rule["source"], "replacement": rule["replacement"],
              "matches": counts[rule["id"]]} for rule in ordered if counts[rule["id"]]]
    return "".join(output), audit


class PronunciationLexicon:
    """Versioned private store. Mutations require the revision returned by get()."""

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self._thread_lock = threading.RLock()
        if WINDOWS:
            plain_path(self.path.parent)
        private_mkdir(self.path.parent, parents=True, exist_ok=True)
        if WINDOWS:
            private_directory(self.path.parent)
        with self._locked():
            if not self.path.exists():
                self._write({"schema_version": SCHEMA_VERSION, "revision": 0, "enabled": False, "rules": []})
            self._read()

    def _locked(self):
        return _FileLock(self._thread_lock, self.lock_path)

    @staticmethod
    def _read_file(path: Path) -> bytes:
        fd = open_regular_fd(path)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise PronunciationError("Pronunciation lexicon path is not a regular file", 500)
            raw = stream.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise PronunciationError("Pronunciation lexicon exceeds its size limit", 500)
        return raw

    def _read(self) -> dict:
        try:
            raw = self._read_file(self.path)
            state = json.loads(raw)
        except FileNotFoundError as exc:
            raise PronunciationError("Pronunciation lexicon disappeared", 500) from exc
        except PronunciationError:
            raise
        except (OSError, UnicodeError, ValueError) as exc:
            raise PronunciationError("Pronunciation lexicon is corrupt or unavailable; refusing to overwrite it", 500) from exc
        if (not isinstance(state, dict) or set(state) != {"schema_version", "revision", "enabled", "rules"} or
                type(state.get("schema_version")) is not int or state["schema_version"] != SCHEMA_VERSION or
                type(state.get("revision")) is not int or state["revision"] < 0 or
                type(state.get("enabled")) is not bool or not isinstance(state.get("rules"), list) or
                len(state["rules"]) > MAX_RULES):
            raise PronunciationError("Pronunciation lexicon has an invalid shape or unsupported version", 500)
        ids, sources = set(), set()
        for rule in state["rules"]:
            if not isinstance(rule, dict) or set(rule) != {"id", "source", "replacement"}:
                raise PronunciationError("Pronunciation lexicon contains an invalid rule", 500)
            rule_id = rule["id"]
            if not isinstance(rule_id, str) or not re.fullmatch(r"[0-9a-f]{32}", rule_id) or rule_id in ids:
                raise PronunciationError("Pronunciation lexicon contains an invalid rule ID", 500)
            checked = _rule(rule["source"], rule["replacement"], rule_id)
            source = checked["source"].casefold()
            if source in sources:
                raise PronunciationError("Pronunciation lexicon contains duplicate source rules", 500)
            ids.add(rule_id)
            sources.add(source)
        return state

    def _write(self, state: dict) -> None:
        raw = json.dumps(state, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if len(raw) > MAX_FILE_BYTES:
            raise PronunciationError("Pronunciation lexicon size limit reached", 413)
        fd, temporary = tempfile.mkstemp(prefix=".pronunciation-", dir=self.path.parent)
        try:
            private_mode(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            replace_file(temporary, self.path)
            sync_directory(self.path.parent)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    @staticmethod
    def _revision(value: object) -> int:
        if type(value) is not int or value < 0:
            raise PronunciationError("expected_revision must be a nonnegative integer")
        return value

    def _mutate(self, expected_revision: int, update) -> dict:
        expected_revision = self._revision(expected_revision)
        with self._locked():
            state = self._read()
            if state["revision"] != expected_revision:
                raise PronunciationError("Pronunciation lexicon revision conflict", 409)
            update(state)
            state["revision"] += 1
            self._write(state)
            return state

    def get(self) -> dict:
        with self._locked():
            return self._read()

    def add(self, source: str, replacement: str, expected_revision: int) -> dict:
        checked = _rule(source, replacement, uuid.uuid4().hex)
        def update(state):
            if len(state["rules"]) >= MAX_RULES:
                raise PronunciationError("Pronunciation lexicon rule limit reached", 413)
            if any(rule["source"].casefold() == checked["source"].casefold() for rule in state["rules"]):
                raise PronunciationError("A pronunciation rule for this source already exists", 409)
            state["rules"].append(checked)
        return self._mutate(expected_revision, update)

    def remove(self, rule_id: str, expected_revision: int) -> dict:
        if not isinstance(rule_id, str) or not re.fullmatch(r"[0-9a-f]{32}", rule_id):
            raise PronunciationError("Invalid pronunciation rule ID")
        def update(state):
            rules = [rule for rule in state["rules"] if rule["id"] != rule_id]
            if len(rules) == len(state["rules"]):
                raise PronunciationError("Pronunciation rule not found", 404)
            state["rules"] = rules
        return self._mutate(expected_revision, update)

    def set_enabled(self, enabled: bool, expected_revision: int) -> dict:
        if type(enabled) is not bool:
            raise PronunciationError("enabled must be a boolean")
        def update(state):
            if state["enabled"] == enabled:
                raise PronunciationError("Pronunciation lexicon already has this enabled state", 409)
            state["enabled"] = enabled
        return self._mutate(expected_revision, update)

    def preview(self, text: str, source: str | None = None, replacement: str | None = None) -> dict:
        if not isinstance(text, str) or len(text) > MAX_TEXT:
            raise PronunciationError(f"text must be a string of at most {MAX_TEXT} characters")
        state = self.get()
        rules = list(state["rules"])
        if (source is None) != (replacement is None):
            raise PronunciationError("source and replacement must be supplied together")
        if source is not None:
            candidate = _rule(source, replacement, "preview")
            if any(rule["source"].casefold() == candidate["source"].casefold() for rule in rules):
                raise PronunciationError("A pronunciation rule for this source already exists", 409)
            rules.append(candidate)
        rendered, matches = _apply(text, rules)
        return {"revision": state["revision"], "enabled": state["enabled"], "text": rendered,
                "matches": matches, "candidate": source is not None}

    def apply(self, text: str) -> str:
        if not isinstance(text, str) or len(text) > MAX_TEXT:
            return text
        state = self.get()
        if not state["enabled"]:
            return text
        return _apply(text, state["rules"])[0]


class _FileLock:
    def __init__(self, thread_lock: threading.RLock, path: Path):
        self.thread_lock, self.path, self.fd = thread_lock, path, None

    def __enter__(self):
        self.thread_lock.acquire()
        try:
            self.fd = lock_open(self.path)
            if not stat.S_ISREG(os.fstat(self.fd).st_mode):
                raise PronunciationError("Pronunciation lock path is not a regular file", 500)
            private_mode(self.fd, 0o600)
            lock_exclusive(self.fd)
            return self
        except Exception:
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None
            self.thread_lock.release()
            raise

    def __exit__(self, *_):
        try:
            lock_release(self.fd)
            os.close(self.fd)
        finally:
            self.thread_lock.release()
