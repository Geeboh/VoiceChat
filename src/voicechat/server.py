"""Loopback HTTP application; LAN TLS is supplied by the documented proxy."""
from __future__ import annotations

import contextlib
from collections import OrderedDict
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
import queue
import threading
import time
from urllib.parse import parse_qs, unquote, urlsplit
import uuid

from . import __version__
from .assets import Assets, AssetError
from .backends import BackendError, Cancelled, RequestToken, chat, chat_segments, speech, transcribe
from .voice_tools import VoiceTools


STATIC = Path(__file__).parent / "static"

CANCELLED_ID_TTL = 60.0
CANCELLED_ID_LIMIT = 4096
# shortcut: cancellation IDs expire after 60 seconds or 4096 retained IDs; raise these bounds if request delivery can be delayed longer.


class Generation:
    def __init__(self, identifier):
        self.identifier = identifier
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


class Application:
    def __init__(self, config):
        self.config = config
        self.assets = Assets(config["audio_dir"], config["max_audio_seconds"])
        self.active = {}
        self.generations = {}
        self.lock = threading.RLock()
        self.tts_gate = threading.BoundedSemaphore(1)
        self.media_gate = threading.BoundedSemaphore(2)
        self.llm_gate = threading.BoundedSemaphore(2)
        self.cancelled_ids = OrderedDict()

    def _prune_cancelled_ids(self, now):
        while self.cancelled_ids:
            _, expiry = next(iter(self.cancelled_ids.items()))
            if expiry > now:
                break
            self.cancelled_ids.popitem(last=False)


    def start_generation(self, identifier):
        if not self.llm_gate.acquire(blocking=False):
            raise APIError("The local backend is busy; wait for the active request or stop it", 409)
        run = Generation(identifier)
        with self.lock:
            now = time.monotonic()
            self._prune_cancelled_ids(now)
            if (identifier in self.generations or identifier in self.active or
                    identifier in self.cancelled_ids):
                self.llm_gate.release()
                raise APIError("A request with this generation ID is already active or cancelled", 409)
            self.generations[identifier] = run
        return run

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


class Handler(BaseHTTPRequestHandler):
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
        if path in {"/", "/static/app.js", "/static/style.css"}:
            return self.send_file(STATIC / {"/": "index.html", "/static/app.js": "app.js", "/static/style.css": "style.css"}[path])
        self.authenticate()
        if path == "/api/status":
            c = self.app.config
            return self.json_response({"version": __version__, "stage": "application foundation",
                "capabilities": {"chat_configured": bool(c["llm"]["base_url"] and c["llm"]["model"]),
                                 "read_only_voice_tools": c["llm"]["read_only_voice_tools"],
                                 "tts_configured": bool(c["tts"]["base_url"]),
                                 "stt_configured": bool(c["stt"]["base_url"]),
                                 "voice_cloning": False, "streaming_pcm_playback": True,
                                 "streaming_llm_segments": bool(c["llm"]["base_url"] and c["llm"]["model"] and c["llm"]["json_response_format"]),
                                 "automatic_turn_detection": bool(c["stt"]["base_url"]),
                                 "full_duplex": False, "automatic_cleanup": False,
                                 "audio_tools": bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))},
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
        if path == "/api/cancel":
            return self.json_response(self.app.cancel(generation_id(data)))
        if path == "/api/voice-tools":
            if not self.app.config["llm"]["read_only_voice_tools"]:
                raise APIError("Read-only voice tools are disabled", 409)
            if set(data) != {"name", "arguments"} or not isinstance(data["arguments"], dict):
                raise APIError("A tool request requires name and arguments")
            name = string(data, "name", 100)
            with self.app.request(uuid.uuid4().hex, self.app.media_gate) as token:
                return self.json_response(VoiceTools(self.app.config, token).call(name, data["arguments"]))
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
            if not self.app.config["llm"]["json_response_format"]:
                raise APIError("Incremental speech requires a configured strict JSON-schema LLM; use /api/chat and /api/speak for explicit turns", 409)
            run = self.app.start_generation(identifier)

            def produce():
                sequence, total_text = 0, 0
                try:
                    for part in chat_segments(self.app.config, message, clean, run.producer):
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
            with self.app.request(identifier, self.app.llm_gate) as token:
                result = chat(self.app.config, message, clean, token)
                result["generation_id"] = identifier
                return self.json_response(result)
        if path == "/api/speak":
            identifier = generation_id(data)
            self.generation = identifier
            text = string(data, "spoken_text", 4000)
            delivery = string(data, "delivery", 1000, default="")
            voice = string(data, "voice", 120, default=self.app.config["tts"]["voice"])
            segment_id = data.get("segment_id")
            if segment_id is None:
                run = None
                ownership = self.app.request(identifier, self.app.tts_gate)
                audio_limit = self.app.config["max_audio_seconds"] * 24000 * 2
            else:
                if type(segment_id) is not int or segment_id < 0:
                    raise APIError("segment_id must be a nonnegative integer")
                with self.app.lock:
                    run = self.app.generations.get(identifier)
                if run is None:
                    raise APIError("The generation is stale or was cancelled", 409)
                with run.lock:
                    segment = run.segments.get(segment_id)
                    if not segment or text != segment["spoken_text"] or delivery != segment["delivery"]["instruction"]:
                        raise APIError("The speech request does not match its generation segment", 409)
                ownership = self.app.child_request(run, segment_id)
                with run.lock:
                    audio_limit = self.app.config["max_audio_seconds"] * 24000 * 2 - run.audio_bytes
            started = time.monotonic()
            with ownership as token:
                response = speech(self.app.config, text, delivery, token, voice)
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
                return self.json_response(self.app.assets.trash(identifier))
            if action == "restore":
                return self.json_response(self.app.assets.restore(identifier))
        raise APIError("Endpoint not found", 404)

    @staticmethod
    def prepend(first, rest):
        yield first
        yield from rest
