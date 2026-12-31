"""Consent-scoped Qwen Base voice registry over the pinned qwentts protocol."""
from __future__ import annotations

import base64
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
from .platform_storage import (private_mkdir, WINDOWS, linked, plain_path, canonical_plain_path, private_directory, replace_file,
                               sync_directory, open_regular_fd)
import re
import tempfile
import threading
import time
from urllib.parse import quote, urlsplit
import uuid

from .assets import AssetError, MEDIA_INPUT_OPTIONS, digest, open_regular, run_media
from .backends import BackendError, LocalConnection, RequestToken, Response, resolved_local_endpoint


VOICE_NAME = re.compile(r"^vc-[0-9a-f]{32}$")
STATE_SCHEMA = 1
MAX_VOICES = 16
MAX_TRANSCRIPT_CHARS = 8000
MAX_REFERENCE_SECONDS = 30
MAX_REFERENCE_BYTES = 4 * 1024 * 1024
REFERENCE_NAME = re.compile(r"^[0-9a-f]{32}\.wav$")
MAX_REFERENCE_CLEANUP = MAX_VOICES * 4
MAX_JSON_BYTES = 1024 * 1024


class CloneStudioError(BackendError):
    """Safe-to-return clone service error without user content or paths."""

    status = 400


class FutureRegistryError(CloneStudioError):
    """Registry belongs to a schema this version cannot safely rewrite."""

def _endpoint_identity(url):
    try:
        parsed = urlsplit(url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment):
            return None
        host = parsed.hostname
        try:
            host = str(ipaddress.ip_address(host))
        except ValueError:
            host = host.rstrip(".").casefold()
        port = parsed.port
        if port == 0:
            return None
        port = port or (443 if parsed.scheme == "https" else 80)
        return parsed.scheme, host, port
    except (TypeError, ValueError):
        return None


def validate_clone_config(config):
    """Validate clone backend settings without filesystem or network access."""
    block = config.get("clone_studio", {})
    if not isinstance(block, dict):
        raise ValueError("clone_studio must be a mapping")
    enabled = block.get("enabled", False)
    timeout = block.get("timeout_seconds", 30)
    max_seconds = block.get("max_reference_seconds", MAX_REFERENCE_SECONDS)
    if type(enabled) is not bool:
        raise ValueError("clone_studio.enabled must be boolean")
    if type(timeout) is not int or not 5 <= timeout <= 600:
        raise ValueError("clone_studio.timeout_seconds must be in 5..600")
    if type(max_seconds) is not int or not 1 <= max_seconds <= MAX_REFERENCE_SECONDS:
        raise ValueError("clone_studio.max_reference_seconds must be in 1..30")
    if not enabled:
        return
    model_id = block.get("model_id", "")
    if (not isinstance(model_id, str) or len(model_id) > 200
            or not re.search(r"qwen", model_id, re.IGNORECASE)
            or not re.search(r"base", model_id, re.IGNORECASE)):
        raise ValueError("clone_studio.model_id must be the exact pinned Qwen Base model ID")
    base_url = block.get("base_url", "")
    identity = _endpoint_identity(base_url)
    try:
        parsed = urlsplit(base_url)
        literal = ipaddress.ip_address(parsed.hostname)
        if (identity is None or not literal.is_loopback or parsed.path or parsed.query or parsed.fragment
                or any(char in base_url for char in "\r\n\x00")):
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ValueError("clone_studio.base_url must use a loopback IP literal and no URL path") from exc
    for backend in ("tts", "stt"):
        endpoint = config.get(backend, {})
        if not isinstance(endpoint, dict):
            continue
        url = endpoint.get("base_url", "")
        other = _endpoint_identity(url) if url else None
        if (other is not None and identity[0] == other[0] and identity[2] == other[2]
                and (identity[1] == other[1] or other[1] == "localhost")):
            raise ValueError("clone_studio.base_url must use a separate Base backend")




class CloneStudio:
    """Own local clone references and rebuild qwentts' process-local registry."""

    def __init__(self, assets, config):
        validate_clone_config(config)
        self.assets = assets
        self.config = config
        block = config.get("clone_studio", {})
        self.enabled = block.get("enabled", False)
        self.base_url = block.get("base_url", "")
        self.model_id = block.get("model_id", "")
        self.timeout = block.get("timeout_seconds", 30)
        self.max_seconds = block.get("max_reference_seconds", MAX_REFERENCE_SECONDS)
        self.lock = threading.RLock()
        self.entries = []
        self.ready = False
        self.reason = "disabled" if not self.enabled else "not_started"
        self.model_verified = False
        if not self.enabled:
            self.root = self.reference_dir = self.state_path = self.backup_path = None
            return
        state_dir = Path(config["state_dir"])
        if not state_dir.is_absolute() or state_dir == Path("/"):
            raise ValueError("state_dir must be a dedicated absolute directory")
        self.root = state_dir / "clone-studio"
        if WINDOWS:
            self.root = canonical_plain_path(self.root)
        if not WINDOWS and self.root.resolve() != self.root:
            raise ValueError("Clone state directory and ancestors must not be symlinks")
        private_mkdir(self.root, parents=True, exist_ok=True)
        if linked(self.root) or not self.root.is_dir():
            raise ValueError("Clone state directory must be a real directory")
        private_directory(self.root)
        self.reference_dir = self.root / "references"
        private_mkdir(self.reference_dir, exist_ok=True)
        if linked(self.reference_dir) or not self.reference_dir.is_dir():
            raise ValueError("Clone reference directory must be a real directory")
        private_directory(self.reference_dir)
        self.state_path = self.root / "registry.json"
        self.backup_path = self.root / "registry.json.bak"
        self.entries = self._load_state()



    def _read_state(self, path):
        try:
            with open_regular(path) as stream:
                raw = stream.read(256 * 1024 + 1)
            if len(raw) > 256 * 1024:
                raise ValueError("oversized")
            state = json.loads(raw)
            if isinstance(state, dict) and type(state.get("schema_version")) is int:
                if state["schema_version"] > STATE_SCHEMA:
                    raise FutureRegistryError("Clone registry uses a newer schema; retain it for inspection")
            if (not isinstance(state, dict) or set(state) != {"schema_version", "voices"}
                    or state["schema_version"] != STATE_SCHEMA or not isinstance(state["voices"], list)
                    or len(state["voices"]) > MAX_VOICES):
                raise ValueError("invalid")
            seen = set()
            for entry in state["voices"]:
                if (not isinstance(entry, dict)
                        or set(entry) != {"name", "asset_id", "reference", "sha256", "asset_sha256", "ref_text"}
                        or not isinstance(entry["name"], str) or not VOICE_NAME.fullmatch(entry["name"])
                        or not isinstance(entry["asset_id"], str) or not re.fullmatch(r"[0-9a-f]{32}", entry["asset_id"])
                        or entry["name"] != "vc-" + entry["asset_id"]
                        or not isinstance(entry["reference"], str) or not REFERENCE_NAME.fullmatch(entry["reference"])
                        or not isinstance(entry["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
                        or not isinstance(entry["asset_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", entry["asset_sha256"])
                        or not isinstance(entry["ref_text"], str) or not entry["ref_text"].strip()
                        or len(entry["ref_text"]) > MAX_TRANSCRIPT_CHARS or entry["name"] in seen):
                    raise ValueError("invalid")
                seen.add(entry["name"])
            return state["voices"]
        except FileNotFoundError:
            raise
        except FutureRegistryError:
            raise
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise CloneStudioError("Clone registry is invalid; retain it and its backup for inspection") from exc

    def _load_state(self):
        try:
            return self._read_state(self.state_path)
        except FutureRegistryError:
            raise
        except (FileNotFoundError, CloneStudioError) as main_error:
            try:
                entries = self._read_state(self.backup_path)
                with open_regular(self.backup_path) as stream:
                    backup = stream.read(256 * 1024 + 1)
                if len(backup) > 256 * 1024:
                    raise CloneStudioError("Clone backup exceeds its safe size limit")
                self._atomic_write(self.state_path, backup)
                return entries
            except FileNotFoundError as backup_error:
                if isinstance(main_error, FileNotFoundError):
                    return []
                raise CloneStudioError("Clone registry is invalid and no backup is available") from backup_error
            except FutureRegistryError:
                raise
            except CloneStudioError as backup_error:
                raise CloneStudioError("Clone registry and backup are invalid; retain both for inspection") from backup_error
    def _state_bytes(self, entries):
        return (json.dumps({"schema_version": STATE_SCHEMA, "voices": entries}, ensure_ascii=False,
                           indent=2, allow_nan=False) + "\n").encode("utf-8")

    def _fsync_directory(self, path):
        sync_directory(path)

    def _atomic_write(self, path, payload):
        fd, temporary = tempfile.mkstemp(prefix=".registry-", dir=self.root)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            replace_file(temporary, path)
            self._fsync_directory(self.root)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _write_reference(self, reference, data):
        fd, temporary = tempfile.mkstemp(prefix=".reference-", dir=self.reference_dir)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if not WINDOWS:
                os.chmod(temporary, 0o400)
                fd = open_regular_fd(temporary)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            replace_file(temporary, self.reference_dir / reference)
            self._fsync_directory(self.reference_dir)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _save(self, entries):
        if self.state_path.exists():
            with open_regular(self.state_path) as stream:
                previous = stream.read(256 * 1024 + 1)
            if len(previous) > 256 * 1024:
                raise CloneStudioError("Clone registry exceeds its safe size limit")
            self._atomic_write(self.backup_path, previous)
        elif not self.backup_path.exists():
            self._atomic_write(self.backup_path, self._state_bytes([]))
        self._atomic_write(self.state_path, self._state_bytes(entries))
        self.entries = entries
        self._remove_unreferenced()

    def _referenced_files(self):
        names = {entry["reference"] for entry in self.entries}
        for path in (self.state_path, self.backup_path):
            try:
                names.update(entry["reference"] for entry in self._read_state(path))
            except FileNotFoundError:
                pass
            except CloneStudioError:
                continue
        return names

    def _remove_unreferenced(self):
        if WINDOWS:
            # Retain orphan references pending Windows-native destructive qualification.
            return
        retained = self._referenced_files()
        removed = False
        for index, path in enumerate(self.reference_dir.iterdir()):
            if index >= MAX_REFERENCE_CLEANUP:
                break
            if (REFERENCE_NAME.fullmatch(path.name) and path.name not in retained
                    and not linked(path) and path.is_file()):
                path.unlink()
                removed = True
        if removed:
            self._fsync_directory(self.reference_dir)

    def _backend_json(self, method, path, payload=None, allow_not_found=False):
        if not self.enabled:
            raise CloneStudioError("Voice cloning is disabled")
        parsed, target, addresses = resolved_local_endpoint(self.base_url, path)
        if any(not ipaddress.ip_address(item[4][0]).is_loopback for item in addresses):
            raise CloneStudioError("Base backend must resolve only to loopback addresses")
        token = RequestToken()
        deadline = time.monotonic() + self.timeout
        connection = LocalConnection(parsed, addresses, token, deadline)
        try:
            headers = {"Accept": "application/json"}
            body = None
            if payload is not None:
                body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
                headers["Content-Type"] = "application/json"
            connection.request(method, target, body=body, headers=headers)
            response = connection.getresponse()
            token.bind(connection.sock)
            if allow_not_found and response.status == 404:
                return {}
            if response.status < 200 or response.status >= 300:
                raise CloneStudioError(f"Base backend returned HTTP {response.status}")
            raw = response.read(MAX_JSON_BYTES + 1)
            if len(raw) > MAX_JSON_BYTES:
                raise CloneStudioError("Base backend response exceeded its size limit")
            if not raw:
                return {}
            try:
                value = json.loads(raw)
            except (UnicodeError, ValueError) as exc:
                raise CloneStudioError("Base backend returned invalid JSON") from exc
            if not isinstance(value, dict):
                raise CloneStudioError("Base backend returned an invalid response")
            return value
        except (OSError, http.client.HTTPException, TimeoutError) as exc:
            raise CloneStudioError("Cannot complete the local Base backend request") from exc
        finally:
            token.cancel()
            connection.close()

    def _qualify(self):
        models = self._backend_json("GET", "/v1/models")
        model_rows = models.get("data")
        if (not isinstance(model_rows, list) or len(model_rows) != 1 or not isinstance(model_rows[0], dict)
                or model_rows[0].get("id") != self.model_id):
            self.model_verified = False
            raise CloneStudioError("Base backend model ID does not match the pinned clone model")
        voices = self._backend_json("GET", "/v1/audio/voices").get("voices")
        if not isinstance(voices, list) or any(not isinstance(row, dict) or not isinstance(row.get("name"), str) for row in voices):
            raise CloneStudioError("Base backend did not expose the pinned voice registry protocol")
        self.model_verified = True
        return {row["name"].casefold() for row in voices}

    def start(self):
        """Verify backend identity, then restore every persisted consented voice."""
        with self.lock:
            if not self.enabled:
                self.ready, self.reason = False, "disabled"
                return self.status()
            self.model_verified = False
            try:
                remote = self._qualify()
                owned = {entry["name"].casefold() for entry in self.entries}
                if any(VOICE_NAME.fullmatch(name) and name not in owned for name in remote):
                    raise CloneStudioError("Base backend has unowned clone voice names; refusing ambiguous ownership")
                for entry in self.entries:
                    self._register_reference(entry)
                self.ready, self.reason = True, "ready"
            except (BackendError, AssetError, OSError, ValueError) as exc:
                self.ready, self.reason = False, str(exc)
            return self.status()

    def status(self):
        return {"enabled": self.enabled, "ready": self.ready, "reason": self.reason,
                "model_verified": self.model_verified, "supports_instructions": False,
                "max_reference_seconds": self.max_seconds, "max_voices": MAX_VOICES}

    def voices(self):
        with self.lock:
            return [{"name": entry["name"], "asset_id": entry["asset_id"]} for entry in self.entries]

    def _read_reference(self, entry):
        path = self.reference_dir / entry["reference"]
        try:
            with open_regular(path) as stream:
                data = stream.read(MAX_REFERENCE_BYTES + 1)
        except (OSError, AssetError) as exc:
            raise CloneStudioError("A retained clone reference is unavailable") from exc
        if len(data) > MAX_REFERENCE_BYTES or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise CloneStudioError("A retained clone reference failed its integrity check")
        return data

    def _verify_source_asset(self, entry):
        with self.assets.lock:
            metadata = self.assets.read(entry["asset_id"])
            if (metadata.get("kind") != "reference" or metadata.get("consent_declared") is not True
                    or metadata.get("sha256") != entry["asset_sha256"]):
                raise CloneStudioError("The consented source asset changed or is no longer eligible")
            source = self.assets.directory(entry["asset_id"]) / metadata["file"]
            if digest(source) != entry["asset_sha256"]:
                raise CloneStudioError("Reference asset integrity check failed")

    def _register_reference(self, entry):
        self._verify_source_asset(entry)
        wav = self._read_reference(entry)
        result = self._backend_json("POST", "/v1/audio/voices", {
            "name": entry["name"], "ref_text": entry["ref_text"],
            "wav_b64": base64.b64encode(wav).decode("ascii")})
        if result.get("name") != entry["name"] or result.get("status") != "registered":
            raise CloneStudioError("Base backend did not confirm voice registration")

    def _make_reference(self, asset_id):
        with self.assets.lock:
            metadata = self.assets.read(asset_id)
            if metadata.get("kind") != "reference" or metadata.get("consent_declared") is not True:
                raise CloneStudioError("Select an explicitly consented user reference asset")
            duration = metadata.get("audio", {}).get("duration_seconds")
            if not isinstance(duration, (int, float)) or duration <= 0 or duration > self.max_seconds:
                raise CloneStudioError("Reference audio exceeds the configured duration limit")
            source = self.assets.directory(asset_id) / metadata["file"]
            if digest(source) != metadata["sha256"]:
                raise CloneStudioError("Reference asset integrity check failed")
            with tempfile.TemporaryDirectory(prefix="clone-", dir=self.assets.area_directory("tmp")) as work:
                source_copy = self.assets.export(asset_id, "native", work)
                normalized = Path(work) / "reference.wav"
                run_media(["ffmpeg", "-nostdin", "-v", "error", "-n", *MEDIA_INPUT_OPTIONS,
                           "-i", str(source_copy), "-map", "0:a:0", "-map_metadata", "-1", "-vn",
                           "-t", str(self.max_seconds), "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le",
                           str(normalized)], 90)
                with open_regular(normalized) as stream:
                    wav = stream.read(MAX_REFERENCE_BYTES + 1)
            if len(wav) > MAX_REFERENCE_BYTES:
                raise CloneStudioError("Normalized reference exceeds the safe size limit")
            return wav, metadata["sha256"]

    def register(self, asset_id, ref_text, consent):
        if type(consent) is not bool or not consent:
            raise CloneStudioError("Explicit consent is required before registering a voice")
        if not isinstance(ref_text, str) or not ref_text.strip() or len(ref_text) > MAX_TRANSCRIPT_CHARS:
            raise CloneStudioError("Reference transcript must contain 1..8000 characters")
        if not isinstance(asset_id, str) or not re.fullmatch(r"[0-9a-f]{32}", asset_id):
            raise CloneStudioError("Select a managed reference asset")
        if not self.enabled:
            raise CloneStudioError("Voice cloning is disabled")
        name = "vc-" + asset_id
        with self.lock:
            if not self.ready:
                self.start()
            if not self.ready:
                if name.casefold() in self._qualify():
                    raise CloneStudioError("The selected voice name is already owned by the Base backend")
                raise CloneStudioError("The pinned Base backend is not ready")
            if len(self.entries) >= MAX_VOICES:
                raise CloneStudioError("The clone voice limit has been reached")
            if any(entry["asset_id"] == asset_id for entry in self.entries):
                raise CloneStudioError("This reference asset is already registered")
            if name.casefold() in self._qualify():
                raise CloneStudioError("The selected voice name is already owned by the Base backend")
            wav, asset_sha256 = self._make_reference(asset_id)
            reference = uuid.uuid4().hex + ".wav"
            self._write_reference(reference, wav)
            entry = {"name": name, "asset_id": asset_id, "reference": reference,
                     "sha256": hashlib.sha256(wav).hexdigest(), "asset_sha256": asset_sha256,
                     "ref_text": ref_text.strip()}
            previous = self.entries
            try:
                self._save(previous + [entry])
                self._register_reference(entry)
            except Exception:
                self._atomic_write(self.backup_path, self._state_bytes(previous))
                self._atomic_write(self.state_path, self._state_bytes(previous))
                self.entries = previous
                self._remove_unreferenced()
                raise
            return {"name": name, "asset_id": asset_id}

    def delete(self, name, confirmation):
        if confirmation != "DELETE":
            raise CloneStudioError("Exact confirmation DELETE is required")
        if not isinstance(name, str) or not VOICE_NAME.fullmatch(name):
            raise CloneStudioError("Invalid clone voice name")
        with self.lock:
            entry = next((item for item in self.entries if item["name"] == name), None)
            if entry is None:
                raise CloneStudioError("Clone voice does not exist")
            previous = self.entries
            updated = [item for item in previous if item["name"] != name]
            self._qualify()
            self._backend_json("DELETE", "/v1/audio/voices/" + quote(name, safe=""),
                               allow_not_found=True)
            try:
                self._save(updated)
                self._atomic_write(self.backup_path, self._state_bytes(updated))
            except Exception:
                self._atomic_write(self.backup_path, self._state_bytes(previous))
                self._atomic_write(self.state_path, self._state_bytes(previous))
                self.entries = previous
                self._register_reference(entry)
                raise
            self._remove_unreferenced()
            return {"name": name, "deleted": True}

    def protected_source_ids(self):
        state_dir = Path(self.config["state_dir"]) if "state_dir" in self.config else None
        root = state_dir / "clone-studio" if state_dir is not None else None
        protected = {entry["asset_id"] for entry in self.entries}
        if root is None:
            return protected
        if WINDOWS:
            try:
                root = canonical_plain_path(root)
            except OSError as exc:
                raise CloneStudioError("Clone registry cannot be checked safely") from exc
        elif linked(root) or root.resolve() != root:
            raise CloneStudioError("Clone registry cannot be checked safely")
        if not root.exists():
            return protected
        for path in (root / "registry.json", root / "registry.json.bak"):
            try:
                protected.update(entry["asset_id"] for entry in self._read_state(path))
            except FileNotFoundError:
                continue
        return protected

    def trash_source(self, asset_id):
        with self.lock:
            try:
                protected = self.protected_source_ids()
            except (CloneStudioError, AssetError) as exc:
                raise CloneStudioError("Clone registry cannot be checked; source cannot be trashed") from exc
            if asset_id in protected:
                raise CloneStudioError("A clone-owned source asset cannot be trashed before its clone is deleted")
            return self.assets.trash(asset_id)

    def speak(self, text, voice, language, token=None):
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise CloneStudioError("Speech text must contain 1..4000 characters")
        if not isinstance(voice, str) or not VOICE_NAME.fullmatch(voice):
            raise CloneStudioError("Select a registered clone voice")
        if not isinstance(language, str) or not language.strip() or len(language) > 64:
            raise CloneStudioError("Language must contain 1..64 characters")
        with self.lock:
            entry = next((item for item in self.entries if item["name"] == voice), None)
            if not self.ready or entry is None:
                raise CloneStudioError("The selected clone voice is not ready")
            remote = self._qualify()
            if voice.casefold() not in remote:
                raise CloneStudioError("The selected clone voice is not registered on the Base backend")
            self._verify_source_asset(entry)
            self._read_reference(entry)
        token = token or RequestToken()
        response = Response(self.base_url, "/v1/audio/speech",
                            json.dumps({"input": text.strip(), "voice": voice, "language": language.strip(),
                                        "response_format": "pcm"}, ensure_ascii=False).encode("utf-8"),
                            token, self.timeout, headers={"Accept": "audio/pcm"})
        mime = response.response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
        if mime not in {"audio/pcm", "application/octet-stream"}:
            response.close()
            raise CloneStudioError("Base backend returned an unexpected audio format")
        return response



class CloneStudioRouteMixin:
    """Small mount hooks for the authenticated VoiceChat HTTP Handler."""

    def clone_studio_get(self, path):
        service = self.app.clone_studio
        if path == "/api/clone-studio/status":
            return service.status()
        if path == "/api/clone-studio/voices":
            return {"voices": service.voices()}
        return None

    def clone_studio_post(self, path, data):
        if path == "/api/clone-studio/voices":
            if set(data) != {"asset_id", "ref_text", "consent"}:
                raise CloneStudioError("Voice registration requires asset_id, ref_text and consent only")
            with self.app.request(uuid.uuid4().hex, self.app.tts_gate):
                result = self.app.clone_studio.register(data["asset_id"], data["ref_text"], data["consent"])
            return result, 201
        parts = path.strip("/").split("/")
        if (len(parts) == 5 and parts[:3] == ["api", "clone-studio", "voices"]
                and parts[4] == "delete"):
            if set(data) != {"confirmation"}:
                raise CloneStudioError("Voice removal requires confirmation only")
            with self.app.request(uuid.uuid4().hex, self.app.tts_gate):
                result = self.app.clone_studio.delete(parts[3], data["confirmation"])
            return result, 200
        return None

    def clone_studio_speak(self, data, token):
        if set(data) != {"generation_id", "text", "voice", "language"}:
            raise CloneStudioError("Clone speech accepts generation_id, text, voice and language only")
        try:
            identifier = uuid.UUID(data["generation_id"]).hex
        except (ValueError, TypeError, AttributeError) as exc:
            raise CloneStudioError("generation_id must be a UUID") from exc
        self.generation = identifier
        return self.app.clone_studio.speak(data["text"], data["voice"], data["language"], token)
