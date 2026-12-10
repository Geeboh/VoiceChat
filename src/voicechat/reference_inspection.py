"""Measured, read-only checks for one explicitly selected reference asset."""
from __future__ import annotations

import math
import re
import subprocess

from .assets import AssetError, Assets, probe


MAX_INSPECTION_SECONDS = 600
MAX_CHECK_SECONDS = 120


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
