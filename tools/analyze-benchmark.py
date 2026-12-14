#!/usr/bin/env python3
"""Summarize bounded benchmark JSON/JSONL/ZIP input without copying prompt text or audio."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat
import statistics
import sys
import zipfile

MAX_JSON = 8 * 1024 * 1024
MAX_TOTAL_JSON = 32 * 1024 * 1024
MAX_ARCHIVE = 256 * 1024 * 1024
MAX_MEMBERS = 2000
RATING_FIELDS = ("naturalness_1_to_5", "direction_following_1_to_5", "voice_consistency_1_to_5")
COMPLETED = {"completed", "completed_before_disconnect", "ok", "success"}
CANCELLED = {"client_disconnected", "cancelled", "canceled", "aborted"}


class InputError(ValueError):
    pass


def safe_name(name):
    if not isinstance(name, str) or "\\" in name or "\x00" in name or re.match(r"^[A-Za-z]:", name):
        raise InputError("Unsafe archive member name")
    p = PurePosixPath(name)
    if p.is_absolute() or any(part in {"", ".", ".."} for part in name.rstrip("/").split("/")):
        raise InputError("Unsafe archive member path")
    return str(p)


def read_regular(path, maximum=MAX_JSON):
    import os
    if path.is_symlink():
        raise InputError("Input symlinks are not read")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > maximum:
            raise InputError("Input is not a regular file within the size limit")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(maximum + 1)
        if len(data) > maximum:
            raise InputError("Input exceeded the size limit")
        return data
    finally:
        os.close(fd)


def parse_documents(body, name):
    try:
        if name.lower().endswith(".jsonl"):
            documents = [json.loads(line) for line in body.decode("utf-8").splitlines() if line.strip()]
            if len(documents) > 10000:
                raise InputError("Too many JSONL records")
            return documents
        return [json.loads(body)]
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise InputError("A selected JSON document is invalid") from exc


def load_input(path):
    path = Path(path)
    selected, warnings = {}, []
    if path.is_symlink():
        raise InputError("Input symlinks are not read")
    if path.is_dir():
        paths = []
        for scanned, entry in enumerate(path.rglob("*")):
            if scanned > 8000:
                raise InputError("Input directory is too large; select a dedicated report directory")
            if entry.is_symlink():
                raise InputError("Input directory contains a symlink; use a dedicated report directory")
            if entry.is_file() and entry.suffix.lower() in {".json", ".jsonl"}:
                paths.append(entry)
            if len(paths) > MAX_MEMBERS:
                raise InputError("Too many JSON files")
        for entry in sorted(paths):
            selected[str(entry.relative_to(path))] = read_regular(entry)
            if sum(map(len, selected.values())) > MAX_TOTAL_JSON:
                raise InputError("Selected JSON exceeds the total size limit")
    elif path.suffix.lower() == ".zip":
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ARCHIVE:
            raise InputError("Archive exceeds the compressed size limit")
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > MAX_MEMBERS:
                raise InputError("Archive contains too many entries")
            names, total = set(), 0
            for item in members:
                name = safe_name(item.orig_filename)
                folded = name.casefold()
                if folded in names:
                    raise InputError("Archive has duplicate or ambiguous member names")
                names.add(folded)
                filetype = stat.S_IFMT(item.external_attr >> 16)
                if filetype not in (0, stat.S_IFREG, stat.S_IFDIR) or item.flag_bits & 1:
                    raise InputError("Archive contains a symlink, special file or encrypted member")
                if item.file_size < 0 or item.compress_size < 0:
                    raise InputError("Invalid archive size metadata")
                total += item.file_size
                if total > MAX_ARCHIVE:
                    raise InputError("Archive exceeds the uncompressed size limit")
                if item.is_dir() or not name.lower().endswith((".json", ".jsonl")):
                    continue
                if item.file_size > MAX_JSON or (item.file_size > 1024 * 1024 and item.file_size > 200 * max(item.compress_size, 1)):
                    raise InputError("JSON member exceeds a size or compression-ratio limit")
                with archive.open(item) as stream:
                    body = stream.read(MAX_JSON + 1)
                if len(body) > MAX_JSON or len(body) != item.file_size:
                    raise InputError("JSON member was oversized or incomplete")
                selected[name] = body
                if sum(map(len, selected.values())) > MAX_TOTAL_JSON:
                    raise InputError("Selected JSON exceeds the total size limit")
    else:
        selected[path.name] = read_regular(path)
    documents = []
    for name, body in selected.items():
        for index, value in enumerate(parse_documents(body, name)):
            documents.append((name, index, value))
    # Verify hashes for selected JSON only. Audio is deliberately never decompressed or analyzed here.
    hashes_checked = 0
    for name, _, value in documents:
        if name.rsplit("/", 1)[-1] != "bundle-manifest.json" or not isinstance(value, dict):
            continue
        entries = value.get("files", [])
        if not isinstance(entries, list):
            warnings.append("unrecognized_bundle_manifest")
            continue
        parent = str(PurePosixPath(name).parent)
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                continue
            target = safe_name(entry["path"])
            candidate = str(PurePosixPath(parent) / target) if parent != "." else target
            if not candidate.lower().endswith((".json", ".jsonl")):
                continue
            if candidate not in selected:
                warnings.append("manifest_lists_missing_json")
                continue
            expected = entry.get("sha256")
            if not isinstance(expected, str) or hashlib.sha256(selected[candidate]).hexdigest() != expected:
                raise InputError("Selected JSON does not match its bundle checksum")
            hashes_checked += 1
    return documents, {"json_files_read": len(selected), "selected_json_bytes": sum(map(len, selected.values())),
                       "selected_json_hashes_verified": hashes_checked,
                       "audio_read": False, "archives_extracted": False, "warnings": sorted(set(warnings))}


def number(value, minimum=0, maximum=10_000_000):
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        return None
    return float(value)


def first_numeric(row, names, minimum=0, maximum=10_000_000):
    for name in names:
        if name in row:
            return number(row[name], minimum, maximum), name
    return None, None


def normalize(row, fallback_label):
    if not isinstance(row, dict):
        return None
    ttfa, ttfa_source = first_numeric(row, ("time_to_first_pcm_ms", "first_pcm_ms", "first_audio_ms"))
    elapsed, elapsed_source = first_numeric(row, ("total_request_seconds", "generation_seconds", "transport_seconds"), maximum=86400)
    audio, _ = first_numeric(row, ("audio_seconds",), minimum=0.000001, maximum=86400)
    rtf, _ = first_numeric(row, ("rtf", "transport_rtf"), maximum=10000)
    if all(value is None for value in (ttfa, elapsed, audio, rtf)):
        return None
    label = row.get("label", fallback_label)
    if not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", label):
        label = "unrecognized_label"
    raw_status = row.get("status", "completed" if row.get("event") == "tts_transport_complete" else "unknown")
    status = raw_status if isinstance(raw_status, str) and raw_status in COMPLETED | CANCELLED | {"failed", "unknown", "error"} else "unknown"
    explicit_complete = row.get("complete")
    complete = status in COMPLETED and explicit_complete is not False
    if explicit_complete is True and status == "unknown":
        complete = True
        status = "completed"
    if complete and rtf is None and elapsed is not None and audio is not None:
        rtf = elapsed / audio
    if not complete:
        rtf = None  # Cancelled/failed partial output does not establish complete-request throughput.
    ratings = row.get("human_ratings", {})
    if not isinstance(ratings, dict):
        ratings = {}
    result = {"label": label, "status": status, "complete": complete,
              "first_pcm_ms": ttfa, "first_audio_field": ttfa_source,
              "elapsed_seconds": elapsed, "elapsed_field": elapsed_source,
              "audio_seconds": audio, "rtf": rtf,
              "idle_seconds": number(row.get("idle_seconds"), maximum=86400),
              "largest_inter_chunk_gap_ms": number(row.get("largest_inter_chunk_gap_ms")),
              "human_ratings": {name: number(ratings.get(name), 1, 5) for name in RATING_FIELDS}}
    memory = row.get("gpu_memory", {})
    for pool in ("vram", "gtt"):
        samples = memory.get(f"mem_info_{pool}_used") if isinstance(memory, dict) else None
        peak = samples.get("peak_observed_bytes") if isinstance(samples, dict) else None
        result[f"whole_gpu_peak_{pool}_bytes"] = number(peak, maximum=1024 ** 5)
    return result


def descriptive(values):
    values = [x for x in values if x is not None]
    if not values:
        return {"n": 0, "min": None, "median": None, "mean": None, "max": None}
    return {"n": len(values), "min": min(values), "median": statistics.median(values),
            "mean": statistics.fmean(values), "max": max(values)}


def stats(rows):
    return {"requests": len(rows), "first_pcm_ms": descriptive([row["first_pcm_ms"] for row in rows]),
            "rtf": descriptive([row["rtf"] for row in rows]),
            "largest_inter_chunk_gap_ms": descriptive([row["largest_inter_chunk_gap_ms"] for row in rows])}


def analyze(documents, input_info):
    rows, identities, duplicates, conflicts = [], {}, 0, 0
    for name, document_index, value in documents:
        if isinstance(value, dict) and isinstance(value.get("results"), list):
            candidates = value["results"]
        elif isinstance(value, list):
            candidates = value
        else:
            candidates = [value]
        if len(candidates) > 10000:
            raise InputError("Too many benchmark records")
        for index, candidate in enumerate(candidates):
            row = normalize(candidate, f"record_{document_index:04d}_{index:04d}")
            if row is None:
                continue
            timestamp = candidate.get("started_utc", candidate.get("utc"))
            identity = None
            if isinstance(timestamp, str) and len(timestamp) <= 80:
                identity = (str(PurePosixPath(name).parent), timestamp, row["label"])
            elif isinstance(candidate.get("generation_id"), str):
                identity = (str(PurePosixPath(name).parent), candidate["generation_id"], row["label"])
            if identity in identities:
                if rows[identities[identity]] == row:
                    duplicates += 1
                    continue
                conflicts += 1
                row["evidence_conflict"] = True
                rows[identities[identity]]["evidence_conflict"] = True
            elif identity is not None:
                identities[identity] = len(rows)
            rows.append(row)
            if len(rows) > 10000:
                raise InputError("Too many combined benchmark records")
    completed = [row for row in rows if row["complete"] and not row.get("evidence_conflict")]
    warm = [row for row in completed if re.match(r"^warm(?:_|$)", row["label"])]
    first = [row for row in completed if row["label"] == "first_request"]
    other = [row for row in completed if row not in warm and row not in first]
    unknown = [row for row in rows if row["status"] == "unknown"]
    missing = []
    if not completed:
        missing.append("completed_tts_request")
    if not warm:
        missing.append("explicitly_labelled_warm_requests")
    if not any(any(row["human_ratings"].values()) for row in rows):
        missing.append("human_listening_ratings")
    missing.extend(["browser_playback_validation", "end_to_end_audible_latency", "measured_backend_compute_stop_latency"])
    if input_info["warnings"]:
        missing.append("complete_bundle_manifest")
    if conflicts:
        missing.append("consistent_duplicate_evidence")
    return {"schema_version": 1, "tool_version": "0.1.0", "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "input": input_info, "privacy": {"prompt_text_included": False, "raw_notes_included": False, "audio_read": False},
            "counts": {"unique_records": len(rows), "completed": len(completed),
                       "cancelled": sum(row["status"] in CANCELLED for row in rows),
                       "failed": sum(row["status"] in {"failed", "error"} for row in rows),
                       "completion_unspecified": len(unknown), "duplicate_records_removed": duplicates, "conflicting_records": conflicts},
            "groups": {"first_requests": stats(first), "explicitly_labelled_warm": stats(warm),
                       "other_completed": stats(other), "completion_unspecified": stats(unknown)},
            "first_observed_record": rows[0] if rows else None,
            "human_ratings": {key: descriptive([row["human_ratings"][key] for row in rows]) for key in RATING_FIELDS},
            "records": rows,
            "completeness": {"acceptance_status": "NOT_EVALUATED", "benchmark_metrics_present": bool(rows), "missing_evidence": missing},
            "interpretation": [
                "First-request labels do not prove a cold model; a fresh-process/startup record is needed for that claim.",
                "Only explicitly labelled warm requests enter the warm group. Idle-series rows without completion status remain completion-unspecified.",
                "Descriptive min/median/mean/max summarize these samples only; no population percentiles, confidence interval or automatic performance winner is inferred.",
                "First PCM/body arrival is not audible onset. The generic first_audio_ms field retains its source name because its measurement method may be unspecified.",
                "RTF is reported only for completed, consistent requests. Low mean RTF does not rule out playback gaps or poor delivery quality.",
                "Whole-GPU memory observations include other processes. A successful client disconnect does not establish instantaneous backend compute cancellation.",
                "No automated metric supplies missing human listening ratings or a full conversation acceptance result."
            ]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="A JSON/JSONL file, dedicated JSON report directory, or ZIP")
    parser.add_argument("--output", type=Path, help="Write a new JSON summary; refuses to overwrite an existing file")
    args = parser.parse_args(argv)
    try:
        documents, info = load_input(args.input)
        result = analyze(documents, info)
        text = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8") as stream:
                stream.write(text)
            print(json.dumps({"report": str(args.output), "counts": result["counts"], "acceptance_status": "NOT_EVALUATED"}))
        else:
            print(text, end="")
        return 0 if result["counts"]["completed"] else 2
    except (OSError, ValueError, zipfile.BadZipFile, RecursionError) as exc:
        print(json.dumps({"status": "input_refused", "error_type": type(exc).__name__, "reason": str(exc)[:200]}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
