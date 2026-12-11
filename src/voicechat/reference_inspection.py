"""Measured reference inspection and consented, non-destructive trimming."""
from __future__ import annotations

import math
from pathlib import Path
import re
import subprocess
import tempfile

from .assets import AssetError, Assets, digest, probe


MAX_INSPECTION_SECONDS = 600
MAX_CHECK_SECONDS = 120
MAX_TRIM_BYTES = 128 * 1024 * 1024


def trim_reference(assets: Assets, *, reference_id: str, source_sha256: str,
                   start_sample: int, end_sample: int, consent: bool,
                   transcript: str = "") -> dict:
    """Create a new reference from an explicitly consented sample range."""
    if (consent is not True or not isinstance(reference_id, str) or
            not isinstance(source_sha256, str) or
            not re.fullmatch(r"[0-9a-f]{64}", source_sha256) or
            type(start_sample) is not int or type(end_sample) is not int or
            not isinstance(transcript, str) or len(transcript) > 8000):
        raise AssetError("Invalid reference trim request")

    with assets.lock:
        source = assets.read(reference_id)
        if source["kind"] != "reference" or source.get("consent_declared") is not True:
            raise AssetError("Reference trimming requires an authorized reference")
        if source["sha256"] != source_sha256:
            raise AssetError("The selected reference changed; refresh Library and try again")

        source_path = assets.directory(reference_id) / source["file"]
        if digest(source_path) != source_sha256:
            raise AssetError("The selected reference checksum changed; retain it for inspection")
        info = source["audio"]
        rate = info["sample_rate"]
        frame_count = round(info["duration_seconds"] * rate)
        if (not 0 <= start_sample < end_sample <= frame_count or
                end_sample - start_sample > assets.max_seconds * rate):
            raise AssetError("Trim samples must select a bounded range inside the reference")

        with tempfile.TemporaryDirectory(prefix="reference-trim-",
                                         dir=assets.area_directory("tmp")) as work:
            output = Path(work) / "trim.flac"
            command = [
                "ffmpeg", "-nostdin", "-v", "error", "-threads", "1",
                "-protocol_whitelist", "file,pipe", "-format_whitelist",
                "wav,flac,ogg,mp3,mov,aac,matroska,webm", "-i", str(source_path),
                "-map", "0:a:0", "-vn", "-sn", "-dn", "-map_metadata", "-1",
                "-af", f"atrim=start_sample={start_sample}:end_sample={end_sample},asetpts=PTS-STARTPTS",
                "-c:a", "flac", "-fs", str(MAX_TRIM_BYTES), "-f", "flac", "pipe:1",
            ]
            try:
                with output.open("xb") as stream:
                    result = subprocess.run(
                        command, stdin=subprocess.DEVNULL, stdout=stream,
                        stderr=subprocess.PIPE, timeout=90, check=False)
            except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
                raise AssetError("Reference trimming is unavailable") from exc
            if result.returncode or output.stat().st_size >= MAX_TRIM_BYTES:
                raise AssetError("Reference trim failed or exceeds the output limit")
            trimmed_info = probe(output, min(assets.max_seconds, MAX_INSPECTION_SECONDS))
            if (trimmed_info["sample_rate"] != rate or
                    trimmed_info["channels"] != info["channels"] or
                    round(trimmed_info["duration_seconds"] * rate) != end_sample - start_sample):
                raise AssetError("Decoded trim did not match the requested sample range")
            if digest(source_path) != source_sha256:
                raise AssetError("The selected reference changed during trimming")

            provenance = {
                "operation": "trim",
                "derived_from_id": reference_id,
                "derived_from_sha256": source_sha256,
                "start_sample": str(start_sample),
                "end_sample": str(end_sample),
                "consent": "same-owner explicit trim",
            }
            return assets.import_audio(
                output.read_bytes(), "trim.flac", kind="reference",
                title=(source["title"] + " (trim)")[:160], consent=True,
                provenance=provenance, transcript=transcript or None)

def inspect_reference(assets: Assets, reference_id: str) -> dict:
    """Inspect only an active reference in the app-owned asset store."""
    try:
        data = assets.read(reference_id)
        if data["kind"] != "reference":
            return unavailable("not_a_reference")
        if data.get("consent_declared") is not True:
            return unavailable("reference_use_not_authorized")
        directory = assets.directory(reference_id)
        path = directory / data["file"]
        measured = probe(path, min(assets.max_seconds, MAX_INSPECTION_SECONDS))
        duration = measured["duration_seconds"]
        if not math.isfinite(duration) or duration <= 0:
            return unavailable("duration_unavailable")
        checked_seconds = min(duration, MAX_CHECK_SECONDS)
        command = [
            "ffmpeg", "-nostdin", "-v", "info", "-threads", "1",
            "-protocol_whitelist", "file,pipe", "-format_whitelist",
            "wav,flac,ogg,mp3,mov,aac,matroska,webm", "-i", str(path),
            "-t", str(checked_seconds), "-vn", "-sn", "-dn",
            "-af", "silencedetect=noise=-50dB:d=0.5,astats=metadata=0:reset=0",
            "-f", "null", "-"]
        try:
            result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE, timeout=90, check=False)
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return unavailable("audio_analysis_unavailable")
        if result.returncode:
            return unavailable("audio_analysis_unavailable")
        log = result.stderr.decode("utf-8", "replace")
        silence_intervals = _silence_intervals(log, checked_seconds)
        peak_match = re.search(r"Peak level dB:\s*(-?inf|[-+]?\d+(?:\.\d+)?)", log)
        peak_dbfs = None if peak_match is None or peak_match.group(1) == "-inf" else float(peak_match.group(1))
        warnings = []
        if peak_dbfs is None:
            warnings.append("peak_level_unavailable")
        elif peak_dbfs >= -0.1:
            warnings.append("near_full_scale_peak")
        silent_seconds = min(checked_seconds, sum(end - start for start, end in silence_intervals))
        if silent_seconds >= min(1.0, checked_seconds * 0.1):
            warnings.append("extended_silence_detected")
        return {
            "status": "available",
            "measurements": {
                "duration_seconds": duration,
                "sample_rate_hz": measured["sample_rate"],
                "channels": measured["channels"],
                "codec": measured["codec"],
                "analysis_seconds": checked_seconds,
                "peak_dbfs": peak_dbfs,
                "silence_threshold_dbfs": -50,
                "silence_minimum_seconds": 0.5,
                "silence_seconds_detected": silent_seconds,
                "silence_intervals_checked": len(silence_intervals),
            },
            "warnings": warnings,
            "acceptance": {"quality": "not_assessed", "listening": "not_assessed", "identity": "not_assessed"},
            "transcript": {"status": "unavailable"},
            "cloning": {"enabled": False, "status": "unavailable"},
        }
    except (AssetError, OSError, ValueError, KeyError, TypeError):
        return unavailable("audio_inspection_unavailable")


def unavailable(reason: str) -> dict:
    return {"status": "unavailable", "reason": reason,
            "acceptance": {"quality": "not_assessed", "listening": "not_assessed", "identity": "not_assessed"},
            "cloning": {"enabled": False, "status": "unavailable"}}


def _silence_intervals(log: str, duration: float) -> list[tuple[float, float]]:
    starts = [float(value) for value in re.findall(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)", log)]
    ends = [float(value) for value in re.findall(r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)", log)]
    intervals = []
    start_index = end_index = 0
    while start_index < len(starts):
        start = min(max(0.0, starts[start_index]), duration)
        if end_index < len(ends) and ends[end_index] >= starts[start_index]:
            end = min(max(start, ends[end_index]), duration)
            end_index += 1
        else:
            end = duration
        if end > start:
            intervals.append((start, end))
        start_index += 1
    return intervals
