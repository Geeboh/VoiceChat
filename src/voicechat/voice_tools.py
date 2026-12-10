"""Bounded read-only discovery tools for the configured voice runtime."""
from __future__ import annotations

import copy
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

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


def _preset_id(name):
    return "runtime:" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:32]


def _read(path: Path, maximum: int) -> bytes:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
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
def _tool(item):
    return {"type": "function", "function": {
        "name": item["name"], "description": item["description"],
        "parameters": copy.deepcopy(item["input_schema"]),
    }}


def _summary(item, active):
    return {
        "name": item["name"], "category": item.get("category"),
        "description": item.get("description", ""), "available": item["name"] in active,
        "reason": None if item["name"] in active else "Catalog contract only; no live handler",
        "mutates": bool(item.get("mutates")),
    }


class VoiceTools:
    """Read-only broker. Authorization is fixed to the authenticated voice.read context."""

    def __init__(self, config, token):
        if not isinstance(config, dict) or token is None:
            raise BackendError("Authenticated voice tool context is required")
        self.config = config
        self.token = token
        self.catalog, self.tools, self.manuals, self.revision = _load_catalog()

    def definitions(self):
        return [_tool(self.tools[name]) for name in ACTIVE if name in self.tools]

    def call(self, name, args):
        if not isinstance(name, str) or name not in ACTIVE_NAMES or name not in self.tools:
            raise BackendError("Voice tool is not implemented")
        if not isinstance(args, dict):
            raise BackendError("Tool arguments must be an object")
        _validate(self.tools[name]["input_schema"], args)
        dispatch = {
            "voice_tools_list": self._list,
            "voice_tools_describe": self._describe,
            "voice_manual_read": self._manual,
            "voice_capabilities_get": self._capabilities,
            "voice_library_search": self._library_search,
            "voice_library_get": self._library_get,
        }
        return dispatch[name](args)

    def _list(self, args):
        query = args.get("query", "").casefold()
        category = args.get("category")
        include_unavailable = args.get("include_unavailable", False)
        matches = []
        for item in self.catalog["tools"]:
            summary = _summary(item, ACTIVE_NAMES)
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
        result = []
        for name in args["names"]:
            item = self.tools.get(name)
            if item is None:
                raise BackendError("Unknown voice tool name")
            available = name in ACTIVE_NAMES
            result.append({"name": name, "category": item.get("category"),
                           "description": item.get("description"), "available": available,
                           "reason": None if available else "Catalog contract only; no live handler",
                           "input_schema": copy.deepcopy(item["input_schema"]), "returns": item.get("returns", []),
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
        if args.get("voice_profile_id") or args.get("runtime_id"):
            raise BackendError("Specific profile/runtime capability lookup is not implemented")
        voices = runtime_voices(self.config, self.token)
        configured = self.config.get("tts", {}).get("voice")
        return {"runtime_inventory_observed": True, "runtime_voice_names": list(voices),
                "configured_voice": configured,
                "configured_voice_present": isinstance(configured, str) and configured.casefold() in {voice.casefold() for voice in voices},
                "qualification": "not assessed", "capabilities": [],
                "note": "Runtime inventory confirms names only; it does not establish model qualification, C11, or active session state."}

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
