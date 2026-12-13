#!/usr/bin/env python3
"""Read the proposed VoiceChat tool catalog/manual; never execute voice operations."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = "config/voice-tools.json"
MANUAL_PATH = "docs/VOICE-TOOLS-MANUAL.md"
SCENE_MANUAL_PATH = "docs/SCENE-AUDIO-MANUAL.md"
ADDITIONAL_MANUAL_PATHS = frozenset({SCENE_MANUAL_PATH})
NOTE = ("Offline specification helper only. No tool dispatcher, backend, audio, network, "
        "or system operation is executed. Required capabilities and grants are not verified availability or permission.")
NAME = re.compile(r"[a-z][a-z0-9_]{1,63}")
TOPIC = re.compile(r"[a-z][a-z0-9_-]{0,63}")
TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}


class CatalogError(ValueError):
    pass


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise CatalogError("Duplicate JSON key: " + key)
        result[key] = value
    return result


def _constant(value):
    raise CatalogError("Non-standard JSON constant: " + value)


def read_source(root, relative, maximum):
    """Read a bounded regular source file without following component symlinks."""
    root = Path(root).absolute()
    rel = PurePosixPath(relative)
    if (not isinstance(relative, str) or not relative or "\\" in relative
            or rel.is_absolute() or ".." in rel.parts or not rel.parts):
        raise CatalogError("Source path must remain inside the repository")
    if root.resolve(strict=True) != root:
        raise CatalogError("Repository root must not contain symlinks")
    opened = []
    try:
        descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        opened.append(descriptor)
        for component in rel.parts[:-1]:
            descriptor = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                 dir_fd=descriptor)
            opened.append(descriptor)
        descriptor = os.open(rel.parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=descriptor)
        opened.append(descriptor)
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > maximum:
            raise CatalogError("Source must be a bounded regular file: " + relative)
        with os.fdopen(os.dup(descriptor), "rb") as source:
            content = source.read(maximum + 1)
        if len(content) > maximum:
            raise CatalogError("Source exceeds its byte limit: " + relative)
        return content.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise CatalogError("Cannot read safe source file: " + relative) from exc
    finally:
        for descriptor in reversed(opened):
            os.close(descriptor)


def strings(value, label, *, allow_empty=True):
    if (not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value)
            or len(set(value)) != len(value) or (not allow_empty and not value)):
        raise CatalogError(label + " must be a list of distinct nonempty strings")


def schema_structure(schema, label="input_schema", depth=0):
    """Check selected structural invariants, not complete JSON Schema semantics."""
    if depth > 24 or not isinstance(schema, dict):
        raise CatalogError(label + " must be a bounded inline schema object")
    if "$ref" in schema:
        raise CatalogError(label + " must be fully inline; $ref is not supported")
    kind = schema.get("type")
    if kind is not None:
        kinds = kind if isinstance(kind, list) else [kind]
        if (not kinds or any(not isinstance(item, str) or item not in TYPES for item in kinds)
                or len(set(kinds)) != len(kinds)):
            raise CatalogError(label + " has an invalid type")
    properties = schema.get("properties", {})
    if not isinstance(properties, dict) or any(not isinstance(key, str) or not key for key in properties):
        raise CatalogError(label + ".properties must be an object")
    required = schema.get("required", [])
    strings(required, label + ".required")
    if set(required) - set(properties):
        raise CatalogError(label + " requires an undeclared property")
    for name, child in properties.items():
        schema_structure(child, label + ".properties." + name, depth + 1)
    if "additionalProperties" in schema:
        additional = schema["additionalProperties"]
        if isinstance(additional, dict):
            schema_structure(additional, label + ".additionalProperties", depth + 1)
        elif type(additional) is not bool:
            raise CatalogError(label + ".additionalProperties must be boolean or a schema")
    if "items" in schema:
        child = schema["items"]
        if type(child) is not bool:
            schema_structure(child, label + ".items", depth + 1)
    for composition in ("allOf", "anyOf", "oneOf", "prefixItems"):
        if composition in schema:
            branches = schema[composition]
            if not isinstance(branches, list) or not branches:
                raise CatalogError(label + "." + composition + " must be a nonempty array")
            for index, child in enumerate(branches):
                if type(child) is not bool:
                    schema_structure(child, f"{label}.{composition}[{index}]", depth + 1)
    for keyword in ("not", "if", "then", "else", "contains", "propertyNames"):
        if keyword in schema and type(schema[keyword]) is not bool:
            schema_structure(schema[keyword], label + "." + keyword, depth + 1)
    for keyword in ("$defs", "patternProperties", "dependentSchemas"):
        if keyword in schema:
            if not isinstance(schema[keyword], dict):
                raise CatalogError(label + "." + keyword + " must be an object")
            for name, child in schema[keyword].items():
                if type(child) is not bool:
                    schema_structure(child, label + "." + keyword + "." + name, depth + 1)
    for keyword in ("minLength", "maxLength", "minItems", "maxItems", "minProperties", "maxProperties"):
        if keyword in schema and (type(schema[keyword]) is not int or schema[keyword] < 0):
            raise CatalogError(label + "." + keyword + " must be a nonnegative integer")
    if "enum" in schema and (not isinstance(schema["enum"], list) or not schema["enum"]):
        raise CatalogError(label + ".enum must be a nonempty array")


def manual_sections(text):
    result, active, lines = {}, None, []
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        start = re.fullmatch(r"<!-- topic: ([a-z][a-z0-9_-]{0,63}) -->", stripped)
        if start:
            if active is not None or start[1] in result:
                raise CatalogError("Nested or duplicate manual topic")
            active, lines = start[1], []
        elif stripped == "<!-- /topic -->":
            if active is None:
                raise CatalogError("Manual topic closing marker has no opening marker")
            body = "".join(lines).strip()
            if not body:
                raise CatalogError("Manual topic must not be empty: " + active)
            result[active], active, lines = body, None, []
        elif "<!-- topic:" in stripped or "<!-- /topic" in stripped:
            raise CatalogError("Malformed manual topic marker")
        elif active is not None:
            lines.append(line)
    if active is not None:
        raise CatalogError("Unclosed manual topic: " + active)
    return result


def declared_manuals(manual):
    """Accept the primary manual plus explicitly allowlisted application manuals."""
    if not isinstance(manual, dict) or manual.get("path") != MANUAL_PATH:
        raise CatalogError("Catalog manual path must be the fixed repository manual")
    additional = manual.get("additional_manuals", [])
    if not isinstance(additional, list) or len(additional) > len(ADDITIONAL_MANUAL_PATHS):
        raise CatalogError("Additional manuals must be a bounded list of trusted repository manuals")
    paths = {MANUAL_PATH}
    for document in additional:
        path = document.get("path") if isinstance(document, dict) else None
        if not isinstance(path, str) or path not in ADDITIONAL_MANUAL_PATHS or path in paths:
            raise CatalogError("Additional manual path is not a unique trusted repository manual")
        paths.add(path)
    return [manual] + additional


def load_manuals(root, manual):
    sections, all_ids = {}, set()
    for document in declared_manuals(manual):
        topics = document.get("topics")
        if not isinstance(topics, list) or not 1 <= len(topics) <= 64:
            raise CatalogError("Each manual must declare between 1 and 64 topics")
        topic_ids = []
        for item in topics:
            if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                    or not TOPIC.fullmatch(item["id"]) or not isinstance(item.get("title"), str)
                    or not item["title"].strip()):
                raise CatalogError("Manual topic needs a valid id and title")
            topic_ids.append(item["id"])
        if len(set(topic_ids)) != len(topic_ids) or all_ids.intersection(topic_ids):
            raise CatalogError("Duplicate declared manual topic across application manuals")
        current = manual_sections(read_source(root, document["path"], 512 * 1024))
        if set(current) != set(topic_ids):
            raise CatalogError("Declared manual topics and marked sections differ")
        all_ids.update(topic_ids)
        sections.update(current)
    return sections


def load_catalog(root=ROOT):
    try:
        data = json.loads(read_source(root, CATALOG_PATH, 2 * 1024 * 1024),
                          object_pairs_hook=_pairs, parse_constant=_constant)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise CatalogError("Catalog is not valid bounded JSON") from exc
    if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
            or data.get("schema_version") != 1 or data.get("status") != "specification"
            or data.get("execution_connected") is not False):
        raise CatalogError("Catalog must explicitly identify disconnected specification version 1")
    sections = load_manuals(root, data.get("manual"))
    tools = data.get("tools")
    if not isinstance(tools, list) or not 1 <= len(tools) <= 256:
        raise CatalogError("Catalog must contain between 1 and 256 tools")
    names = set()
    fields = {"name", "category", "description", "execution_status", "required_capabilities",
              "required_grants", "mutates", "job", "manual_topic", "input_schema", "returns", "errors"}
    for tool in tools:
        if not isinstance(tool, dict) or fields - set(tool):
            raise CatalogError("Tool contract is missing required fields")
        name = tool["name"]
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in names:
            raise CatalogError("Invalid or duplicate tool name")
        names.add(name)
        for field in ("category", "description", "manual_topic"):
            if not isinstance(tool[field], str) or not tool[field].strip():
                raise CatalogError(name + "." + field + " must be nonempty text")
        if tool["execution_status"] != "contract_only" or type(tool["mutates"]) is not bool or type(tool["job"]) is not bool:
            raise CatalogError(name + " must have explicit contract-only status and Boolean behavior flags")
        for field in ("required_capabilities", "required_grants", "returns", "errors"):
            strings(tool[field], name + "." + field, allow_empty=field.startswith("required_"))
        schema_structure(tool["input_schema"], name + ".input_schema")
        if tool["input_schema"].get("type") != "object" or tool["input_schema"].get("additionalProperties") is not False:
            raise CatalogError(name + " input must be an object with additionalProperties false")
        topic = tool["manual_topic"]
        if topic not in sections:
            raise CatalogError(name + " references an undeclared manual topic")
        if not re.search(r"(?<![a-zA-Z0-9_])" + re.escape(name) + r"(?![a-zA-Z0-9_])", sections[topic]):
            raise CatalogError(name + " is not documented in its declared manual topic")
    return data, sections


def envelope(result=None, *, error=None):
    output = {"schema_version": 1, "status": "contract_only", "execution_connected": False,
              "specification_only": True, "note": NOTE, "ok": error is None}
    output["error" if error is not None else "result"] = error if error is not None else result
    return output


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise CatalogError(message)


def bounded_integer(minimum, maximum):
    def parse(value):
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise argparse.ArgumentTypeError("must be an integer") from exc
        if not minimum <= number <= maximum:
            raise argparse.ArgumentTypeError(f"must be between {minimum} and {maximum}")
        return number
    return parse


def parser():
    result = Parser(description=__doc__, add_help=False)
    result.add_argument("--help", "-h", action="store_true")
    commands = result.add_subparsers(dest="command", parser_class=Parser)
    listing = commands.add_parser("list", add_help=False, help="Search and page proposed tool summaries")
    listing.add_argument("--query", default="")
    listing.add_argument("--category")
    listing.add_argument("--limit", type=bounded_integer(1, 50), default=12)
    listing.add_argument("--offset", type=bounded_integer(0, 1_000_000), default=0)
    describe = commands.add_parser("describe", add_help=False, help="Read one contract or export its proposed function schema")
    describe.add_argument("name")
    describe.add_argument("--format", choices=("catalog", "openai"), default="catalog")
    manual = commands.add_parser("manual", add_help=False, help="Read one bounded manual topic")
    manual.add_argument("topic")
    manual.add_argument("--offset", type=bounded_integer(0, 1_000_000), default=0)
    manual.add_argument("--limit", type=bounded_integer(1, 12000), default=6000)
    commands.add_parser("validate", add_help=False, help="Check structural catalog/manual consistency")
    return result


def main(argv=None, *, root=ROOT):
    try:
        arguments_parser = parser()
        args = arguments_parser.parse_args(argv)
        if args.help or args.command is None:
            output = envelope({"usage": arguments_parser.format_help()})
        else:
            data, sections = load_catalog(root)
            if args.command == "list":
                if len(args.query) > 256:
                    raise CatalogError("Search query exceeds 256 characters")
                tokens = args.query.casefold().split()
                matches = []
                for tool in data["tools"]:
                    text = " ".join((tool["name"], tool["category"], tool["description"])).casefold()
                    if (args.category is None or args.category == tool["category"]) and all(token in text for token in tokens):
                        matches.append({key: tool[key] for key in ("name", "category", "description", "manual_topic", "execution_status", "mutates", "job")})
                end = args.offset + args.limit
                output = envelope({"items": matches[args.offset:end], "total_matches": len(matches),
                                   "offset": args.offset, "limit": args.limit,
                                   "next_offset": end if end < len(matches) else None})
            elif args.command == "describe":
                tool = next((item for item in data["tools"] if item["name"] == args.name), None)
                if tool is None:
                    raise CatalogError("Unknown proposed tool name")
                if args.format == "openai":
                    output = envelope({"format": "openai", "advertisement": "not_live",
                                       "definition": {"type": "function", "function": {
                                           "name": tool["name"], "description": tool["description"],
                                           "parameters": tool["input_schema"]}}})
                else:
                    output = envelope({"format": "catalog", "tool": tool})
            elif args.command == "manual":
                if args.topic not in sections:
                    raise CatalogError("Unknown manual topic; consult the declared catalog topics")
                body = sections[args.topic]
                end = args.offset + args.limit
                source_path = next(document["path"] for document in declared_manuals(data["manual"])
                                   if any(topic["id"] == args.topic for topic in document["topics"]))
                output = envelope({"topic": args.topic, "source_path": source_path, "text": body[args.offset:end],
                                   "offset": args.offset, "limit": args.limit,
                                   "total_characters": len(body), "next_offset": end if end < len(body) else None})
            else:
                output = envelope({"valid": True, "tools": len(data["tools"]), "manual_topics": len(sections),
                                   "manual_sources": len(declared_manuals(data["manual"])),
                                   "complete_json_schema_validation": False,
                                   "validation_scope": "Bounded JSON, unique names, required fields, inline schema structure, fixed safe source paths, and matching manual topics/tool-name coverage only."})
        print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (CatalogError, OSError, RecursionError) as exc:
        print(json.dumps(envelope(error={"code": "INVALID_SPECIFICATION_OR_ARGUMENT", "message": str(exc)}), indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
