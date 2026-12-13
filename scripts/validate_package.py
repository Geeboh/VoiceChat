#!/usr/bin/env python3
"""Offline source validation; optional mocked/fixture tests, never host setup."""
from __future__ import annotations
import argparse
import ast
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
import urllib.parse

from package import ROOT, PackageError, check_manifest, source_files


def no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def read_json(path):
    def reject(value):
        raise ValueError(f"Non-standard JSON constant: {value}")
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=no_duplicate_keys, parse_constant=reject)


def headings(text):
    found, counts = set(), {}
    for line in text.splitlines():
        match = re.match(r"^#{1,6}\s+(.+?)\s*#*\s*$", line)
        if not match:
            continue
        title = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", match[1])
        title = re.sub(r"<[^>]+>", "", html.unescape(title)).lower()
        slug = re.sub(r"[^\w -]", "", title).replace(" ", "-")
        duplicate = counts.get(slug, 0)
        counts[slug] = duplicate + 1
        found.add(slug if not duplicate else f"{slug}-{duplicate}")
    found.update(re.findall(r'\bid=["\']([^"\']+)["\']', text))
    return found


def local_target(root, source, uri):
    parts = urllib.parse.urlsplit(uri)
    if parts.scheme or parts.netloc:
        return None, None
    relative = urllib.parse.unquote(parts.path)
    target = (root / relative.lstrip("/")) if relative.startswith("/") else (source.parent / relative if relative else source)
    target = target.resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError(f"Reference escapes source tree: {uri}")
    if not target.exists():
        raise ValueError(f"Missing local reference: {uri}")
    return target, urllib.parse.unquote(parts.fragment)


def validate_markdown(root, path):
    text = re.sub(r"^```[^\n]*\n.*?^```\s*$", "", path.read_text(), flags=re.M | re.S)
    for match in re.finditer(r"!?\[[^\]]*\]\(([^\s)]+)(?:\s+\"[^\"]*\")?\)", text):
        uri = match[1].strip("<>")
        target, fragment = local_target(root, path, uri)
        if target is None or not fragment:
            continue
        if target.suffix == ".md" and fragment not in headings(target.read_text()):
            raise ValueError(f"Missing Markdown heading: {uri}")
        if target.suffix != ".md" and re.fullmatch(r"L[0-9]+(?:-L[0-9]+)?", fragment):
            last = int(fragment.rsplit("L", 1)[1])
            if last > len(target.read_text().splitlines()):
                raise ValueError(f"Line link exceeds file length: {uri}")


def resolve_pointer(value, fragment):
    if not fragment:
        return value
    if not fragment.startswith("/"):
        def matches(item):
            if isinstance(item, dict):
                return item.get("$anchor") == fragment or any(matches(x) for x in item.values())
            return isinstance(item, list) and any(matches(x) for x in item)
        if not matches(value):
            raise ValueError(f"Missing JSON schema anchor: {fragment}")
        return value
    for token in fragment[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        try:
            value = value[int(token)] if isinstance(value, list) else value[token]
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise ValueError(f"Missing JSON pointer: #{fragment}") from error
    return value


def validate_json_references(root, path, value):
    if isinstance(value, dict):
        if "$schema" in value and not isinstance(value["$schema"], str):
            raise ValueError("$schema must be a URI string")
        if "$ref" in value:
            if not isinstance(value["$ref"], str):
                raise ValueError("$ref must be a URI string")
            target, fragment = local_target(root, path, value["$ref"])
            if target is not None:
                resolve_pointer(read_json(target), fragment)
        for child in value.values():
            validate_json_references(root, path, child)
    elif isinstance(value, list):
        for child in value:
            validate_json_references(root, path, child)


def validate(root=ROOT, *, tests=False, manifest=True):
    root = root.resolve()
    files = source_files(root)
    failures, counts = [], {"python_ast": 0, "bash_syntax": 0, "javascript_syntax": 0, "json": 0, "markdown_links": 0}
    node = shutil.which("node")
    for name in files:
        path = root / name
        try:
            if path.suffix == ".py":
                ast.parse(path.read_text(encoding="utf-8"), filename=name)
                counts["python_ast"] += 1
            elif path.suffix == ".sh":
                subprocess.run(["bash", "-n", str(path)], check=True, capture_output=True, text=True, timeout=30)
                counts["bash_syntax"] += 1
            elif path.suffix == ".js" and node:
                subprocess.run([node, "--check", str(path)], check=True, capture_output=True, text=True, timeout=30)
                counts["javascript_syntax"] += 1
            elif path.suffix == ".json":
                value = read_json(path)
                validate_json_references(root, path, value)
                counts["json"] += 1
            elif path.suffix == ".md":
                validate_markdown(root, path)
                counts["markdown_links"] += 1
        except (OSError, ValueError, SyntaxError, subprocess.SubprocessError) as error:
            detail = getattr(error, "stderr", None) or str(error)
            failures.append(f"{name}: {detail}")
    if manifest:
        try:
            counts["manifest_files"] = check_manifest(root)
        except PackageError as error:
            failures.append(str(error))
    if not node:
        counts["javascript_note"] = "node unavailable; JavaScript syntax check was skipped"
    if tests and not failures:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(root / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        result = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v"], cwd=root, env=env, timeout=900)
        counts["unittest_exit_code"] = result.returncode
        if result.returncode:
            failures.append("Unit/fixture tests failed")
    report = {"status": "passed" if not failures else "failed", "checks": counts, "failures": failures,
              "native_deployment_tested": False, "gpu_tested_here": False, "browser_acceptance_tested": False,
              "json_scope": "Syntax, duplicate keys, and local schema reference integrity; not a complete JSON Schema implementation"}
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-tests", action="store_true")
    parser.add_argument("--skip-manifest", action="store_true", help="Editing-only check before regenerating the final manifest")
    args = parser.parse_args(argv)
    try:
        report = validate(tests=args.run_tests, manifest=not args.skip_manifest)
        print(json.dumps(report, indent=2))
        return 0 if report["status"] == "passed" else 1
    except (OSError, ValueError, PackageError, subprocess.SubprocessError) as error:
        print(f"Validation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
