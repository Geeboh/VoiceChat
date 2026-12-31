"""Bounded, resumable long-form synthesis over the configured local TTS backend."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from .platform_storage import private_mkdir, WINDOWS, linked, plain_path, private_directory, replace_file
import re
import shutil
import threading
import time
import uuid
import wave

from .assets import AssetError, digest, open_regular
from .backends import BackendError, Cancelled, RequestToken, speech

SCHEMA_VERSION = 1
MAX_TEXT = 16_000
MAX_SEGMENTS = 32
MAX_SEGMENT_CHARS = 2000
MAX_DELIVERY = 1000
MAX_JOBS = 16
MAX_JOB_BYTES = 64 * 1024 * 1024
ID_RE = re.compile(r"^[0-9a-f]{32}$")
MAX_SEGMENT_STORAGE = MAX_JOB_BYTES // 4

MAX_STATE_BYTES = 256 * 1024

class StudioError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _atomic_json(path, value):
    temp = path.with_name("." + path.name + ".tmp-" + uuid.uuid4().hex)
    backup = path.with_name(path.name + ".bak")
    backup_temp = path.with_name("." + backup.name + "-" + uuid.uuid4().hex)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        if path.exists():
            backup_fd = os.open(backup_temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with open_regular(path) as previous, os.fdopen(backup_fd, "wb") as saved:
                shutil.copyfileobj(previous, saved)
                saved.flush()
                os.fsync(saved.fileno())
            replace_file(backup_temp, backup)
        replace_file(temp, path)
    finally:
        temp.unlink(missing_ok=True)
        backup_temp.unlink(missing_ok=True)

def _restore_backup(path, value):
    temp = path.with_name("." + path.name + ".rollback-" + uuid.uuid4().hex)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        replace_file(temp, path)
    finally:
        temp.unlink(missing_ok=True)

def _split_text(text):
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise StudioError(f"text must contain 1..{MAX_TEXT} characters")
    result = []
    for paragraph in re.split(r"\n\s*\n", text.strip()):
        paragraph = paragraph.strip()
        while len(paragraph) > MAX_SEGMENT_CHARS:
            cut = paragraph.rfind(" ", 0, MAX_SEGMENT_CHARS + 1)
            if cut < MAX_SEGMENT_CHARS // 2:
                cut = MAX_SEGMENT_CHARS
            result.append(paragraph[:cut].strip())
            paragraph = paragraph[cut:].strip()
        if paragraph:
            result.append(paragraph)
    if not result or len(result) > MAX_SEGMENTS:
        raise StudioError(f"text exceeds the {MAX_SEGMENTS}-segment limit")
    return result


def _recipe(config, voice, delivery):
    tts = config["tts"]
    keys = ("base_url", "voice", "language", "sample_rate", "timeout_seconds",
            "max_new_tokens", "supports_instructions", "normalize_pronunciation",
            "runtime_id", "model_revision")
    recipe = {key: tts[key] for key in keys}
    recipe.update(voice=voice, delivery=delivery)
    return hashlib.sha256(json.dumps(recipe, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _require_runtime_identity(config):
    tts = config["tts"]
    if not all(isinstance(tts.get(key), str) and tts[key].strip()
               for key in ("runtime_id", "model_revision")):
        raise StudioError("Generation requires configured TTS runtime_id and model_revision", 409)


class GenerationStudio:
    """Own private durable jobs; HTTP dispatch must authenticate every method."""
    def __init__(self, config, assets, tts_gate):
        self.config = config
        self.assets = assets
        self.tts_gate = tts_gate
        self.root = Path(config["state_dir"]) / "generation-studio"
        if WINDOWS:
            plain_path(self.root)
        private_mkdir(self.root, parents=True, exist_ok=True)
        private_directory(self.root)
        self.lock = threading.RLock()
        self.tokens = {}
        self.threads = {}
        self._validate_existing()

    def _directory(self, job_id):
        if not isinstance(job_id, str) or not ID_RE.fullmatch(job_id):
            raise StudioError("job_id must be a UUID")
        path = self.root / job_id
        if WINDOWS:
            plain_path(path)
        if linked(path) or not path.is_dir():
            raise StudioError("Generation Studio job not found", 404)
        return path

    def _read(self, job_id):
        folder = self._directory(job_id)
        try:
            with open_regular(folder / "state.json") as stream:
                raw = stream.read(MAX_STATE_BYTES + 1)
            if len(raw) > MAX_STATE_BYTES:
                raise ValueError("State exceeds its size bound")
            state = json.loads(raw)
        except (OSError, ValueError) as exc:
            try:
                backup = folder / "state.json.bak"
                with open_regular(backup) as stream:
                    raw = stream.read(MAX_STATE_BYTES + 1)
                if len(raw) > MAX_STATE_BYTES:
                    raise ValueError("Backup state exceeds its size bound")
                state = json.loads(raw)
                if not isinstance(state, dict) or state.get("schema_version") != SCHEMA_VERSION:
                    raise ValueError("Backup state version is unsupported")
                _restore_backup(folder / "state.json", state)
            except (OSError, ValueError) as backup_exc:
                raise StudioError("Generation Studio state and backup are unreadable; state retained", 409) from backup_exc
        if not isinstance(state, dict) or state.get("schema_version") != SCHEMA_VERSION:
            raise StudioError("Unsupported Generation Studio state version; state retained", 409)
        segments = state.get("segments")
        completed = state.get("completed_segments")
        checksums = state.get("checksums")
        if (state.get("job_id") != job_id or not isinstance(segments, list)
                or not 1 <= len(segments) <= MAX_SEGMENTS
                or state.get("total_segments") != len(segments)
                or any(not isinstance(part, str) or not part or len(part) > MAX_SEGMENT_CHARS
                       for part in segments)
                or not isinstance(state.get("text"), str) or len(state["text"]) > MAX_TEXT
                or not isinstance(state.get("voice"), str) or not state["voice"]
                or not isinstance(state.get("delivery"), str) or len(state["delivery"]) > MAX_DELIVERY
                or not isinstance(state.get("recipe"), str) or not re.fullmatch(r"[0-9a-f]{64}", state["recipe"])
                or state.get("status") not in {"queued", "running", "cancelling", "interrupted",
                                                "finalizing", "asset_importing", "cancelled",
                                                "failed", "complete"}
                or not isinstance(completed, list)
                or any(type(index) is not int or not 0 <= index < len(segments) for index in completed)
                or completed != sorted(set(completed))
                or not isinstance(checksums, dict)
                or set(checksums) != {str(index) for index in completed}
                or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
                       for value in checksums.values())
                or state.get("merge_sha256") is not None
                and (not isinstance(state["merge_sha256"], str)
                     or not re.fullmatch(r"[0-9a-f]{64}", state["merge_sha256"]))
                or state.get("output_sha256") is not None
                and (not isinstance(state["output_sha256"], str)
                     or not re.fullmatch(r"[0-9a-f]{64}", state["output_sha256"]))
                or state.get("asset_id") is not None
                and (not isinstance(state["asset_id"], str) or not ID_RE.fullmatch(state["asset_id"]))):
            raise StudioError("Generation Studio state is invalid; state retained", 409)
        if state["status"] in {"asset_importing", "complete"} and state["merge_sha256"] is None:
            raise StudioError("Finalized Generation Studio state has no asset receipt; state retained", 409)
        if state["status"] == "complete" and state["asset_id"] is None:
            raise StudioError("Completed Generation Studio state has no asset; state retained", 409)
        return state

    def _write(self, job_id, state):
        _atomic_json(self._directory(job_id) / "state.json", state)

    def _validate_existing(self):
        entries = list(self.root.iterdir())
        if len(entries) > MAX_JOBS:
            raise StudioError("Generation Studio job limit exceeded", 507)
        for path in entries:
            if linked(path) or not path.is_dir() or not ID_RE.fullmatch(path.name):
                raise StudioError("Generation Studio state contains an unknown entry", 409)
            state = self._read(path.name)
            if state["status"] in {"queued", "running", "cancelling", "finalizing"}:
                state["status"] = "interrupted"
                self._write(path.name, state)

    def _public(self, state):
        result = {key: state[key] for key in ("job_id", "status", "completed_segments",
                  "total_segments", "error", "asset_id")}
        if state["asset_id"]:
            try:
                asset = self.assets.read(state["asset_id"])
            except AssetError:
                result["asset_available"] = False
            else:
                result["asset_available"] = asset["source_sha256"] == state["merge_sha256"]
                if result["asset_available"]:
                    result["asset"] = {"id": asset["id"], "file": asset["file"]}
                    if state.get("output_sha256") == asset["sha256"]:
                        result["asset"]["output_sha256"] = asset["sha256"]
        return result

    def create(self, data):
        if not isinstance(data, dict) or set(data) != {"text", "voice", "delivery"}:
            raise StudioError("Request must contain only text, voice and delivery")
        text = data.get("text")
        segments = _split_text(text)
        voice, delivery = data.get("voice"), data.get("delivery")
        if not isinstance(voice, str) or not voice.strip() or len(voice) > 120:
            raise StudioError("Choose an explicit voice")
        if not isinstance(delivery, str) or len(delivery) > MAX_DELIVERY:
            raise StudioError("Choose a delivery instruction of at most 1000 characters")
        if not self.config["tts"]["supports_instructions"] and delivery.strip():
            raise StudioError("The configured speech profile does not support delivery instructions")
        _require_runtime_identity(self.config)
        with self.lock:
            if len(list(self.root.iterdir())) >= MAX_JOBS:
                raise StudioError("Generation Studio job limit reached", 429)
            job_id = uuid.uuid4().hex
            private_mkdir(self.root / job_id)
            state = {"schema_version": SCHEMA_VERSION, "job_id": job_id, "text": text,
                     "segments": segments, "total_segments": len(segments), "voice": voice.strip(),
                     "delivery": delivery.strip(), "recipe": _recipe(self.config, voice.strip(), delivery.strip()),
                     "status": "queued", "completed_segments": [], "checksums": {},
                     "error": None, "asset_id": None, "merge_sha256": None, "created_at": time.time()}
            self._write(job_id, state)
            self._start(job_id)
            return self._public(state)

    def list(self):
        with self.lock:
            results = [self._public(self._read(path.name)) for path in self.root.iterdir()
                       if path.is_dir() and ID_RE.fullmatch(path.name)]
            results.sort(key=lambda item: item["job_id"], reverse=True)
            return results[:MAX_JOBS]

    def status(self, job_id):
        with self.lock:
            return self._public(self._read(job_id))

    def delete(self, job_id):
        if WINDOWS:
            raise StudioError("Permanent job deletion is disabled in the Windows pilot", 409)
        with self.lock:
            state = self._read(job_id)
            if state["status"] in {"queued", "running", "cancelling", "finalizing"} or job_id in self.threads:
                raise StudioError("Stop the active generation before removing its job", 409)
            folder = self._directory(job_id)
            allowed = re.compile(
                r"(?:state\.json(?:\.bak)?|merged\.wav|segment-\d{2}\.wav|"
                r"\.segment-\d{2}\.pcm|\.state\.json\.tmp-[0-9a-f]{32}|"
                r"\.state\.json\.bak-[0-9a-f]{32})")
            entries = list(folder.iterdir())
            if any(linked(entry) or not entry.is_file() or not allowed.fullmatch(entry.name)
                   for entry in entries):
                raise StudioError("Unknown job data blocks removal; state retained", 409)
            for entry in entries:
                entry.unlink()
            folder.rmdir()
            return {"job_id": job_id, "deleted": True}

    def _recover_asset_import(self, job_id, state):
        expected = state["merge_sha256"]
        title = f"Generation Studio {job_id}"
        inventory = self.assets.inventory()
        matches = [asset for area in ("active", "trash") for asset in inventory[area]
                   if asset["kind"] == "generated" and asset["title"] == title
                   and asset["source_sha256"] == expected]
        if len(matches) == 1:
            state["asset_id"] = matches[0]["id"]
            state["status"], state["error"] = "complete", None
            self._write(job_id, state)
            return True
        raise StudioError("Asset finalization is ambiguous; job state retained for review", 409)

    def resume(self, job_id):
        with self.lock:
            state = self._read(job_id)
            _require_runtime_identity(self.config)
            if state["recipe"] != _recipe(self.config, state["voice"], state["delivery"]):
                raise StudioError("The configured TTS recipe changed; resume refused", 409)
            if job_id in self.threads:
                raise StudioError("Generation is still stopping or finalizing; retry shortly", 409)
            if state["status"] == "complete":
                return self._public(state)
            if state["status"] == "asset_importing":
                self._recover_asset_import(job_id, state)
                return self._public(state)
            self._verify_segments(state)
            state["status"], state["error"] = "queued", None
            self._write(job_id, state)
            self._start(job_id)
            return self._public(state)

    def stop(self, job_id):
        with self.lock:
            state = self._read(job_id)
            token = self.tokens.get(job_id)
            if token:
                token.cancel()
            if state["status"] in {"queued", "running", "finalizing"}:
                state["status"], state["error"] = "cancelling", None
                self._write(job_id, state)
            return self._public(state)

    def _start(self, job_id):
        token = RequestToken(job_id)
        self.tokens[job_id] = token
        thread = threading.Thread(target=self._run, args=(job_id, token), daemon=True,
                                  name="voicechat-studio-" + job_id[:8])
        self.threads[job_id] = thread
        thread.start()

    @staticmethod
    def _write_wav(path, chunks, limit, token):
        if linked(path) or (path.exists() and not path.is_file()):
            raise StudioError("Unexpected segment output blocks retry", 409)
        path.unlink(missing_ok=True)
        total = 0
        with path.open("xb") as raw:
            with wave.open(raw, "wb") as output:
                output.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                for chunk in chunks:
                    token.check()
                    total += len(chunk)
                    if total > limit:
                        raise StudioError("Generated audio exceeded its bound")
                    output.writeframesraw(chunk)
                if not total or total % 2:
                    raise BackendError("TTS returned invalid PCM audio")
            raw.flush()
            os.fsync(raw.fileno())
        return total

    def _verify_segments(self, state):
        folder = self._directory(state["job_id"])
        pcm_bytes = 0
        for index in state["completed_segments"]:
            path = folder / f"segment-{index:02d}.wav"
            if linked(path) or not path.is_file() or digest(path) != state["checksums"].get(str(index)):
                raise StudioError("A completed segment failed integrity verification; state retained", 409)
            with open_regular(path) as raw, wave.open(raw, "rb") as wav:
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (1, 2, 24000, "NONE"):
                    raise StudioError("A completed segment has the wrong PCM format", 409)
                pcm_bytes += wav.getnframes() * 2
        if pcm_bytes > min(MAX_SEGMENT_STORAGE, self.config["max_audio_seconds"] * 48000):
            raise StudioError("Saved segments exceed the configured audio limit", 409)
        return pcm_bytes


    def _run(self, job_id, token):
        try:
            with self.lock:
                state = self._read(job_id)
                if state["status"] != "cancelling":
                    state["status"] = "running"
                    self._write(job_id, state)
            folder = self._directory(job_id)
            used = self._verify_segments(state)
            budget = min(self.config["max_audio_seconds"] * 48000, MAX_SEGMENT_STORAGE - 44 * len(state["segments"]))
            for index, text in enumerate(state["segments"]):
                token.check()
                if index in state["completed_segments"]:
                    continue
                if not self.tts_gate.acquire(timeout=0.1):
                    raise StudioError("The local speech backend is busy; resume when it is free", 409)
                try:
                    token.check()
                    pcm_limit = budget - used
                    if pcm_limit < 2:
                        raise StudioError("Generation exceeded its duration or disk limit")
                    response = speech(self.config, text, state["delivery"], token, state["voice"])
                    chunks = response.chunks(pcm_limit)
                    wav_path = folder / f"segment-{index:02d}.wav"
                    try:
                        used += self._write_wav(wav_path, chunks, pcm_limit, token)
                    finally:
                        chunks.close()
                        response.close()
                    with self.lock:
                        state = self._read(job_id)
                        if token.event.is_set():
                            wav_path.unlink(missing_ok=True)
                            raise Cancelled("Generation cancelled")
                        state["completed_segments"].append(index)
                        state["checksums"][str(index)] = digest(wav_path)
                        self._write(job_id, state)
                finally:
                    self.tts_gate.release()
            token.check()
            self._finalize(job_id, token)
        except Cancelled:
            with self.lock:
                state = self._read(job_id)
                state["status"], state["error"] = "cancelling", None
                self._write(job_id, state)
        except Exception as exc:
            with self.lock:
                state = self._read(job_id)
                if token.event.is_set():
                    state["status"], state["error"] = "cancelling", None
                elif state["status"] != "asset_importing":
                    state["status"] = "failed"
                    state["error"] = str(exc)[:240] if isinstance(exc, StudioError) else "Local synthesis failed"
                else:
                    state["error"] = "Asset finalization requires reconciliation; resume to continue"
                self._write(job_id, state)
        finally:
            with self.lock:
                state = self._read(job_id)
                if state["status"] == "cancelling":
                    state["status"], state["error"] = "cancelled", None
                    self._write(job_id, state)
                self.tokens.pop(job_id, None)
                self.threads.pop(job_id, None)

    def _finalize(self, job_id, token):
        with self.lock:
            state = self._read(job_id)
            self._verify_segments(state)
            state["status"] = "finalizing"
            self._write(job_id, state)
        token.check()
        folder = self._directory(job_id)
        merged = folder / "merged.wav"
        def samples():
            for index in state["completed_segments"]:
                with open_regular(folder / f"segment-{index:02d}.wav") as raw, wave.open(raw, "rb") as wav:
                    remaining = wav.getnframes() * 2
                    while remaining:
                        part = wav.readframes(32768)
                        if not part or len(part) > remaining:
                            raise StudioError("A completed segment has an invalid frame count", 409)
                        remaining -= len(part)
                        yield part
        self._write_wav(merged, samples(), MAX_JOB_BYTES - 44, token)
        with open_regular(merged) as stream:
            body = stream.read(MAX_JOB_BYTES + 1)
        if len(body) > MAX_JOB_BYTES:
            raise StudioError("Merged audio exceeds the job disk limit")
        with self.lock:
            token.check()
            state = self._read(job_id)
            self._verify_segments(state)
            state["merge_sha256"] = digest(merged)
            state["status"], state["error"] = "asset_importing", None
            self._write(job_id, state)
            asset = self.assets.import_audio(body, "generation.wav", kind="generated",
                                             title=f"Generation Studio {job_id}", consent=True)
            state["asset_id"] = asset["id"]
            state["output_sha256"] = asset["sha256"]
            state["status"], state["error"] = "complete", None
            self._write(job_id, state)
        for index in state["completed_segments"]:
            (folder / f"segment-{index:02d}.wav").unlink(missing_ok=True)
        merged.unlink(missing_ok=True)
