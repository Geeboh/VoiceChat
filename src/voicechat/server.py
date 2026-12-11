"""Loopback HTTP application; LAN TLS is supplied by the documented proxy."""
from __future__ import annotations

import contextlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from urllib.parse import parse_qs, unquote, urlsplit
import uuid

from . import __version__
from .assets import Assets, AssetError
from .backends import BackendError, Cancelled, RequestToken, StreamingUnsupported, chat, chat_segments, speech, transcribe
from .clone_studio import CloneStudio, CloneStudioRouteMixin


STATIC = Path(__file__).parent / "static"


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


class Application:
    def __init__(self, config):
        self.config = config
        self.assets = Assets(config["audio_dir"], config["max_audio_seconds"])
        self.clone_studio = CloneStudio(self.assets, config)
        self.active = {}
        self.cancelled = OrderedDict()
        self.lock = threading.RLock()
        self.tts_gate = threading.BoundedSemaphore(1)
        self.media_gate = threading.BoundedSemaphore(2)
        self.llm_gate = threading.BoundedSemaphore(2)

    @contextlib.contextmanager
    def request(self, identifier, gate=None, *, allow_parallel=False):
        if gate and not gate.acquire(blocking=False):
            raise APIError("The local backend is busy; wait for the active request or stop it", 409)
        token = RequestToken()
        try:
            with self.lock:
                now = time.monotonic()
                while self.cancelled:
                    oldest, expires = next(iter(self.cancelled.items()))
                    if expires > now:
                        break
                    del self.cancelled[oldest]
                if identifier in self.cancelled:
                    raise Cancelled()
                if identifier in self.active and not allow_parallel:
                    raise APIError("A request with this generation ID is already active", 409)
                self.active.setdefault(identifier, set()).add(token)
            try:
                yield token
            finally:
                token.cancel()
                with self.lock:
                    tokens = self.active.get(identifier)
                    if tokens:
                        tokens.discard(token)
                        if not tokens:
                            del self.active[identifier]
        finally:
            if gate:
                gate.release()

    def cancel(self, identifier):
        with self.lock:
            now = time.monotonic()
            while self.cancelled:
                oldest, expires = next(iter(self.cancelled.items()))
                if expires > now:
                    break
                del self.cancelled[oldest]
            self.cancelled[identifier] = now + 600
            self.cancelled.move_to_end(identifier)
            while len(self.cancelled) > 512:
                for oldest in self.cancelled:
                    if oldest not in self.active:
                        del self.cancelled[oldest]
                        break
                else:
                    break
            tokens = self.active.get(identifier, set())
            for token in tokens:
                token.cancel()
        return {"generation_id": identifier, "active_request_found": bool(tokens)}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Permit a supervised restart after closed HTTP connections enter TIME_WAIT.
    # SO_REUSEPORT stays disabled, so a live listener still owns its address.
    allow_reuse_address = True
    request_queue_size = 32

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

    def json_body(self):
        if self.headers.get("Content-Type", "").split(";", 1)[0] != "application/json":
            raise APIError("Content-Type must be application/json", 415)
        raw = self.body(128 * 1024)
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
        except (APIError, AssetError, BackendError) as exc:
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
        if path in {"/", "/static/app.js", "/static/style.css", "/static/continuous-turn.js",
                    "/static/clone-studio.js"}:
            return self.send_file(STATIC / {"/": "index.html", "/static/app.js": "app.js",
                "/static/style.css": "style.css", "/static/continuous-turn.js": "continuous-turn.js",
                "/static/clone-studio.js": "clone-studio.js"}[path])
        self.authenticate()
        clone_status = self.clone_studio_get(path)
        if clone_status is not None:
            return self.json_response(clone_status)
        if path == "/api/status":
            c = self.app.config
            return self.json_response({"version": __version__, "stage": "application foundation",
                "capabilities": {"chat_configured": bool(c["llm"]["base_url"] and c["llm"]["model"]),
                                 "tts_configured": bool(c["tts"]["base_url"]),
                                 "stt_configured": bool(c["stt"]["base_url"]),
                                 "voice_cloning": self.app.clone_studio.status()["ready"],
                                 "streaming_pcm_playback": True,
                                 "streaming_llm_segments": True, "full_duplex": False,
                                 "automatic_cleanup": False, "audio_tools": bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))},
                "voice": c["tts"]["voice"], "sample_rate": c["tts"]["sample_rate"],
                "max_upload_bytes": c["max_upload_bytes"], "max_audio_seconds": c["max_audio_seconds"]})
        if path == "/api/assets":
            return self.json_response(self.app.assets.inventory())
        pieces = path.strip("/").split("/")
        if len(pieces) == 4 and pieces[:2] == ["api", "assets"] and pieces[3] == "export":
            fmt = parse_qs(parsed.query).get("format", ["native"])[0]
            with tempfile.TemporaryDirectory(prefix="export-", dir=self.app.assets.root / "tmp") as work:
                output = self.app.assets.export(pieces[2], fmt, work)
                return self.send_file(output, output.name)
        raise APIError("Endpoint not found", 404)

    def post(self):
        self.authenticate()
        path = urlsplit(self.path).path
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
                    return self.json_response({"text": transcribe(self.app.config, wav, token), "generation_id": identifier})
        data = self.json_body()
        clone_result = self.clone_studio_post(path, data)
        if clone_result is not None:
            result, status = clone_result
            return self.json_response(result, status)
        if path == "/api/cancel":
            return self.json_response(self.app.cancel(generation_id(data)))
        if path == "/api/chat/segments":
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
            with self.app.request(identifier, self.app.llm_gate) as token:
                segments = chat_segments(self.app.config, message, clean, token)
                try:
                    try:
                        first = next(segments)
                    except StreamingUnsupported:
                        first = chat(self.app.config, message, clean, token)
                    self.send_response(200)
                    self.headers_common()
                    self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    self.response_started = True

                    def send_record(record):
                        body = json.dumps(record, ensure_ascii=False, allow_nan=False).encode() + b"\n"
                        self.wfile.write(f"{len(body):x}\r\n".encode() + body + b"\r\n")
                        self.wfile.flush()

                    if not first:
                        raise BackendError("LLM stream returned no speech segments")
                    for segment in self.prepend(first, segments):
                        token.check()
                        send_record({"type": "segment", **segment})
                    token.check()
                    send_record({"type": "done"})
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                except Cancelled:
                    raise
                except (BrokenPipeError, ConnectionResetError):
                    raise
                except Exception as exc:
                    if not self.response_started:
                        raise
                    print(json.dumps({"event": "chat_stream_failure", "generation_id": identifier,
                                      "error_type": type(exc).__name__}), file=sys.stderr, flush=True)
                    try:
                        send_record({"type": "error", "message": "The local reply stream ended unexpectedly"})
                        self.wfile.write(b"0\r\n\r\n")
                        self.wfile.flush()
                    except OSError:
                        pass
                finally:
                    segments.close()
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
            with self.app.request(identifier, self.app.llm_gate) as token:
                result = chat(self.app.config, message, clean, token)
                result["generation_id"] = identifier
                return self.json_response(result)
        if path in {"/api/speak", "/api/clone-studio/speak"}:
            identifier = generation_id(data)
            self.generation = identifier
            started = time.monotonic()
            with self.app.request(identifier, self.app.tts_gate, allow_parallel=True) as token:
                if path == "/api/speak":
                    text = string(data, "spoken_text", 4000)
                    delivery = string(data, "delivery", 1000, default="")
                    voice = string(data, "voice", 120, default=self.app.config["tts"]["voice"])
                    response = speech(self.app.config, text, delivery, token, voice)
                else:
                    response = self.clone_studio_speak(data, token)
                return self.stream_pcm(identifier, response, token, started, path)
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
                return self.json_response(self.app.assets.trash(identifier))
            if action == "restore":
                return self.json_response(self.app.assets.restore(identifier))
        raise APIError("Endpoint not found", 404)

    def stream_pcm(self, identifier, response, token, started, path):
        chunks = None
        try:
            chunks = response.chunks(self.app.config["max_audio_seconds"] * 24000 * 2)
            first = next(chunks, None)
            if not first:
                raise BackendError("TTS returned no PCM audio")
            first_pcm_ms = (time.monotonic() - started) * 1000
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
                token.check()
                self.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
                self.wfile.flush()
                total += len(part)
            if total % 2:
                raise BackendError("TTS ended with an incomplete PCM sample")
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
            elapsed = time.monotonic() - started
            seconds = total / 48000
            print(json.dumps({"event": "tts_transport_complete", "generation_id": identifier,
                              "backend": "clone_base" if path == "/api/clone-studio/speak" else "custom_voice",
                              "first_pcm_ms": round(first_pcm_ms, 3), "transport_seconds": round(elapsed, 3),
                              "audio_seconds": seconds, "transport_rtf": round(elapsed / seconds, 4),
                              "scope": "server transport, not audible end-to-end latency"}), file=sys.stderr, flush=True)
        finally:
            if chunks is not None:
                chunks.close()
            response.close()

    @staticmethod
    def prepend(first, rest):
        yield first
        yield from rest
