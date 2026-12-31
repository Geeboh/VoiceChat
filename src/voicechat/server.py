"""Loopback HTTP application; LAN TLS is supplied by the documented proxy."""
from __future__ import annotations

import contextlib
from collections import OrderedDict
import hmac
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import queue
import threading
import time
from urllib.parse import parse_qs, unquote, urlsplit
import uuid

from . import __version__
from .assets import Assets, AssetError
from .backends import BackendError, Cancelled, RequestToken, chat, chat_segments, runtime_models, runtime_voices, speech, transcribe
from .clone_studio import CloneStudio, CloneStudioRouteMixin
from .conversations import ConversationError, ConversationStore
from .generation_studio import GenerationStudio, StudioError
from .model_qualification import configured_qualification
from .personas import PersonaStore, PersonaError
from .pronunciation_lexicon import PronunciationLexicon, PronunciationError
from .profiles import ProfileStore, ProfileError
from .vocal_palette import VocalPaletteError, VocalPaletteStore
from .reference_inspection import inspect_reference, trim_reference
from .retention import Retention, RetentionError
from .voice_tools import SessionVoiceBroker, VoiceTools


STATIC = Path(__file__).parent / "static"
STATIC_ROUTES = {"/": "index.html", **{"/static/" + name: name for name in (
    "app.js", "device-choice.js", "reference-inspection.js", "offload.js", "offload-worker.js",
    "profiles.js", "personas.js", "pronunciation.js", "blind-auditions.js", "generation-studio.js",
    "scene-mixer.js", "vocal-palette.js", "clone-studio.js", "conversations.js", "continuous-turn.js", "style.css")}}

CANCELLED_ID_TTL = 60.0
CANCELLED_ID_LIMIT = 4096
# shortcut: cancellation IDs expire after 60 seconds or 4096 retained IDs; raise these bounds if request delivery can be delayed longer.


class Generation:
    def __init__(self, identifier, session_id=None, voice_snapshot=None):
        self.identifier = identifier
        self.session_id = session_id
        self.voice_snapshot = voice_snapshot
        self.producer = RequestToken(identifier)
        self.children = set()
        self.state = "active"
        self.segments = {}
        self.lock = threading.RLock()
        self.condition = threading.Condition(self.lock)
        self.events = queue.Queue(3)
        self.pending_segments = 0
        self.queued_text = 0
        self.audio_bytes = 0
        self.next_tts_segment = 0
        self.final_segment_id = None
        self.producer_done = False
        self.llm_released = False
        self.active_segment_id = None




    def cancel(self):
        with self.condition:
            if self.state == "active":
                self.state = "cancelling"
            self.producer.cancel()
            for token in tuple(self.children):
                token.cancel()
            while True:
                try:
                    kind, event = self.events.get_nowait()
                except queue.Empty:
                    break
                if kind == "event" and event["type"] == "segment":
                    self.pending_segments -= 1
                    self.queued_text -= len(event["spoken_text"])
            self.pending_segments = int(self.active_segment_id is not None)
            self.queued_text = (len(self.segments[self.active_segment_id]["spoken_text"])
                                if self.active_segment_id is not None else 0)
            self.events.put_nowait(("cancel", None))
            self.condition.notify_all()
    def fail(self):
        with self.condition:
            if self.state == "active":
                self.state = "failed"
            self.producer.cancel()
            for token in tuple(self.children):
                token.cancel()
            self.condition.notify_all()
    def enqueue_segment(self, event):
        with self.condition:
            while self.pending_segments >= 2 or self.queued_text + len(event["spoken_text"]) > 4000:
                self.producer.check()
                self.condition.wait(0.1)
            self.producer.check()
            if self.state != "active":
                raise Cancelled("Generation cancelled")
            self.pending_segments += 1
            self.queued_text += len(event["spoken_text"])
            self.events.put_nowait(("event", event))

    def segment_sent(self, event):
        with self.condition:
            self.pending_segments -= 1
            self.queued_text -= len(event["spoken_text"])
            self.condition.notify_all()




class APIError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def string(data, name, limit, *, default=None):
    value = data.get(name, default)
    if not isinstance(value, str) or len(value) > limit or (default is None and not value.strip()):
        raise APIError(f"{name} must be a nonempty string of at most {limit} characters")
    return value.strip()


def generation_id(data):
    value = string(data, "generation_id", 36)
    try:
        return uuid.UUID(value).hex
    except ValueError as exc:
        raise APIError("generation_id must be a UUID") from exc


def session_identity(data):
    if "session_id" not in data or data["session_id"] is None:
        return None
    value = string(data, "session_id", 36)
    try:
        return uuid.UUID(value).hex
    except ValueError as exc:
        raise APIError("session_id must be a server-issued session UUID") from exc


class Application:
    def __init__(self, config):
        self.config = config
        self.assets = Assets(config["audio_dir"], config["max_audio_seconds"])
        self.session_voice = SessionVoiceBroker(config)
        self.active = {}
        self.generations = {}
        self.lock = threading.RLock()
        self.tts_gate = threading.BoundedSemaphore(1)
        self.media_gate = threading.BoundedSemaphore(2)
        self.llm_gate = threading.BoundedSemaphore(2)
        self.cancelled_ids = OrderedDict()
        self.store_lock = threading.Lock()
        self._profiles = None
        self._studio = None
        self._palette = None
        self._personas = None
        self._lexicon = None
        self._conversations = None
        self._retention = None
        self.clone_studio = CloneStudio(self.assets, config)

    @property
    def conversations(self):
        with self.store_lock:
            if self._conversations is None:
                self._conversations = ConversationStore(self.config["state_dir"])
            return self._conversations

    @property
    def personas(self):
        profiles = self.profiles
        with self.store_lock:
            if self._personas is None:
                self._personas = PersonaStore(Path(self.config["state_dir"]) / "personas.json", profiles)
            return self._personas

    @property
    def lexicon(self):
        with self.store_lock:
            if self._lexicon is None:
                self._lexicon = PronunciationLexicon(Path(self.config["state_dir"]) / "pronunciation.json")
            return self._lexicon

    @property
    def palette(self):
        with self.store_lock:
            if self._palette is None:
                self._palette = VocalPaletteStore(Path(self.config["state_dir"]) / "vocal-palette.json", self.assets)
            return self._palette

    @property
    def profiles(self):
        with self.store_lock:
            if self._profiles is None:
                tts = self.config["tts"]
                if not tts["runtime_id"] or not tts["model_revision"]:
                    raise APIError("Set the speech runtime ID and model revision before using saved profiles", 503)
                self._profiles = ProfileStore(Path(self.config["state_dir"]) / "voice-profiles.json",
                                              runtime_id=tts["runtime_id"], model_revision=tts["model_revision"])
            return self._profiles

    @property
    def studio(self):
        with self.store_lock:
            if self._studio is None:
                self._studio = GenerationStudio(self.config, self.assets, self.tts_gate)
            return self._studio

    @property
    def retention(self):
        studio, palette = self.studio, self.palette
        with self.store_lock:
            if self._retention is None:
                self._retention = Retention(self.assets, studio, palette, self.clone_studio)
            return self._retention

    def _prune_cancelled_ids(self, now):
        while self.cancelled_ids:
            _, expiry = next(iter(self.cancelled_ids.items()))
            if expiry > now:
                break
            self.cancelled_ids.popitem(last=False)


    def start_generation(self, identifier, session_id=None):
        if not self.llm_gate.acquire(blocking=False):
            raise APIError("The local backend is busy; wait for the active request or stop it", 409)
        snapshot_created = False
        try:
            with self.lock:
                now = time.monotonic()
                self._prune_cancelled_ids(now)
                if (identifier in self.generations or identifier in self.active or
                        identifier in self.cancelled_ids):
                    raise APIError("A request with this generation ID is already active or cancelled", 409)
                voice_snapshot = self.session_voice.snapshot(session_id, identifier) if session_id else None
                snapshot_created = session_id is not None
                run = Generation(identifier, session_id, voice_snapshot)
                self.generations[identifier] = run
            return run
        except Exception:
            if snapshot_created:
                self.session_voice.forget_snapshot(session_id, identifier)
            self.llm_gate.release()
            raise

    def finish_generation(self, run, state):
        with self.lock:
            with run.lock:
                run.producer_done = True
                if state == "failed" and run.state == "active":
                    run.state = "failed"
                    for token in tuple(run.children):
                        token.cancel()
                elif (run.state == "active" and run.final_segment_id is not None and
                      run.next_tts_segment > run.final_segment_id):
                    run.state = "complete"
                if not run.llm_released:
                    run.llm_released = True
                    self.llm_gate.release()
                if self.generations.get(run.identifier) is run:
                    del self.generations[run.identifier]
                run.condition.notify_all()
        if run.session_id:
            self.session_voice.forget_snapshot(run.session_id, run.identifier)

    @contextlib.contextmanager
    def child_request(self, run, segment_id):
        if not self.tts_gate.acquire(blocking=False):
            raise APIError("The local speech backend is busy", 409)
        token = RequestToken(run.identifier)
        with run.lock:
            if run.state != "active" or segment_id != run.next_tts_segment or segment_id not in run.segments or run.active_segment_id is not None:
                self.tts_gate.release()
                raise APIError("The segment is stale, out of order, or its generation was cancelled", 409)
            run.children.add(token)
            run.active_segment_id = segment_id
        succeeded = False
        try:
            yield token
            succeeded = True
        finally:
            token.cancel()
            with run.lock:
                run.children.discard(token)
                run.active_segment_id = None
                if succeeded and run.state == "active":
                    run.next_tts_segment += 1
                    if run.producer_done and segment_id == run.final_segment_id:
                        run.state = "complete"
                elif run.state == "active":
                    run.state = "failed"
                    run.producer.cancel()
                    for child in tuple(run.children):
                        child.cancel()
                run.segment_sent(run.segments[segment_id])
                run.condition.notify_all()
            self.tts_gate.release()
    @contextlib.contextmanager
    def snapshot_request(self, session_id, identifier, ownership):
        try:
            with ownership as token:
                yield token
        finally:
            self.session_voice.forget_snapshot(session_id, identifier)
    @contextlib.contextmanager
    def request(self, identifier, gate=None):
        if gate and not gate.acquire(blocking=False):
            raise APIError("The local backend is busy; wait for the active request or stop it", 409)
        token = RequestToken(identifier)
        try:
            with self.lock:
                now = time.monotonic()
                self._prune_cancelled_ids(now)
                if (identifier in self.active or identifier in self.generations or
                        identifier in self.cancelled_ids):
                    raise APIError("A request with this generation ID is already active or cancelled", 409)
                self.active[identifier] = token
            try:
                yield token
            finally:
                token.cancel()
                with self.lock:
                    if self.active.get(identifier) is token:
                        del self.active[identifier]
        finally:
            if gate:
                gate.release()

    def cancel(self, identifier):
        with self.lock:
            now = time.monotonic()
            self._prune_cancelled_ids(now)
            self.cancelled_ids.pop(identifier, None)
            self.cancelled_ids[identifier] = now + CANCELLED_ID_TTL
            while len(self.cancelled_ids) > CANCELLED_ID_LIMIT:
                self.cancelled_ids.popitem(last=False)
            run = self.generations.get(identifier)
            token = self.active.get(identifier)
            if token:
                token.cancel()
            was_active = bool(run and run.state == "active")
            if run:
                run.cancel()
        return {"generation_id": identifier, "active_request_found": token is not None or was_active}

class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Permit a supervised restart after closed HTTP connections enter TIME_WAIT.
    # SO_REUSEPORT stays disabled, so a live listener still owns its address.
    allow_reuse_address = os.name != "nt"
    request_queue_size = 32

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, address, app):
        self.app = app
        self.capacity = threading.BoundedSemaphore(32)
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, Handler)

    def process_request(self, request, client_address):
        if not self.capacity.acquire(blocking=False):
            request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.capacity.release()


class Handler(CloneStudioRouteMixin, BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "VoiceChat"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(30)
        self.response_started = False
        self.generation = None

    def log_message(self, *_):
        pass

    @property
    def app(self):
        return self.server.app

    def headers_common(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; media-src 'self' blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        self.send_header("Connection", "close")
        self.close_connection = True

    def json_response(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.headers_common()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.response_started = True
        self.wfile.write(body)

    def authenticate(self):
        origin = self.headers.get("Origin")
        port = self.app.config["listen_port"]
        allowed = {f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}",
                   *self.app.config["allowed_origins"]}
        if origin is not None and origin not in allowed:
            raise APIError("This browser origin is not allowed; configure its exact trusted HTTPS origin", 403)
        header = self.headers.get("Authorization", "")
        expected = "Bearer " + self.app.config["access_token"]
        if len(header) > 4096 or not hmac.compare_digest(header.encode(), expected.encode()):
            raise APIError("Enter the VoiceChat access token", 401)

    def body(self, maximum):
        if self.headers.get("Transfer-Encoding") is not None:
            raise APIError("Chunked uploads are not supported", 411)
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1:
            raise APIError("Exactly one Content-Length is required", 411)
        try:
            length = int(lengths[0])
        except ValueError as exc:
            raise APIError("Invalid Content-Length", 400) from exc
        if not 0 < length <= maximum:
            raise APIError("Request body exceeds the configured limit or is empty", 413)
        result = self.rfile.read(length)
        if len(result) != length:
            raise APIError("Incomplete request body")
        return result

    def json_body(self, maximum=128 * 1024):
        if self.headers.get("Content-Type", "").split(";", 1)[0] != "application/json":
            raise APIError("Content-Type must be application/json", 415)
        raw = self.body(maximum)
        try:
            value = json.loads(raw)
        except (UnicodeError, ValueError) as exc:
            raise APIError("Invalid JSON request") from exc
        if not isinstance(value, dict):
            raise APIError("JSON body must be an object")
        return value

    def do_OPTIONS(self):
        self.json_response({"error": "Cross-origin API calls are disabled"}, 403)

    def do_GET(self):
        self.dispatch(self.get)

    def do_POST(self):
        self.dispatch(self.post)

    def dispatch(self, function):
        started = time.monotonic()
        request_id = uuid.uuid4().hex
        outcome = "ok"
        try:
            function()
        except (APIError, AssetError, BackendError, ConversationError, PersonaError, ProfileError, PronunciationError,
                RetentionError, StudioError, VocalPaletteError) as exc:
            outcome = type(exc).__name__
            if not self.response_started:
                self.json_response({"error": str(exc), "request_id": request_id},
                                   getattr(exc, "status", 409 if isinstance(exc, Cancelled) else 400))
            else:
                self.close_connection = True  # A truncated chunked body remains a transport error.
        except (BrokenPipeError, ConnectionError, TimeoutError) as exc:
            outcome = type(exc).__name__
            self.close_connection = True
        except Exception as exc:
            outcome = type(exc).__name__
            if not self.response_started:
                self.json_response({"error": "The request could not be completed; inspect local service diagnostics",
                                    "request_id": request_id}, 500)
            else:
                self.close_connection = True
        finally:
            # Prompt text, transcripts, credentials and reference audio are intentionally absent.
            record = {"event": "http_request", "request_id": request_id, "method": self.command,
                      "route": urlsplit(self.path).path[:160], "outcome": outcome,
                      "elapsed_ms": round((time.monotonic() - started) * 1000, 3)}
            if self.generation:
                record["generation_id"] = self.generation
            print(json.dumps(record), file=sys.stderr, flush=True)

    def send_file(self, path, name=None):
        size = path.stat().st_size
        self.send_response(200)
        self.headers_common()
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(size))
        if name:
            self.send_header("Content-Disposition", 'attachment; filename="' + name + '"')
        self.end_headers()
        self.response_started = True
        with path.open("rb") as stream:
            shutil.copyfileobj(stream, self.wfile)

    def get(self):
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == "/health":
            return self.json_response({"application": "voicechat", "status": "ok", "version": __version__,
                                       "readiness": {"application": True, "backends": "not_probed"}})
        if path in STATIC_ROUTES:
            return self.send_file(STATIC / STATIC_ROUTES[path])
        self.authenticate()
        if path == "/api/status":
            c = self.app.config
            qualification = configured_qualification(c)
            return self.json_response({"version": __version__, "stage": "application foundation",
                "capabilities": {"chat_configured": bool(c["llm"]["base_url"] and c["llm"]["model"]),
                                 "read_only_voice_tools": c["llm"]["read_only_voice_tools"],
                                 "allow_session_voice_writes": c["llm"]["allow_session_voice_writes"],
                                 "tts_configured": bool(c["tts"]["base_url"]),
                                 "tts_pins_configured": bool(c["tts"]["runtime_id"] and c["tts"]["model_revision"]),
                                 "stt_configured": bool(c["stt"]["base_url"]),
                                 "voice_cloning": self.app.clone_studio.ready, "streaming_pcm_playback": True,
                                 "streaming_llm_segments": bool(c["llm"]["base_url"] and c["llm"]["model"] and c["llm"]["strict_json_schema"]),
                                 "automatic_turn_detection": bool(c["stt"]["base_url"]),
                                 "full_duplex": False, "automatic_cleanup": False,
                                 "permanent_removal": self.app.assets.permanent_removal_supported,
                                 "audio_tools": bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))},
                "llm": {"configured_model": c["llm"]["model"] or None,
                        "roles": ["conversation", "delivery"] + (["tool planning"] if c["llm"]["read_only_voice_tools"] else []),
                        "qualification": qualification["summary"], "qualification_by_role": qualification["roles"],
                        "automatic_fallback": False},
                "voice": c["tts"]["voice"], "sample_rate": c["tts"]["sample_rate"],
                "max_upload_bytes": c["max_upload_bytes"], "max_audio_seconds": c["max_audio_seconds"]})
        if path == "/api/llm/models":
            if parsed.query:
                raise APIError("Model discovery uses only the administrator-configured endpoint")
            if not self.app.config["llm"]["base_url"]:
                raise APIError("Configure the local LLM endpoint before requesting its model list", 503)
            with self.app.request(uuid.uuid4().hex, self.app.media_gate) as token:
                try:
                    inventory = runtime_models(self.app.config, token)
                except BackendError as exc:
                    raise APIError(str(exc), 502) from exc
                except (OSError, HTTPException) as exc:
                    raise APIError("The configured LLM endpoint could not provide its model list", 502) from exc
            return self.json_response(inventory)
        if path == "/api/assets":
            return self.json_response(self.app.assets.inventory())
        if path == "/api/conversations":
            return self.json_response(self.app.conversations.list("local-owner"))
        if path.startswith("/api/clone-studio/"):
            result = self.clone_studio_get(path)
            if result is not None:
                return self.json_response(result)
        pieces = path.strip("/").split("/")
        if pieces == ["api", "pronunciation"]:
            return self.json_response(self.app.lexicon.get())
        if pieces[:2] == ["api", "voice-personas"]:
            return self.persona_request(pieces[2:])
        if pieces == ["api", "vocal-palette"]:
            return self.json_response(self.app.palette.list())
        if pieces[:2] == ["api", "studio"]:
            if len(pieces) == 2:
                return self.json_response(self.app.studio.list())
            if len(pieces) == 3:
                return self.json_response(self.app.studio.status(pieces[2]))
        if pieces[:2] == ["api", "voice-profiles"]:
            return self.profile_request(pieces[2:])
        if len(pieces) == 4 and pieces[:2] == ["api", "assets"] and pieces[3] == "export":
            fmt = parse_qs(parsed.query).get("format", ["native"])[0]
            with tempfile.TemporaryDirectory(prefix="export-", dir=self.app.assets.root / "tmp") as work:
                output = self.app.assets.export(pieces[2], fmt, work)
                return self.send_file(output, output.name)
        raise APIError("Endpoint not found", 404)

    def persona_request(self, parts, data=None):
        store = self.app.personas
        if data is None:
            if not parts:
                return self.json_response(store.list())
            if len(parts) == 1:
                return self.json_response(store.get(unquote(parts[0])))
            if len(parts) == 2 and parts[1] == "history":
                return self.json_response(store.history(unquote(parts[0])))
        elif not parts:
            if not {"name", "profile_id", "profile_revision"} <= data.keys() or set(data) - {
                    "name", "description", "personality", "profile_id", "profile_revision"}:
                raise APIError("Persona creation requires a name and an exact saved profile revision")
            return self.json_response(store.create(**data), 201)
        elif len(parts) == 1:
            if "expected_revision" not in data or set(data) - {"name", "description", "personality", "expected_revision"}:
                raise APIError("Persona edits require the expected revision and preference fields")
            return self.json_response(store.update(unquote(parts[0]), **data))
        elif len(parts) == 2 and parts[1] == "restore":
            if set(data) != {"revision", "expected_revision"}:
                raise APIError("Restoring a persona requires the expected and target revisions")
            return self.json_response(store.restore(unquote(parts[0]), **data))
        raise APIError("Persona endpoint not found", 404)

    def pronunciation_request(self, operation, data):
        store = self.app.lexicon
        if operation == "preview" and set(data) in ({"text"}, {"text", "source", "replacement"}):
            return self.json_response(store.preview(**data))
        if operation == "add" and set(data) == {"expected_revision", "source", "replacement"}:
            return self.json_response(store.add(**data), 201)
        if operation == "remove" and set(data) == {"expected_revision", "rule_id"}:
            return self.json_response(store.remove(**data))
        if operation == "enable" and set(data) == {"expected_revision", "enabled"}:
            return self.json_response(store.set_enabled(**data))
        raise APIError("Invalid pronunciation operation or fields")

    def selected_profile(self, identifier, revision, token):
        profile = self.app.profiles.get(identifier, runtime_voices(self.app.config, token))
        if (profile["revision"] != revision or profile["runtime_status"] != "listed" or
                profile["provenance_status"] != "current"):
            raise APIError("The selected profile changed or is unavailable on the current speech backend", 409)
        return profile

    def profile_request(self, parts, data=None):
        store = self.app.profiles
        if len(parts) == 2 and parts[1] == "history" and data is None:
            return self.json_response({"revisions": store.history(unquote(parts[0]))})
        if len(parts) > 1 and not (len(parts) == 2 and parts[1] == "restore" and data is not None):
            raise APIError("Profile endpoint not found", 404)
        with self.app.request(uuid.uuid4().hex, self.app.media_gate) as token:
            voices = runtime_voices(self.app.config, token)
        if data is None:
            if not parts:
                return self.json_response({"profiles": store.list(voices)})
            return self.json_response(store.get(unquote(parts[0]), voices))
        if not parts:
            if set(data) - {"name", "voice", "description", "tags"} or not {"voice", "name"} <= data.keys():
                raise APIError("Profile creation requires a preset voice and name, with optional description and tags")
            return self.json_response(store.create(data["voice"], data["name"], voices,
                                      description=data.get("description"), tags=data.get("tags")), 201)
        item_id = unquote(parts[0])
        if len(parts) == 2:
            if set(data) != {"expected_revision", "revision"}:
                raise APIError("Restore requires expected_revision and revision")
            return self.json_response(store.restore(item_id, data["expected_revision"], data["revision"], voices))
        if "expected_revision" not in data or set(data) - {"expected_revision", "name", "description", "tags"}:
            raise APIError("Update requires expected_revision and profile label changes")
        revision = data.pop("expected_revision")
        return self.json_response(store.update(item_id, revision, voices, **data))

    def palette_request(self, parts, data):
        if len(parts) == 2 and parts[1] == "remove" and not data:
            self.app.palette.remove(parts[0])
            return self.json_response({"removed": True})
        creating = not parts
        if not creating and not (len(parts) == 2 and parts[1] == "resolve"):
            raise APIError("Vocal palette endpoint not found", 404)
        fields = {"profile_id", "profile_revision"}
        if creating:
            fields.update(("event", "asset_id", "grant"))
        if set(data) != fields:
            raise APIError("Supply the selected profile revision and only the fields required by this operation")
        with self.app.request(uuid.uuid4().hex, self.app.media_gate) as token:
            profile = self.selected_profile(data["profile_id"], data["profile_revision"], token)
            tts = self.app.config["tts"]
            pins = {"item_id": profile["item_id"], "revision": profile["revision"],
                    "runtime_id": tts["runtime_id"], "model_revision": tts["model_revision"]}
            if creating:
                result = self.app.palette.add(data["event"], data["asset_id"], pins, data["grant"])
                return self.json_response(result, 201)
            return self.json_response(self.app.palette.resolve(parts[0], pins))

    def post(self):
        self.authenticate()
        path = urlsplit(self.path).path
        if path == "/api/assets/import-pack":
            if self.headers.get("Content-Type", "").split(";", 1)[0] != "application/octet-stream":
                raise APIError("Content-Type must be application/octet-stream", 415)
            limit = self.app.config["max_upload_bytes"]
            body = self.body(limit + 64 * 1024 + 1024)
            consent = self.headers.get("X-Consent-Declared") == "true"
            with self.app.request(uuid.uuid4().hex, self.app.media_gate):
                result = self.app.assets.import_pack(body, limit, consent=consent)
            return self.json_response(result, 201)
        if path == "/api/assets":
            body = self.body(self.app.config["max_upload_bytes"])
            filename = unquote(self.headers.get("X-Filename", "upload.wav"))[:200]
            kind = self.headers.get("X-Asset-Kind", "reference")
            consent = self.headers.get("X-Consent-Declared", "false") == "true"
            with self.app.request(uuid.uuid4().hex, self.app.media_gate):
                return self.json_response(self.app.assets.import_audio(body, filename, kind, consent=consent), 201)
        if path == "/api/transcribe":
            identifier = generation_id({"generation_id": self.headers.get("X-Generation-ID", "")})
            self.generation = identifier
            filename = unquote(self.headers.get("X-Filename", "recording.webm"))[:200]
            body = self.body(self.app.config["max_upload_bytes"])
            with self.app.request(identifier, self.app.media_gate) as token:
                with tempfile.TemporaryDirectory(prefix="stt-", dir=self.app.assets.root / "tmp") as work:
                    wav = self.app.assets.stt_wav(body, Path(filename).suffix.lower(), work)
                    token.check()
                    text = transcribe(self.app.config, wav, token)
            return self.json_response({"text": text, "generation_id": identifier})
        if path == "/api/conversations" or path.startswith("/api/conversations/"):
            data = self.json_body(2 * 1024 * 1024)
            store = self.app.conversations
            if path == "/api/conversations":
                return self.json_response(store.create("local-owner", data), 201)
            if path == "/api/conversations/search" and set(data) == {"query"}:
                return self.json_response(store.search("local-owner", data["query"]))
            if path == "/api/conversations/load" and set(data) == {"conversation_id"}:
                return self.json_response(store.load("local-owner", data["conversation_id"]))
            if path == "/api/conversations/update" and set(data) in (
                    {"conversation_id", "expected_revision", "turns"},
                    {"conversation_id", "expected_revision", "turns", "title"}):
                identifier = data.pop("conversation_id")
                revision = data.pop("expected_revision")
                return self.json_response(store.update("local-owner", identifier, revision, data))
            if path == "/api/conversations/delete" and set(data) == {"conversation_id", "expected_revision", "confirmed"}:
                return self.json_response(store.delete("local-owner", **data))
            raise APIError("Invalid conversation operation or fields")
        data = self.json_body(512 * 1024 if path in {"/api/chat", "/api/generations"} else 128 * 1024)
        if path == "/api/references/trim":
            required = {"reference_id", "source_sha256", "start_sample", "end_sample", "consent"}
            if set(data) not in (required, required | {"transcript"}):
                raise APIError("Select a reference, its checksum and an explicitly consented sample range")
            self.json_response({"status": "created", "reference": trim_reference(self.app.assets, **data)}, 201)
            return
        if path == "/api/retention/preview":
            if set(data) != {"age_days"}:
                raise APIError("Preview requires only an age in days")
            return self.json_response(self.app.retention.preview(data["age_days"]))
        if path == "/api/retention/trash":
            if set(data) != {"plan_id", "confirmation"}:
                raise APIError("Use the plan and confirmation from a fresh retention preview")
            return self.json_response(self.app.retention.move_to_trash(data["plan_id"], data["confirmation"]))
        if path == "/api/clone-studio/connect":
            if data:
                raise APIError("Connecting the configured Base backend takes no arguments")
            with self.app.request(uuid.uuid4().hex, self.app.tts_gate):
                return self.json_response(self.app.clone_studio.start())
        if path.startswith("/api/clone-studio/") and path != "/api/clone-studio/speak":
            result = self.clone_studio_post(path, data)
            if result is None:
                raise APIError("Clone Studio endpoint not found", 404)
            return self.json_response(*result)
        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[:2] == ["api", "pronunciation"]:
            return self.pronunciation_request(parts[2], data)
        if parts[:2] == ["api", "voice-personas"]:
            return self.persona_request(parts[2:], data)
        if parts[:2] == ["api", "vocal-palette"]:
            return self.palette_request(parts[2:], data)
        if parts[:2] == ["api", "voice-profiles"]:
            return self.profile_request(parts[2:], data)
        if parts[:2] == ["api", "studio"]:
            if len(parts) == 2:
                if not self.app.config["tts"]["runtime_id"] or not self.app.config["tts"]["model_revision"]:
                    raise APIError("Set the TTS runtime ID and model revision before creating a durable job", 503)
                voice = string(data, "voice", 120)
                with self.app.request(uuid.uuid4().hex, self.app.media_gate) as token:
                    if voice not in runtime_voices(self.app.config, token):
                        raise APIError("Select a preset listed by the configured speech backend", 400)
                return self.json_response(self.app.studio.create(data), 201)
            if len(parts) == 4 and parts[3] in {"resume", "stop", "delete"}:
                if data:
                    raise APIError("Job control accepts an empty object")
                studio = self.app.studio
                action = {"resume": studio.resume, "stop": studio.stop, "delete": studio.delete}[parts[3]]
                return self.json_response(action(parts[2]))
            raise APIError("Generation Studio endpoint not found", 404)
        if path == "/api/references/inspect":
            if set(data) != {"reference_id"}:
                raise APIError("Reference inspection requires only a reference_id")
            reference_id = string(data, "reference_id", 32)
            with self.app.request(uuid.uuid4().hex, self.app.media_gate):
                result = inspect_reference(self.app.assets, reference_id)
            return self.json_response(result)
        if path == "/api/session-voice":
            if data:
                raise APIError("Session creation accepts an empty object")
            return self.json_response(self.app.session_voice.create(), 201)
        if path.startswith("/api/session-voice/"):
            identifier = session_identity(data)
            if not identifier:
                raise APIError("A server-issued session_id is required")
            if path == "/api/session-voice/get":
                if set(data) != {"session_id"}:
                    raise APIError("Session state request has invalid fields")
                state = self.app.session_voice.get(identifier)
                with self.app.request(uuid.uuid4().hex, self.app.media_gate) as token:
                    state["voices"] = self.app.session_voice.voices(identifier, token)
                return self.json_response(state)
            if path == "/api/session-voice/model-grant":
                if set(data) != {"session_id", "enabled"}:
                    raise APIError("Model grant request has invalid fields")
                return self.json_response(self.app.session_voice.set_model_write(identifier, data["enabled"]))
            if path == "/api/session-voice/reference-grant":
                if set(data) != {"session_id", "reference_id"}:
                    raise APIError("Reference grant request has invalid fields")
                reference_id = data["reference_id"]
                if reference_id is not None:
                    if not self.app.config["llm"]["read_only_voice_tools"]:
                        raise APIError("Model reference inspection is disabled", 409)
                    if not isinstance(reference_id, str):
                        raise APIError("A selected reference ID or null is required")
                    try:
                        asset = self.app.assets.read(reference_id)
                    except AssetError as exc:
                        raise APIError("Selected reference is unavailable", 404) from exc
                    if asset["kind"] != "reference" or asset.get("consent_declared") is not True:
                        raise APIError("Selected audio is not an authorized reference", 403)
                return self.json_response(self.app.session_voice.set_reference_grant(identifier, reference_id))
            if path in {"/api/session-voice/persona-activate", "/api/session-voice/persona-deactivate"}:
                if set(data) != {"session_id", "persona_id", "revision", "expected_revision", "idempotency_key"}:
                    raise APIError("Select the exact persona and session revisions")
                target = string(data, "persona_id", 128)
                revision = string(data, "revision", 128)
                mutation = (string(data, "expected_revision", 128), string(data, "idempotency_key", 128),
                            {"voice.session.write"})
                if path.endswith("/persona-deactivate"):
                    return self.json_response(self.app.session_voice.deactivate_persona(
                        identifier, target, revision, *mutation))
                with self.app.request(uuid.uuid4().hex, self.app.media_gate) as token:
                    snapshot = self.app.personas.resolve_for_activation(target, runtime_voices(self.app.config, token))
                    if snapshot["revision"] != revision:
                        raise APIError("Persona changed; refresh before activating it", 409)
                    return self.json_response(self.app.session_voice.activate_persona(identifier, snapshot, *mutation))
            if path == "/api/session-voice/profile":
                if set(data) != {"session_id", "profile_id", "profile_revision", "expected_revision", "idempotency_key"}:
                    raise APIError("Profile selection requires an exact profile and session revision")
                with self.app.request(uuid.uuid4().hex, self.app.media_gate) as token:
                    profile = self.selected_profile(data["profile_id"], data["profile_revision"], token)
                    result = self.app.session_voice.select(
                        identifier, profile["voice"], string(data, "expected_revision", 128),
                        string(data, "idempotency_key", 128), {"voice.session.write"}, token)
                return self.json_response(result)
            if path == "/api/session-voice/select":
                if set(data) != {"session_id", "voice", "expected_revision", "idempotency_key"}:
                    raise APIError("Voice selection request has invalid fields")
                with self.app.request(uuid.uuid4().hex, self.app.media_gate) as token:
                    result = self.app.session_voice.select(
                        identifier, string(data, "voice", 120), string(data, "expected_revision", 128),
                        string(data, "idempotency_key", 128), {"voice.session.write"}, token)
                return self.json_response(result)
            if path == "/api/session-voice/reset":
                if set(data) != {"session_id", "target", "expected_revision", "idempotency_key"}:
                    raise APIError("Voice reset request has invalid fields")
                with self.app.request(uuid.uuid4().hex, self.app.media_gate) as token:
                    result = self.app.session_voice.reset(
                        identifier, string(data, "target", 32), string(data, "expected_revision", 128),
                        string(data, "idempotency_key", 128), {"voice.session.write"}, token)
                return self.json_response(result)
            raise APIError("Session voice endpoint not found", 404)
        if path == "/api/cancel":
            session_id = session_identity(data)
            result = self.app.cancel(generation_id(data))
            if session_id:
                self.app.session_voice.forget_snapshot(session_id, result["generation_id"])
            return self.json_response(result)
        if path == "/api/voice-tools":
            if (set(data) not in ({"name", "arguments"}, {"name", "arguments", "session_id"})
                    or not isinstance(data["arguments"], dict)):
                raise APIError("A tool request requires name, arguments and optionally a session_id")
            identifier = session_identity(data)
            name = string(data, "name", 100)
            if not self.app.config["llm"]["read_only_voice_tools"]:
                raise APIError("Read-only voice tools are disabled", 409)
            with self.app.request(uuid.uuid4().hex, self.app.media_gate) as token:
                tools = VoiceTools(self.app.config, token, self.app.session_voice, identifier,
                                   assets=self.app.assets)
                result = tools.call(name, data["arguments"])
            return self.json_response(result)
        if path == "/api/generations":
            identifier = generation_id(data)
            self.generation = identifier
            message = string(data, "message", 4000)
            history = data.get("history", [])
            if not isinstance(history, list) or len(history) > 20:
                raise APIError("history must contain at most 20 messages")
            clean = []
            for item in history:
                if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
                    raise APIError("Invalid conversation history")
                clean.append({"role": item["role"], "content": string(item, "content", 4000)})
            if not self.app.config["llm"]["strict_json_schema"]:
                raise APIError("Incremental speech requires a configured strict JSON-schema LLM; use /api/chat and /api/speak for explicit turns", 409)
            session_id = session_identity(data)
            run = self.app.start_generation(identifier, session_id)

            def produce():
                sequence, total_text = 0, 0
                try:
                    grants = (self.app.session_voice.model_grants(session_id)
                              if session_id and self.app.config["llm"]["read_only_voice_tools"] else ())
                    for part in chat_segments(
                            self.app.config, message, clean, run.producer,
                            self.app.session_voice if session_id else None, session_id, grants, identifier,
                            self.app.assets, session_snapshot=run.voice_snapshot):
                        run.producer.check()
                        if part.get("type") == "complete":
                            with run.lock:
                                run.final_segment_id = sequence - 1
                            event = {"version": 1, "type": "complete", "generation_id": identifier,
                                     "segment_count": sequence, "spoken_text": part["spoken_text"],
                                     "delivery": {"instruction": part["delivery"]}}
                            with run.condition:
                                while run.pending_segments:
                                    run.producer.check()
                                    run.condition.wait(0.1)
                                run.events.put_nowait(("event", event))
                            return
                        text, delivery = part["spoken_text"], part["delivery"]
                        if (not isinstance(text, str) or not text.strip() or len(text) > 2000 or
                                not isinstance(delivery, dict) or not isinstance(delivery.get("instruction"), str) or
                                len(delivery["instruction"]) > 1000):
                            raise BackendError("LLM returned an invalid performance segment")
                        total_text += len(text)
                        if total_text > 4000:
                            raise BackendError("LLM returned invalid spoken_text")
                        event = {"version": 1, "type": "segment", "generation_id": identifier,
                                 "segment_id": sequence, "spoken_text": text,
                                 "delivery": {"instruction": delivery["instruction"]}}
                        with run.lock:
                            run.segments[sequence] = event
                        run.enqueue_segment(event)
                        sequence += 1
                    raise BackendError("LLM stream ended without terminal validation")
                except Cancelled:
                    with run.condition:
                        if not run.events.full():
                            run.events.put_nowait(("cancel", None))
                except Exception as exc:
                    failure = {"version": 1, "type": "failure", "generation_id": identifier,
                               "error": str(exc)[:1000]}
                    run.fail()
                    run.events.put_nowait(("event", failure))


            state = "cancelled"
            try:
                threading.Thread(target=produce, daemon=True).start()
                self.send_response(200)
                self.headers_common()
                self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.response_started = True
                wait_seconds = self.app.config["llm"]["timeout_seconds"]
                while True:
                    try:
                        kind, event = run.events.get(timeout=wait_seconds)
                    except queue.Empty:
                        run.fail()
                        kind, event = "event", {"version": 1, "type": "failure",
                            "generation_id": identifier, "error": "Generation made no progress before its deadline"}
                    if kind == "cancel":
                        state = "cancelled"
                        self.close_connection = True
                        return
                    line = json.dumps(event, ensure_ascii=False, allow_nan=False).encode() + b"\n"
                    with run.lock:
                        if run.state == "failed" and event["type"] == "segment":
                            run.segment_sent(event)
                            continue
                        if run.state != "active" and not (run.state == "failed" and event["type"] == "failure"):
                            raise Cancelled("Generation cancelled")
                        self.wfile.write(f"{len(line):x}\r\n".encode() + line + b"\r\n")
                        self.wfile.flush()
                    if event["type"] == "segment":
                        # Both queued segments may need synthesis and playback before the next event.
                        wait_seconds = 2 * self.app.config["tts"]["timeout_seconds"] + self.app.config["max_audio_seconds"]
                    if event["type"] in {"complete", "failure"}:
                        state = "failed" if event["type"] == "failure" else "complete"
                        break
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            finally:
                if state == "cancelled":
                    run.cancel()
                self.app.finish_generation(run, state)
            return
        if path == "/api/chat":
            identifier = generation_id(data)
            self.generation = identifier
            message = string(data, "message", 4000)
            history = data.get("history", [])
            if not isinstance(history, list) or len(history) > 20:
                raise APIError("history must contain at most 20 messages")
            clean = []
            for item in history:
                if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
                    raise APIError("Invalid conversation history")
                clean.append({"role": item["role"], "content": string(item, "content", 4000)})
            session_id = session_identity(data)
            snapshot = self.app.session_voice.snapshot(session_id, identifier) if session_id else None
            grants = (self.app.session_voice.model_grants(session_id)
                      if session_id and self.app.config["llm"]["read_only_voice_tools"] else ())
            try:
                with self.app.request(identifier, self.app.llm_gate) as token:
                    result = chat(self.app.config, message, clean, token,
                                  self.app.session_voice if session_id else None, session_id, grants, identifier,
                                  self.app.assets, session_snapshot=snapshot)
                result["generation_id"] = identifier
                return self.json_response(result)
            except Exception:
                if session_id and snapshot:
                    self.app.session_voice.forget_snapshot(session_id, identifier)
                raise
        if path in {"/api/speak", "/api/clone-studio/speak"}:
            identifier = generation_id(data)
            self.generation = identifier
            clone = path == "/api/clone-studio/speak"
            text = string(data, "text" if clone else "spoken_text", 4000)
            delivery = "" if clone else string(data, "delivery", 1000, default="")
            session_id = None if clone else session_identity(data)
            if clone and set(data) != {"generation_id", "text", "voice", "language"}:
                raise APIError("Clone speech accepts generation_id, text, voice and language only")
            segment_id = data.get("segment_id")
            if segment_id is None:
                run = None
                snapshot = self.app.session_voice.snapshot(session_id, identifier) if session_id else None
                voice = snapshot["voice"] if snapshot else string(data, "voice", 120, default=self.app.config["tts"]["voice"])
                ownership = self.app.request(identifier, self.app.tts_gate)
                if session_id:
                    ownership = self.app.snapshot_request(session_id, identifier, ownership)
                audio_limit = self.app.config["max_audio_seconds"] * 24000 * 2
            else:
                if type(segment_id) is not int or segment_id < 0:
                    raise APIError("segment_id must be a nonnegative integer")
                with self.app.lock:
                    run = self.app.generations.get(identifier)
                if run is None:
                    raise APIError("The generation is stale or was cancelled", 409)
                if run.session_id != session_id:
                    raise APIError("Speech session does not match its generation snapshot", 409)
                if session_id:
                    if run.voice_snapshot is None:
                        raise APIError("Generation has no voice snapshot", 409)
                    voice = run.voice_snapshot["voice"]
                else:
                    voice = string(data, "voice", 120, default=self.app.config["tts"]["voice"])
                with run.lock:
                    segment = run.segments.get(segment_id)
                    if not segment or text != segment["spoken_text"] or delivery != segment["delivery"]["instruction"]:
                        raise APIError("The speech request does not match its generation segment", 409)
                ownership = self.app.child_request(run, segment_id)
                with run.lock:
                    audio_limit = self.app.config["max_audio_seconds"] * 24000 * 2 - run.audio_bytes
            started = time.monotonic()
            with ownership as token:
                if clone:
                    response = self.clone_studio_speak(data, token)
                else:
                    rendered = self.app.lexicon.apply(text)
                    if len(rendered) > 4000:
                        raise APIError("Pronunciation substitutions exceed the speech text limit")
                    response = speech(self.app.config, rendered, delivery, token, voice)
                chunks = response.chunks(audio_limit)
                try:
                    first = next(chunks, None)
                    if not first:
                        raise BackendError("TTS returned no PCM audio")
                    first_pcm_ms = (time.monotonic() - started) * 1000
                    if run is None:
                        self.send_response(200)
                        self.headers_common()
                        self.send_header("Content-Type", "audio/pcm")
                        self.send_header("X-Sample-Rate", "24000")
                        self.send_header("X-Channels", "1")
                        self.send_header("X-Sample-Format", "s16le")
                        self.send_header("X-First-PCM-Ms", str(round(first_pcm_ms, 2)))
                        self.send_header("Transfer-Encoding", "chunked")
                        self.end_headers()
                    else:
                        with run.lock:
                            token.check()
                            self.send_response(200)
                            self.headers_common()
                            self.send_header("Content-Type", "audio/pcm")
                            self.send_header("X-Sample-Rate", "24000")
                            self.send_header("X-Channels", "1")
                            self.send_header("X-Sample-Format", "s16le")
                            self.send_header("X-First-PCM-Ms", str(round(first_pcm_ms, 2)))
                            self.send_header("Transfer-Encoding", "chunked")
                            self.end_headers()
                    self.response_started = True
                    total = 0
                    for part in self.prepend(first, chunks):
                        if run is None:
                            token.check()
                            self.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
                            self.wfile.flush()
                        else:
                            with run.lock:
                                token.check()
                                self.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
                                self.wfile.flush()
                                run.audio_bytes += len(part)
                        total += len(part)
                    if total % 2:
                        raise BackendError("TTS ended with an incomplete PCM sample")
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                    elapsed = time.monotonic() - started
                    seconds = total / 48000
                    print(json.dumps({"event": "tts_transport_complete", "generation_id": identifier,
                                      "first_pcm_ms": round(first_pcm_ms, 3), "transport_seconds": round(elapsed, 3),
                                      "audio_seconds": seconds, "transport_rtf": round(elapsed / seconds, 4),
                                      "scope": "server transport, not audible end-to-end latency"}), file=sys.stderr, flush=True)
                    return
                finally:
                    chunks.close()
                    response.close()
        if path == "/api/archive/preview":
            return self.json_response(self.app.assets.preview_purge(data.get("ids")))
        if path == "/api/archive/purge":
            return self.json_response(self.app.assets.purge(string(data, "plan_id", 32), string(data, "confirmation", 16)))
        pieces = path.strip("/").split("/")
        if len(pieces) == 4 and pieces[:2] == ["api", "assets"]:
            identifier, action = pieces[2:]
            if action == "pin":
                if type(data.get("pinned")) is not bool:
                    raise APIError("pinned must be boolean")
                return self.json_response(self.app.assets.pin(identifier, data["pinned"]))
            if action == "metadata":
                return self.json_response(self.app.assets.annotate(identifier, data))
            if action == "trash":
                return self.json_response(self.app.clone_studio.trash_source(identifier))
            if action == "restore":
                return self.json_response(self.app.assets.restore(identifier))
        raise APIError("Endpoint not found", 404)

    @staticmethod
    def prepend(first, rest):
        yield first
        yield from rest
