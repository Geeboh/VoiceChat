"""Bounded, evidence-only model qualification declarations and private run summaries."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from contextlib import ExitStack
from .platform_storage import (private_mkdir, WINDOWS, open_regular_fd, private_mode, private_directory_scope,
                               replace_file, plain_path)
import re
import stat
import tempfile

MAX_LEDGER_BYTES = 2 * 1024 * 1024
MAX_RUNS = 256
MAX_CASES = 1000
MAX_TEXT_BYTES = 1024 * 1024
MAX_PRIVATE_RESULTS_BYTES = 4 * 1024 * 1024
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
IDENTITY_FIELDS = (
    "checkpoint", "checkpoint_sha256", "quantization", "tokenizer", "template_sha256",
    "system_prompt_sha256", "runtime", "middleware_sha256", "role",
)
SERVING_IDENTITY_FIELDS = tuple(field for field in IDENTITY_FIELDS
                                if field not in {"system_prompt_sha256", "role"})
ROLES = {"conversation", "delivery"}


class QualificationError(ValueError):
    pass


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

REQUEST_BINDING_DEFAULTS = {
    "base_url": "", "model": "", "api_key_env": "", "timeout_seconds": 120,
    "max_tokens": 1024, "reasoning_effort": "", "json_response_format": False,
    "strict_json_schema": False, "framed_segments": False, "read_only_voice_tools": False,
}


def request_binding_sha256(settings: dict) -> str:
    """Hash the exact local chat endpoint and request-shaping configuration."""
    binding = {key: settings.get(key, default) for key, default in REQUEST_BINDING_DEFAULTS.items()}
    binding.update({"path": "/chat/completions", "stream": False})
    encoded = json.dumps(binding, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_text(encoded)


def effective_middleware_sha256(serving_middleware_sha256: str, request_sha256: str) -> str:
    if not DIGEST.fullmatch(serving_middleware_sha256) or not DIGEST.fullmatch(request_sha256):
        raise QualificationError("Middleware and request bindings must be SHA-256 digests")
    value = {"serving_middleware_sha256": serving_middleware_sha256,
             "request_binding_sha256": request_sha256}
    return sha256_text(json.dumps(value, sort_keys=True, separators=(",", ":")))


def validate_identity(identity: dict) -> dict:
    if not isinstance(identity, dict) or set(identity) != set(IDENTITY_FIELDS):
        raise QualificationError("Identity must specify every qualification field")
    clean = {}
    for key in IDENTITY_FIELDS:
        value = identity[key]
        if not isinstance(value, str) or not value.strip() or len(value) > 256 or any(ord(c) < 32 for c in value):
            raise QualificationError(f"Invalid identity field: {key}")
        clean[key] = value.strip()
    for key in ("checkpoint_sha256", "template_sha256", "system_prompt_sha256", "middleware_sha256"):
        if not DIGEST.fullmatch(clean[key]):
            raise QualificationError(f"{key} must be a lowercase SHA-256 digest")
    return clean


def declaration_status(declaration: dict | None, current_identity: dict, evidence: list) -> dict:
    """Report only whether owner-recorded evidence matches this exact deployment."""
    current = validate_identity(current_identity)
    if not declaration:
        return {"status": "missing", "matched": False, "owner_judgment": None, "limitations": []}
    if not isinstance(declaration, dict) or declaration.get("identity") != current:
        return {"status": "old", "matched": False, "owner_judgment": None, "limitations": []}
    judgment = declaration.get("owner_judgment")
    limitations = declaration.get("limitations")
    if (not isinstance(judgment, str) or judgment not in {"qualified", "not_qualified", "inconclusive"} or
            not isinstance(limitations, list) or len(limitations) > 32 or
            any(not isinstance(item, str) or len(item) > 256 for item in limitations)):
        return {"status": "missing", "matched": False, "owner_judgment": None, "limitations": []}
    run = next((item for item in evidence if isinstance(item, dict) and
                item.get("identity") == current and item.get("run_id") == declaration.get("run_id")), None) \
        if isinstance(evidence, list) else None
    if (run is None or run.get("owner_judgment") != declaration["owner_judgment"] or
            run.get("limitations") != declaration.get("limitations")):
        return {"status": "missing", "matched": False, "owner_judgment": None, "limitations": []}
    return {"status": "matched", "matched": True,
            "owner_judgment": declaration["owner_judgment"],
            "limitations": declaration.get("limitations", [])[:32]}


def _read_limited(fd: int, limit: int) -> bytes:
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise QualificationError("Qualification input is not a regular file")
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise QualificationError("Qualification file exceeds size limit")
    return raw


def read_bounded_file(path: str | Path, limit: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    try:
        fd = open_regular_fd(path) if WINDOWS else os.open(path, flags)
    except OSError as exc:
        raise QualificationError("Qualification input could not be safely opened") from exc
    try:
        return _read_limited(fd, limit)
    except OSError as exc:
        raise QualificationError("Qualification input could not be safely read") from exc


def _read_ledger(path: Path) -> dict:
    try:
        fd = (open_regular_fd(path, private=True) if WINDOWS else
              os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) |
                      getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)))
    except FileNotFoundError:
        return {"version": 1, "runs": []}
    except OSError as exc:
        raise QualificationError("Qualification ledger could not be safely opened") from exc
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or (not WINDOWS and (info.st_uid != os.geteuid() or info.st_mode & 0o077)):
        os.close(fd)
        raise QualificationError("Qualification ledger is not owner-only")
    try:
        raw = _read_limited(fd, MAX_LEDGER_BYTES)
    except QualificationError:
        raise
    except OSError as exc:
        raise QualificationError("Qualification ledger could not be safely read") from exc
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise QualificationError("Qualification ledger is invalid JSON") from exc
    if (not isinstance(data, dict) or set(data) != {"version", "runs"} or type(data.get("version")) is not int or
            data["version"] != 1 or not isinstance(data.get("runs"), list) or
            len(data["runs"]) > MAX_RUNS or any(not isinstance(run, dict) for run in data["runs"])):
        raise QualificationError("Unsupported qualification ledger")
    return data


def _private_json_at(directory_fd: int, name: str, limit: int):
    try:
        fd = (open_regular_fd(directory_fd / name, private=True) if WINDOWS else
              os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) |
                      getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0),
                      dir_fd=directory_fd))
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or (not WINDOWS and (info.st_uid != os.geteuid() or info.st_mode & 0o077))):
            os.close(fd)
            return None
        raw = _read_limited(fd, limit)
    except (OSError, QualificationError):
        return None
    try:
        return json.loads(raw)
    except (ValueError, UnicodeError):
        return None


def _owner_directory(path: str | Path, *, dir_fd: int | None = None):
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    fd = os.open(path, flags, **({"dir_fd": dir_fd} if dir_fd is not None else {}))
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        os.close(fd)
        raise QualificationError("Qualification directory is not owner-controlled")
    return fd


def public_deployment_status(state_dir: str | Path, configured_model: str | None,
                             role_prompts: dict, serving_identity: dict | None) -> dict:
    """Project statuses from owner-only descriptors and bounded private evidence.

    serving_identity is the known inventory identity without role or prompt hash.
    role_prompts maps each role to its exact configured system prompt text.
    """
    missing = {"status": "missing", "matched": False, "owner_judgment": None, "limitations": []}
    if not isinstance(role_prompts, dict):
        return {}
    if (not isinstance(configured_model, str) or not configured_model or
            not isinstance(serving_identity, dict) or set(serving_identity) != set(SERVING_IDENTITY_FIELDS)):
        return {role: dict(missing) for role in role_prompts}
    try:
        serving = validate_identity({**serving_identity, "system_prompt_sha256": "0" * 64,
                                     "role": "conversation"})
    except QualificationError:
        return {role: dict(missing) for role in role_prompts}
    stack = ExitStack()
    try:
        if WINDOWS:
            state = plain_path(state_dir)
            stack.enter_context(private_directory_scope(state))
            qualification_fd = stack.enter_context(private_directory_scope(state / "model-qualification"))
        else:
            state_fd = _owner_directory(state_dir)
            stack.callback(os.close, state_fd)
            qualification_fd = _owner_directory("model-qualification", dir_fd=state_fd)
            stack.callback(os.close, qualification_fd)
    except (OSError, QualificationError, TypeError):
        stack.close()
        return {role: dict(missing) for role in role_prompts}
    try:
        ledger = _private_json_at(qualification_fd, "ledger.json", MAX_LEDGER_BYTES)
        if (not isinstance(ledger, dict) or set(ledger) != {"version", "runs"} or
                type(ledger.get("version")) is not int or ledger["version"] != 1 or
                not isinstance(ledger.get("runs"), list) or len(ledger["runs"]) > MAX_RUNS or
                any(not isinstance(run, dict) for run in ledger["runs"])):
            ledger = {"runs": []}
        reports = {}
        for role, prompt in role_prompts.items():
            if (role not in ROLES or not isinstance(prompt, str) or
                    configured_model != serving["checkpoint"]):
                reports[role] = dict(missing)
                continue
            try:
                prompt_hash = sha256_text(prompt)
            except UnicodeEncodeError:
                reports[role] = dict(missing)
                continue
            current = dict(serving, role=role, system_prompt_sha256=prompt_hash)
            descriptor = _private_json_at(qualification_fd, f"{role}.json", MAX_TEXT_BYTES)
            if (not isinstance(descriptor, dict) or set(descriptor) !=
                    {"identity", "run_id", "owner_judgment", "limitations"}):
                reports[role] = dict(missing)
            else:
                reports[role] = declaration_status(descriptor, current, ledger["runs"])
        return reports
    finally:
        stack.close()


def configured_qualification(config: dict) -> dict:
    """Return safe per-role qualification for the application's current LLM config."""
    missing = {"status": "missing", "matched": False, "owner_judgment": None, "limitations": []}
    llm = config.get("llm") if isinstance(config, dict) else None
    llm = llm if isinstance(llm, dict) else {}
    roles = {role: dict(missing) for role in ("conversation", "delivery")}
    if llm.get("read_only_voice_tools"):
        roles["tool planning"] = dict(missing)
    if (llm.get("framed_segments") or llm.get("read_only_voice_tools") or
            not llm.get("base_url") or not llm.get("model") or not isinstance(config, dict)):
        return {"summary": "not assessed", "roles": roles}
    serving_identity = llm.get("serving_identity")
    if not isinstance(serving_identity, dict) or set(serving_identity) != set(SERVING_IDENTITY_FIELDS):
        return {"summary": "not assessed", "roles": roles}
    try:
        current_serving = dict(
            serving_identity,
            middleware_sha256=effective_middleware_sha256(
                serving_identity["middleware_sha256"], request_binding_sha256(llm)
            ),
        )
    except (KeyError, QualificationError, TypeError):
        return {"summary": "not assessed", "roles": roles}
    from .backends import DIRECTOR_PROMPT
    prompts = {role: DIRECTOR_PROMPT for role in ("conversation", "delivery")}
    roles = public_deployment_status(config.get("state_dir"), llm.get("model"), prompts, current_serving)
    judgments = [item["owner_judgment"] for item in roles.values()]
    if not judgments or any(item["status"] != "matched" for item in roles.values()):
        summary = "not assessed"
    elif all(judgment == "qualified" for judgment in judgments):
        summary = "qualified"
    elif "not_qualified" in judgments:
        summary = "not qualified"
    elif all(judgment == "inconclusive" for judgment in judgments):
        summary = "inconclusive"
    else:
        summary = "not assessed"
    return {"summary": summary, "roles": roles}


def _store_run(path: str | Path, run: dict, *, owner_reviewed: bool) -> dict:
    path = Path(path)
    if not isinstance(run, dict) or set(run) != {"run_id", "identity", "counts", "owner_judgment", "limitations"}:
        raise QualificationError("Run summary has unexpected fields")
    identity = validate_identity(run["identity"])
    counts = run["counts"]
    if (not isinstance(counts, dict) or set(counts) != {"cases", "structured_output_failures", "request_failures", "timeouts"} or
            any(type(v) is not int or v < 0 or v > MAX_CASES for v in counts.values()) or
            counts["cases"] > MAX_CASES or
            counts["structured_output_failures"] + counts["request_failures"] + counts["timeouts"] > counts["cases"]):
        raise QualificationError("Invalid bounded run counts")
    owner_judgment = run["owner_judgment"]
    allowed_judgments = {"pending", "qualified", "not_qualified", "inconclusive"}
    if (not isinstance(owner_judgment, str) or
            owner_judgment not in (allowed_judgments if owner_reviewed else {"pending"})):
        raise QualificationError("Run evidence cannot attest an owner judgment")
    limitations = run["limitations"]
    if not isinstance(limitations, list) or len(limitations) > 32 or any(not isinstance(x, str) or len(x) > 256 for x in limitations):
        raise QualificationError("Invalid limitations")
    if not isinstance(run["run_id"], str) or not run["run_id"] or len(run["run_id"]) > 80:
        raise QualificationError("Run ID is required")
    clean = {"run_id": run["run_id"], "identity": identity, "counts": counts,
             "owner_judgment": owner_judgment, "limitations": limitations}
    ledger = _read_ledger(path)
    runs = [item for item in ledger["runs"] if item.get("run_id") != clean["run_id"]]
    ledger["runs"] = (runs + [clean])[-MAX_RUNS:]
    encoded = (json.dumps(ledger, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
    if len(encoded) > MAX_LEDGER_BYTES:
        raise QualificationError("Qualification ledger exceeds size limit")
    private_mkdir(path.parent, parents=True, exist_ok=True)
    if WINDOWS:
        with private_directory_scope(path.parent):
            pass
    else:
        parent_fd = _owner_directory(path.parent)
        os.close(parent_fd)
    fd, temporary = tempfile.mkstemp(prefix=".qualification-", dir=path.parent)
    try:
        private_mode(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        replace_file(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return clean


def append_run(path: str | Path, run: dict) -> dict:
    """Store aggregate-only, unreviewed evidence."""
    return _store_run(path, run, owner_reviewed=False)


def record_owner_judgment(path: str | Path, run_id: str, judgment: str, limitations: list | None = None) -> dict:
    """Attach an explicit owner judgment to an existing private run."""
    if (not isinstance(run_id, str) or not run_id or not isinstance(judgment, str) or
            judgment not in {"qualified", "not_qualified", "inconclusive"}):
        raise QualificationError("A run ID and explicit owner judgment are required")
    ledger = _read_ledger(Path(path))
    run = next((item for item in ledger["runs"] if item.get("run_id") == run_id), None)
    if run is None:
        raise QualificationError("Qualification run not found")
    reviewed = dict(run, owner_judgment=judgment,
                    limitations=run["limitations"] if limitations is None else limitations)
    return _store_run(path, reviewed, owner_reviewed=True)


def write_role_descriptor(ledger_path: str | Path, reviewed: dict) -> Path:
    if (not isinstance(reviewed, dict) or reviewed.get("owner_judgment") not in
            {"qualified", "not_qualified", "inconclusive"}):
        raise QualificationError("A reviewed run is required to create a role descriptor")
    clean = {"identity": validate_identity(reviewed.get("identity")),
             "run_id": reviewed.get("run_id"), "owner_judgment": reviewed["owner_judgment"],
             "limitations": reviewed.get("limitations")}
    if (not isinstance(clean["run_id"], str) or not clean["run_id"] or
            not isinstance(clean["limitations"], list) or len(clean["limitations"]) > 32 or
            any(not isinstance(item, str) or len(item) > 256 for item in clean["limitations"])):
        raise QualificationError("Invalid reviewed run descriptor")
    descriptor = Path(ledger_path).parent / f"{clean['identity']['role']}.json"
    private_mkdir(descriptor.parent, parents=True, exist_ok=True)
    scope = ExitStack()
    try:
        if WINDOWS:
            scope.enter_context(private_directory_scope(descriptor.parent))
        else:
            directory_fd = _owner_directory(descriptor.parent)
            scope.callback(os.close, directory_fd)
        encoded = (json.dumps(clean, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
        fd, temporary = tempfile.mkstemp(prefix=".qualification-", dir=descriptor.parent)
        try:
            private_mode(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            replace_file(temporary, descriptor)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    finally:
        scope.close()
    return descriptor


def load_ledger(path: str | Path) -> dict:
    """Read the bounded private ledger for server-side status projection."""
    return _read_ledger(Path(path))


def public_status(identity: dict, declaration: dict | None, ledger: dict) -> dict:
    """Safe runtime projection; never return paths, prompts, or model output."""
    return declaration_status(declaration, identity, ledger.get("runs", []))

