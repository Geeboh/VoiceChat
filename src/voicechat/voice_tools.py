"""Bounded read-only discovery tools for the configured voice runtime."""
from __future__ import annotations
import copy
import hashlib
import json
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from .platform_storage import linked

from .backends import BackendError, runtime_voices


ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / "config" / "voice-tools.json"
MANUAL_PATHS = {
    "docs/VOICE-TOOLS-MANUAL.md": ROOT / "docs" / "VOICE-TOOLS-MANUAL.md",
    "docs/SCENE-AUDIO-MANUAL.md": ROOT / "docs" / "SCENE-AUDIO-MANUAL.md",
}
MAX_CATALOG_BYTES = 1_000_000
MAX_MANUAL_BYTES = 100_000
MAX_CURSOR = 128
ACTIVE = (
    "voice_tools_list", "voice_tools_describe", "voice_manual_read",
    "voice_capabilities_get", "voice_library_search", "voice_library_get",
)
ACTIVE_NAMES = frozenset(ACTIVE)
READ_GRANTS = ("voice.read",)
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
READ_ACTIVE = ACTIVE + ("voice_session_get",)


SESSION_TTL = 12 * 60 * 60
SESSION_LIMIT = 256
RECEIPT_LIMIT = 64
WRITE_ACTIVE = ("voice_session_set", "voice_session_reset")
REFERENCE_ACTIVE = "voice_reference_inspect"
REFERENCE_ID = re.compile(r"^[0-9a-f]{32}$")


class SessionVoiceBroker:
    """In-memory session voice state with server-owned grants and receipts."""

    def __init__(self, config):
        self.config = config
        self.lock = threading.RLock()
        self.sessions = {}

    def _expire(self, now):
        for identifier, session in tuple(self.sessions.items()):
            if now - session["touched"] > SESSION_TTL:
                del self.sessions[identifier]
        while len(self.sessions) >= SESSION_LIMIT:
            oldest = min(self.sessions, key=lambda key: self.sessions[key]["touched"])
            del self.sessions[oldest]

    def _session(self, identifier):
        if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{32}", identifier):
            raise BackendError("Unknown voice session")
        session = self.sessions.get(identifier)
        if session is None:
            raise BackendError("Unknown or expired voice session")
        now = time.monotonic()
        if now - session["touched"] > SESSION_TTL:
            del self.sessions[identifier]
            raise BackendError("Unknown or expired voice session")
        session["touched"] = now
        return session

    @staticmethod
    def _revision(session):
        return "r" + str(session["revision"])

    @classmethod
    def _state(cls, identifier, session):
        persona = session.get("persona")
        persona_ref = ({"persona_id": persona["persona_id"], "revision": persona["revision"]}
                       if persona else None)
        return {"session_id": identifier, "voice": session["voice"],
                "previous_voice": session["previous_voice"], "revision": cls._revision(session),
                "persona": persona_ref,
                "model_write_enabled": "voice.session.write" in session["model_grants"]}

    def create(self):
        with self.lock:
            now = time.monotonic()
            self._expire(now)
            identifier = uuid.uuid4().hex
            session = {"voice": self.config["tts"]["voice"], "previous_voice": None,
                       "persona": None, "persona_previous_voice": None,
                       "revision": 0, "model_grants": {"voice.read"}, "receipts": OrderedDict(),
                       "snapshots": OrderedDict(), "reference_id": None, "touched": now}
            self.sessions[identifier] = session
            return self._state(identifier, session)

    def get(self, identifier):
        with self.lock:
            session = self._session(identifier)
            return {**self._state(identifier, session), "inspection_reference_id": session["reference_id"]}

    def set_model_write(self, identifier, enabled):
        if type(enabled) is not bool:
            raise BackendError("enabled must be boolean")
        if enabled and not self.config["llm"].get("allow_session_voice_writes", False):
            raise BackendError("Model voice changes are disabled by the administrator")
        with self.lock:
            session = self._session(identifier)
            if enabled:
                session["model_grants"].add("voice.session.write")
            else:
                session["model_grants"].discard("voice.session.write")
            return self._state(identifier, session)
    def set_reference_grant(self, identifier, reference_id):
        if reference_id is not None and (not isinstance(reference_id, str) or not REFERENCE_ID.fullmatch(reference_id)):
            raise BackendError("A valid selected reference ID is required")
        with self.lock:
            session = self._session(identifier)
            session["reference_id"] = reference_id
            return {"session_id": identifier, "reference_id": reference_id}
    def reference_grant(self, identifier):
        with self.lock:
            return self._session(identifier)["reference_id"]

    def voices(self, identifier, token):
        self.get(identifier)
        return list(runtime_voices(self.config, token))

    def snapshot(self, identifier, generation_id):
        with self.lock:
            session = self._session(identifier)
            snapshot = session["snapshots"].get(generation_id)
            if snapshot is None:
                snapshot = {"session_id": identifier, "generation_id": generation_id,
                            "voice": session["voice"], "revision": self._revision(session),
                            "persona": copy.deepcopy(session.get("persona"))}
                session["snapshots"][generation_id] = snapshot
                while len(session["snapshots"]) > 64:
                    session["snapshots"].popitem(last=False)
            return copy.deepcopy(snapshot)

    def forget_snapshot(self, identifier, generation_id):
        with self.lock:
            session = self.sessions.get(identifier)
            if session:
                session["snapshots"].pop(generation_id, None)

    def model_grants(self, identifier):
        with self.lock:
            return frozenset(self._session(identifier)["model_grants"])
    def activate_persona(self, identifier, persona_snapshot, expected_revision, idempotency_key, grants):
        if (not isinstance(persona_snapshot, dict) or
                set(persona_snapshot) != {"persona_id", "revision", "name", "description", "personality", "profile"} or
                not isinstance(persona_snapshot.get("profile"), dict) or
                set(persona_snapshot["profile"]) != {"item_id", "revision", "voice", "runtime_id", "model_revision"}):
            raise BackendError("Invalid trusted persona snapshot")
        snapshot = copy.deepcopy(persona_snapshot)
        voice = snapshot["profile"]["voice"]
        if not isinstance(voice, str) or not voice:
            raise BackendError("Trusted persona snapshot has no voice")

        def apply(session):
            if session.get("persona") == snapshot:
                raise BackendError("Persona activation has no effective change")
            if session.get("persona") is None:
                session["persona_previous_voice"] = session["voice"]
            session["previous_voice"] = session["voice"]
            session["voice"] = voice
            session["persona"] = snapshot

        return self._mutate(identifier, "activate_persona",
                            {"persona": snapshot, "expected_revision": expected_revision},
                            expected_revision, idempotency_key, grants, apply)

    def deactivate_persona(self, identifier, persona_id, revision, expected_revision, idempotency_key, grants):
        def apply(session):
            persona = session.get("persona")
            if (not persona or persona["persona_id"] != persona_id or
                    persona["revision"] != revision):
                raise BackendError("Active persona does not match the requested deactivation")
            restore_voice = session.get("persona_previous_voice")
            if restore_voice is None:
                raise BackendError("Active persona has no voice to restore")
            session["previous_voice"], session["voice"] = session["voice"], restore_voice
            session["persona"] = None
            session["persona_previous_voice"] = None

        return self._mutate(identifier, "deactivate_persona",
                            {"persona_id": persona_id, "revision": revision,
                             "expected_revision": expected_revision},
                            expected_revision, idempotency_key, grants, apply)

    def select(self, identifier, voice, expected_revision, idempotency_key, grants, token):
        if not isinstance(voice, str) or not voice or len(voice) > 120:
            raise BackendError("voice must be a runtime voice name")
        if voice not in runtime_voices(self.config, token):
            raise BackendError("Voice is not present in the runtime catalog")
        return self._mutate(identifier, "select", {"voice": voice, "expected_revision": expected_revision},
                            expected_revision, idempotency_key, grants,
                            lambda session: self._select(session, voice))
    def reset(self, identifier, target, expected_revision, idempotency_key, grants, token,
              *, trusted_context=None):
        if target not in {"previous_voice", "overrides"}:
            raise BackendError("Reset target is not implemented")
        voices = runtime_voices(self.config, token)

        def apply(session):
            if trusted_context is not None and session.get("persona") is not None:
                raise BackendError("Model voice changes are disabled while a persona is active")
            voice = session["previous_voice"] if target == "previous_voice" else self.config["tts"]["voice"]
            if voice is None:
                raise BackendError("There is no previous session voice to restore")
            if voice == session["voice"] and session.get("persona") is None:
                raise BackendError("Voice reset has no effective change")
            if voice not in voices:
                raise BackendError("Voice is no longer present in the runtime catalog")
            session["previous_voice"], session["voice"] = session["voice"], voice
            session["persona"] = None
            session["persona_previous_voice"] = None

        if trusted_context is not None:
            identifier = trusted_context["session_id"]
            idempotency_key = trusted_context["idempotency_key"]
            grants = trusted_context["authorization_refs"]
        result = self._mutate(identifier, "reset", {"target": target, "expected_revision": expected_revision},
                              expected_revision, idempotency_key, grants, apply, model=trusted_context is not None)
        return {key: value for key, value in result.items() if key != "session_id"} if trusted_context else result

    def set_from_tool(self, trusted_context, arguments, token):
        if (not isinstance(trusted_context, dict) or trusted_context.get("actor_id") != "model" or
                not isinstance(trusted_context.get("session_id"), str) or
                not isinstance(trusted_context.get("generation_id"), str) or
                not isinstance(trusted_context.get("authorization_refs"), list) or
                not isinstance(trusted_context.get("idempotency_key"), str) or
                not isinstance(trusted_context.get("request_id"), str) or
                not isinstance(trusted_context.get("deadline_at"), str)):
            raise BackendError("Invalid server trusted context")
        identifier = trusted_context["session_id"]
        expected_revision = arguments["expected_revision"]
        item_id = arguments["voice_profile_id"]
        voices = runtime_voices(self.config, token)
        voice = next((name for name in voices if _preset_id(name) == item_id), None)
        if voice is None:
            raise BackendError("Runtime voice preset was not found")
        result = self._mutate(
            identifier, "select", {"voice": voice, "expected_revision": expected_revision},
            expected_revision, trusted_context["idempotency_key"], trusted_context["authorization_refs"],
            lambda session: self._select(session, voice, model=True), model=True)
        return {key: value for key, value in result.items() if key != "session_id"}
    @staticmethod
    def _select(session, voice, *, model=False):
        if model and session.get("persona") is not None:
            raise BackendError("Model voice changes are disabled while a persona is active")
        if session["voice"] == voice:
            if session.get("persona") is None:
                raise BackendError("Voice selection has no effective change")
            session["previous_voice"] = session["persona_previous_voice"]
        else:
            session["previous_voice"], session["voice"] = session["voice"], voice
        session["persona"] = None
        session["persona_previous_voice"] = None

    def _mutate(self, identifier, operation, arguments, expected_revision, key, grants, apply, *, model=False):
        if "voice.session.write" not in grants:
            raise BackendError("Session voice write is not authorized")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key):
            raise BackendError("A valid idempotency key is required")
        if not isinstance(expected_revision, str) or not ID_PATTERN.fullmatch(expected_revision):
            raise BackendError("expected_revision is invalid")
        fingerprint = json.dumps([operation, arguments], sort_keys=True, separators=(",", ":"))
        with self.lock:
            session = self._session(identifier)
            if model and "voice.session.write" not in session["model_grants"]:
                raise BackendError("Session voice write permission was revoked")
            receipt = session["receipts"].get(key)
            if receipt:
                old_fingerprint, result = receipt
                if old_fingerprint != fingerprint:
                    raise BackendError("Idempotency key was reused for another mutation")
                return {**result, "replayed_idempotent_result": True}
            if self._revision(session) != expected_revision:
                error = BackendError("Session voice revision conflict")
                error.status = 409
                raise error
            apply(session)
            session["revision"] += 1
            state = self._state(identifier, session)
            result = {**state, "receipt_id": key, "replayed_idempotent_result": False}
            session["receipts"][key] = (fingerprint, result)
            while len(session["receipts"]) > RECEIPT_LIMIT:
                session["receipts"].popitem(last=False)
            return result


def _preset_id(name):
    return "runtime:" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:32]


def _read(path: Path, maximum: int) -> bytes:
    try:
        if linked(path) or not path.is_file() or path.stat().st_size > maximum:
            raise BackendError("Voice tool source is not a bounded regular file")
        data = path.read_bytes()
    except OSError as exc:
        raise BackendError("Voice tool source is unavailable") from exc
    if len(data) > maximum:
        raise BackendError("Voice tool source exceeds its size limit")
    return data


@lru_cache(maxsize=1)
def _load_catalog():
    raw = _read(CATALOG_PATH, MAX_CATALOG_BYTES)
    try:
        data = json.loads(raw)
    except (UnicodeError, ValueError) as exc:
        raise BackendError("Voice tool catalog is invalid") from exc
    if not isinstance(data, dict) or not isinstance(data.get("tools"), list):
        raise BackendError("Voice tool catalog has an invalid structure")
    tools = {}
    for item in data["tools"]:
        if (not isinstance(item, dict) or not isinstance(item.get("name"), str)
                or item["name"] in tools or not isinstance(item.get("input_schema"), dict)):
            raise BackendError("Voice tool catalog has an invalid tool entry")
        tools[item["name"]] = item
    manuals = {}
    declared = data.get("manual", {})
    for document in [declared, *(declared.get("additional_manuals", []) if isinstance(declared, dict) else [])]:
        if not isinstance(document, dict) or document.get("path") not in MANUAL_PATHS:
            raise BackendError("Voice tool catalog declares an untrusted manual")
        contents = _read(MANUAL_PATHS[document["path"]], MAX_MANUAL_BYTES).decode("utf-8")
        for topic in document.get("topics", []):
            topic_id = topic.get("id") if isinstance(topic, dict) else None
            if not isinstance(topic_id, str) or topic_id in manuals:
                raise BackendError("Voice tool catalog has invalid manual topics")
            start_marker = f"<!-- topic: {topic_id} -->"
            end_marker = "<!-- /topic -->"
            start = contents.find(start_marker)
            end = contents.find(end_marker, start + len(start_marker)) if start >= 0 else -1
            if start < 0 or end < 0 or contents.find(start_marker, start + len(start_marker)) >= 0:
                raise BackendError("Voice tool manual topic is missing or ambiguous")
            manuals[topic_id] = contents[start + len(start_marker):end].strip()
    return data, tools, manuals, hashlib.sha256(raw).hexdigest()[:16]


def _cursor(value, *, default=0):
    if value is None:
        return default
    if not isinstance(value, str) or not value or len(value) > MAX_CURSOR or not value.isdecimal():
        raise BackendError("Invalid continuation cursor")
    return int(value)


def _validate(schema, value, path="arguments"):
    if not isinstance(schema, dict):
        raise BackendError("Invalid tool schema")
    typ = schema.get("type")
    valid = {
        "object": lambda v: isinstance(v, dict),
        "array": lambda v: isinstance(v, list),
        "string": lambda v: isinstance(v, str),
        "integer": lambda v: type(v) is int,
        "number": lambda v: type(v) in (int, float),
        "boolean": lambda v: type(v) is bool,
        "null": lambda v: v is None,
    }.get(typ)
    if valid is None or not valid(value):
        raise BackendError(f"Invalid {path}: expected {typ}")
    if typ == "object":
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False and set(value) - set(props):
            raise BackendError(f"Invalid {path}: unknown argument")
        if any(key not in value for key in schema.get("required", [])):
            raise BackendError(f"Invalid {path}: missing required argument")
        for key, item in value.items():
            if key in props:
                _validate(props[key], item, f"{path}.{key}")
    if typ == "array":
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", 1_000_000):
            raise BackendError(f"Invalid {path}: array size out of range")
        if schema.get("uniqueItems") and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
            raise BackendError(f"Invalid {path}: duplicate array items")
        for item in value:
            _validate(schema.get("items", {}), item, path + "[]")
    if typ == "string":
        if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", 1_000_000):
            raise BackendError(f"Invalid {path}: string length out of range")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            raise BackendError(f"Invalid {path}: invalid format")
    if typ in {"integer", "number"}:
        if value < schema.get("minimum", float("-inf")) or value > schema.get("maximum", float("inf")):
            raise BackendError(f"Invalid {path}: number out of range")
    if "enum" in schema and value not in schema["enum"]:
        raise BackendError(f"Invalid {path}: unsupported value")

def _summary(item, active):
    return {
        "name": item["name"], "category": item.get("category"),
        "description": item.get("description", ""), "available": item["name"] in active,
        "reason": None if item["name"] in active else "Catalog contract only; no live handler",
        "mutates": bool(item.get("mutates")),
    }


def _tool(item, schema=None):
    return {"type": "function", "function": {
        "name": item["name"], "description": item["description"],
        "parameters": copy.deepcopy(schema if schema is not None else item["input_schema"]),
    }}


def _session_schema(item):
    schema = copy.deepcopy(item["input_schema"])
    if item["name"] == "voice_session_set":
        schema["properties"] = {key: schema["properties"][key]
                                for key in ("expected_revision", "voice_profile_id", "scope")}
        schema["properties"]["scope"]["enum"] = ["session"]
        schema["required"] = ["expected_revision", "voice_profile_id", "scope"]
    elif item["name"] == "voice_session_reset":
        schema["properties"]["target"]["enum"] = ["previous_voice", "overrides"]
    return schema


class VoiceTools:
    """Read-only discovery plus session writes only under a server-issued grant."""

    def __init__(self, config, token, session_voice=None, session_id=None,
                 grants=(), generation_id=None, assets=None):
        if not isinstance(config, dict) or token is None:
            raise BackendError("Authenticated voice tool context is required")
        self.config = config
        self.token = token
        self.session_voice = session_voice
        self.session_id = session_id
        self.grants = frozenset(grants)
        self.generation_id = generation_id
        self.assets = assets
        self.catalog, self.tools, self.manuals, self.revision = _load_catalog()

    def _trusted_grants(self):
        return (self.session_voice.model_grants(self.session_id)
                if self.session_voice and self.session_id else frozenset())

    def active_names(self):
        grants = self._trusted_grants()
        names = list(ACTIVE)
        if "voice.read" in grants:
            names.append("voice_session_get")
            if "voice.session.write" in grants:
                names.extend(WRITE_ACTIVE)
            if (self.session_voice and self.session_id and
                    self.session_voice.reference_grant(self.session_id)):
                names.append(REFERENCE_ACTIVE)
        return frozenset(name for name in names if name in self.tools)

    def definitions(self):
        active = self.active_names()
        return [_tool(self.tools[name], _session_schema(self.tools[name])
                      if name in WRITE_ACTIVE else None)
                for name in READ_ACTIVE + WRITE_ACTIVE + (REFERENCE_ACTIVE,) if name in active]

    def call(self, name, args, call_id=None):
        active = self.active_names()
        if not isinstance(name, str) or name not in active:
            raise BackendError("Voice tool is not implemented or authorized")
        if not isinstance(args, dict):
            raise BackendError("Tool arguments must be an object")
        schema = _session_schema(self.tools[name]) if name in WRITE_ACTIVE else self.tools[name]["input_schema"]
        _validate(schema, args)
        dispatch = {
            "voice_tools_list": self._list,
            "voice_tools_describe": self._describe,
            "voice_manual_read": self._manual,
            "voice_capabilities_get": self._capabilities,
            "voice_library_search": self._library_search,
            "voice_library_get": self._library_get,
            "voice_session_get": self._session_get,
            "voice_session_set": lambda values: self._session_set(values, call_id),
            "voice_session_reset": lambda values: self._session_reset(values, call_id),
            REFERENCE_ACTIVE: self._reference_inspect,
        }
        return dispatch[name](args)
    def _reference_inspect(self, args):
        self._tool_grant("voice.read")
        if self.assets is None or not self.session_voice or not self.session_id:
            return {"status": "unavailable", "reason": "reference_inspection_unavailable"}
        reference_id = self.session_voice.reference_grant(self.session_id)
        if args["reference_id"] != reference_id:
            raise BackendError("Reference is not the session's explicitly selected inspection target")
        from .reference_inspection import inspect_reference
        result = inspect_reference(self.assets, reference_id)
        if self.session_voice.reference_grant(self.session_id) != reference_id:
            return {"status": "unavailable", "reason": "inspection_authorization_revoked"}
        return result
    def call_with_context(self, name, args, *, call_id):
        return self.call(name, args, call_id=call_id)

    def _tool_grant(self, capability):
        if not self.session_voice or not self.session_id:
            raise BackendError("A server-issued session context is required")
        if capability not in self._trusted_grants():
            raise BackendError(f"Session tool requires trusted grant {capability}")

    def _session_get(self, args):
        self._tool_grant("voice.read")
        state = self.session_voice.get(self.session_id)
        return {key: value for key, value in state.items() if key != "session_id"}

    def _idempotency_key(self, call_id):
        if not isinstance(call_id, str) or not call_id:
            raise BackendError("A server-correlated tool call ID is required for mutations")
        digest = hashlib.sha256((self.generation_id or "").encode() + b":" + call_id.encode()).hexdigest()[:40]
        return "model:" + digest

    def _trusted_context(self, call_id):
        grants = self._trusted_grants()
        self._tool_grant("voice.session.write")
        if not isinstance(self.generation_id, str) or not ID_PATTERN.fullmatch(self.generation_id):
            raise BackendError("A generation-bound model context is required")
        deadline = datetime.now(timezone.utc) + timedelta(seconds=self.config["llm"]["timeout_seconds"])
        return {"actor_id": "model", "session_id": self.session_id,
                "generation_id": self.generation_id, "authorization_refs": sorted(grants),
                "idempotency_key": self._idempotency_key(call_id),
                "deadline_at": deadline.isoformat(), "request_id": uuid.uuid4().hex}

    def _session_set(self, args, call_id):
        context = self._trusted_context(call_id)
        return self.session_voice.set_from_tool(context, args, self.token)

    def _session_reset(self, args, call_id):
        context = self._trusted_context(call_id)
        return self.session_voice.reset(
            self.session_id, args["target"], args["expected_revision"], context["idempotency_key"],
            context["authorization_refs"], self.token, trusted_context=context)

    def _list(self, args):
        query = args.get("query", "").casefold()
        category = args.get("category")
        include_unavailable = args.get("include_unavailable", False)
        matches = []
        active = self.active_names()
        for item in self.catalog["tools"]:
            summary = _summary(item, active)
            if not summary["available"] and not include_unavailable:
                continue
            if category and item.get("category") != category:
                continue
            if query and query not in (item["name"] + " " + item.get("category", "") + " " + item.get("description", "")).casefold():
                continue
            matches.append(summary)
        offset = _cursor(args.get("cursor"))
        limit = args.get("limit", 20)
        if offset > len(matches):
            raise BackendError("Continuation cursor is outside the result set")
        page = matches[offset:offset + limit]
        next_cursor = str(offset + len(page)) if offset + len(page) < len(matches) else None
        return {"items": page, "total_matches": len(matches), "next_cursor": next_cursor,
                "catalog_revision": self.revision, "read_grants": list(READ_GRANTS)}

    def _describe(self, args):
        active = self.active_names()
        result = []
        for name in args["names"]:
            item = self.tools.get(name)
            if item is None:
                raise BackendError("Unknown voice tool name")
            available = name in active
            schema = _session_schema(item) if name in WRITE_ACTIVE else item["input_schema"]
            result.append({"name": name, "category": item.get("category"),
                           "description": item.get("description"), "available": available,
                           "reason": None if available else "Catalog contract only; no live handler or trusted grant",
                           "input_schema": copy.deepcopy(schema), "returns": item.get("returns", []),
                           "errors": item.get("errors", []), "required_capabilities": item.get("required_capabilities", []),
                           "required_grants": list(item.get("required_grants", [])), "mutates": bool(item.get("mutates")),
                           "manual_topic": item.get("manual_topic")})
        return {"items": result, "catalog_revision": self.revision}

    def _manual(self, args):
        topic = args["topic"]
        if topic not in self.manuals:
            raise BackendError("Unknown manual topic")
        text = self.manuals[topic]
        offset = _cursor(args.get("cursor"))
        limit = args.get("limit_chars", 4000)
        if offset > len(text):
            raise BackendError("Continuation cursor is outside the manual topic")
        end = min(offset + limit, len(text))
        return {"topic": topic, "text": text[offset:end], "next_cursor": str(end) if end < len(text) else None,
                "catalog_revision": self.revision}

    def _capabilities(self, args):
        tts = self.config["tts"]
        runtime_id = tts.get("runtime_id") or None
        if "runtime_id" in args and args["runtime_id"] != runtime_id:
            raise BackendError("The requested runtime is not the configured speech runtime")
        voices = runtime_voices(self.config, self.token)
        requested = args.get("voice_profile_id")
        voice = next((name for name in voices if _preset_id(name) == requested), None)
        if requested and voice is None:
            raise BackendError("The requested preset is not in the current speech inventory")
        configured = tts.get("voice")
        return {"runtime_inventory_observed": True, "runtime_voice_names": list(voices),
                "configured_voice": configured, "selected_preset": voice,
                "configured_voice_present": isinstance(configured, str) and any(
                    configured.casefold() == name.casefold() for name in voices),
                "runtime_id": runtime_id,
                "declared_model_revision": tts.get("model_revision") or None,
                "qualification": "not assessed", "capabilities": {
                    "delivery_instructions": "configured" if tts.get("supports_instructions") else "unsupported",
                    "speech_format": "mono s16le PCM at 24000 Hz"},
                "note": "Preset names were observed. Runtime and model pins are administrator declarations, not attestations or listening results."}
    def _library_search(self, args):
        kinds = args.get("kinds")
        if kinds is not None and any(kind != "voice_profile" for kind in kinds):
            raise BackendError("Only named runtime voice presets are available in this read-only library")
        for key in ("tags", "required_capabilities"):
            if args.get(key):
                raise BackendError(f"{key} filtering is not available for runtime voice names")
        if args.get("include_trashed", False):
            raise BackendError("Runtime voice inventory has no trash state")
        voices = runtime_voices(self.config, self.token)
        query = args.get("query", "").casefold()
        entries = [{"item_id": _preset_id(name), "kind": "speaker", "name": name, "revision": None,
                    "compatibility": "present in authenticated runtime inventory"} for name in voices
                   if not query or query in name.casefold()]
        offset = _cursor(args.get("cursor"))
        limit = args.get("limit", 10)
        if offset > len(entries):
            raise BackendError("Continuation cursor is outside the result set")
        page = entries[offset:offset + limit]
        return {"items": page, "total_matches": len(entries),
                "next_cursor": str(offset + len(page)) if offset + len(page) < len(entries) else None,
                "note": "Only names observed in the authenticated runtime are listed; no qualification or readiness is implied."}

    def _library_get(self, args):
        fields = args["fields"]
        if any(field != "summary" for field in fields):
            raise BackendError("Only summary metadata is available for runtime voice presets")
        voices = runtime_voices(self.config, self.token)
        name = next((voice for voice in voices if _preset_id(voice) == args["item_id"]), None)
        if name is None:
            raise BackendError("Runtime voice preset was not found")
        return {"item_id": args["item_id"], "kind": "speaker", "name": name,
                "metadata": {"compatibility": "present in authenticated runtime inventory"},
                "qualification": "not assessed", "revision": None,
                "note": "Runtime presence does not establish model qualification, C11, readiness, or active session state."}
