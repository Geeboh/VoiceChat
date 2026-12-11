"""Small, bounded adapters for explicitly configured local HTTP backends."""
from __future__ import annotations

import http.client
import ipaddress
import json
import os
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit


DIRECTOR_GUIDANCE = """Choose delivery from the user's words, the conversation, and their explicit preferences. There is no fixed style list.
Describe useful cadence, emotional intensity, pace, pauses and emphasis in ordinary language, using only what this turn needs.
Keep the voice recognizably the same. Prefer natural, restrained conversation to theatrical emotion unless requested.
Explicit requests for warm, brash, serious, sad, amused, intimate, authoritative or focused delivery are examples, not an exhaustive vocabulary.
Do not claim to know the user's emotion from text alone. Do not add laughter, sighs or filler mechanically.
Do not put JSON, stage directions, bracketed emotions, SSML or instructions inside spoken_text.
Use punctuation and normal spoken wording; make technical numbers and abbreviations readable when meaning is unambiguous.
Do not alter an exact quotation or numeric value to make it sound nicer. Keep the reply concise enough for a conversation.

"""
DIRECTOR_OUTPUT_ENDING = "The delivery field controls manner, never content or additional words.\n"
DIRECTOR_PROMPT = (
    """You are a conversational assistant and a restrained vocal performance director.
Reply with ONE valid JSON object containing exactly two string fields:
{"spoken_text":"Words the assistant will actually say.","delivery":"A short natural-language performance direction."}
"""
    + DIRECTOR_GUIDANCE
    + DIRECTOR_OUTPUT_ENDING
    + "No Markdown fences or prose outside the JSON object.\n"
)
STREAMING_DIRECTOR_PROMPT = (
    """You are a conversational assistant and a restrained vocal performance director.
Reply with one complete JSON object per line, each containing exactly two string fields:
{"spoken_text":"One complete spoken phrase or sentence.","delivery":"A short natural-language performance direction."}
Each line is one speech segment. Do not split words or include prose, Markdown, or a final JSON wrapper.
Keep the total spoken_text to at most 4,000 characters and use no more than 32 lines.
"""
    + DIRECTOR_GUIDANCE
    + DIRECTOR_OUTPUT_ENDING
    + "No Markdown fences or prose outside the JSONL records.\n"
)


class BackendError(RuntimeError):
    pass


class StreamingUnsupported(BackendError):
    """The backend ignored streaming and requires the explicit-turn chat path."""


class Cancelled(BackendError):
    pass


class RequestToken:
    def __init__(self):
        self.event = threading.Event()
        self.lock = threading.Lock()
        self.socket = None

    def bind(self, sock):
        with self.lock:
            self.socket = sock
            if self.event.is_set() and sock:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def cancel(self):
        self.event.set()
        with self.lock:
            if self.socket:
                try:
                    self.socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def check(self):
        if self.event.is_set():
            raise Cancelled("Request cancelled")


def resolved_local_endpoint(base: str, suffix: str) -> tuple:
    p = urlsplit(base)
    if p.scheme not in {"http", "https"} or not p.hostname or p.username or p.password or p.query or p.fragment:
        raise BackendError("Configure a valid local HTTP(S) backend base URL")
    # No implicit cloud fallback. All resolved addresses must be local/private.
    try:
        addresses = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError as exc:
        raise BackendError("Cannot resolve the configured backend") from exc
    if not addresses or any(not (ipaddress.ip_address(a[4][0]).is_private or ipaddress.ip_address(a[4][0]).is_loopback) for a in addresses):
        raise BackendError("The foundation only connects to local/private backend addresses")
    return p, p.path.rstrip("/") + suffix, addresses


def local_endpoint(base: str, suffix: str) -> tuple:
    p, target, _ = resolved_local_endpoint(base, suffix)
    return p, target


class LocalConnection(http.client.HTTPConnection):
    """Connect to the addresses we checked, retaining the hostname for Host/TLS."""
    def __init__(self, parsed, addresses, token, deadline):
        self.secure = parsed.scheme == "https"
        self.default_port = 443 if self.secure else 80
        super().__init__(parsed.hostname, parsed.port or self.default_port, timeout=15)
        self.addresses, self.token, self.deadline = addresses, token, deadline

    def connect(self):
        failure = None
        for family, socktype, protocol, _, sockaddr in self.addresses:
            self.token.check()
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise BackendError("Backend exceeded the total request deadline")
            sock = socket.socket(family, socktype, protocol)
            try:
                sock.settimeout(min(remaining, 15))
                self.token.bind(sock)
                self.token.check()
                # sockaddr is the exact numeric result already validated above.
                # HTTPConnection(hostname).connect() would resolve it a second time.
                sock.connect(sockaddr)
                self.token.check()
                if self.secure:
                    sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)
                    self.token.bind(sock)
                    self.token.check()
                self.sock = sock
                return
            except OSError as exc:
                failure = exc
                sock.close()
                self.token.bind(None)
            except Exception:
                sock.close()
                self.token.bind(None)
                raise
        self.token.check()
        raise BackendError("Cannot connect to the configured local backend") from failure


class Response:
    def __init__(self, base, path, payload, token, timeout, *, content_type="application/json", headers=None):
        token.check()
        self.token, self.deadline, self.total = token, time.monotonic() + timeout, 0
        p, target, addresses = resolved_local_endpoint(base, path)
        self.connection = LocalConnection(p, addresses, token, self.deadline)
        self.response = None
        self.sock = None
        self.expected_bytes = None
        self.expired = threading.Event()
        # Socket timeouts alone restart on every successful header/body read.
        # This deadline also stops a peer that keeps sending tiny fragments.
        self.timer = threading.Timer(max(0.01, self.deadline - time.monotonic()), self.expire)
        self.timer.daemon = True
        request_headers = {"Content-Type": content_type, "Connection": "close"}
        request_headers.update(headers or {})
        try:
            self.timer.start()
            self.connection.connect()
            self.sock = self.connection.sock
            token.bind(self.sock)
            self.check()
            self.sock.settimeout(max(0.01, self.deadline - time.monotonic()))
            self.connection.request("POST", target, body=payload, headers=request_headers)
            self.response = self.connection.getresponse()
            self.check()
            if self.response.status != 200:
                raise BackendError(f"Backend returned HTTP {self.response.status}; inspect its local log")
            length = self.response.getheader("Content-Length")
            if length is not None:
                try:
                    self.expected_bytes = int(length)
                except ValueError as exc:
                    raise BackendError("Backend returned an invalid Content-Length") from exc
                if self.expected_bytes < 0:
                    raise BackendError("Backend returned an invalid Content-Length")
        except Exception as exc:
            self.close()
            if self.expired.is_set():
                raise BackendError("Backend exceeded the total request deadline") from exc
            raise

    def expire(self):
        self.expired.set()
        self.token.cancel()

    def check(self):
        if self.expired.is_set() or time.monotonic() >= self.deadline:
            raise BackendError("Backend exceeded the total request deadline")
        self.token.check()

    def chunks(self, limit):
        try:
            if self.expected_bytes is not None and self.expected_bytes > limit:
                raise BackendError("Backend response exceeds the configured size limit")
            while True:
                self.check()
                if self.response.isclosed() or (self.expected_bytes is not None and self.total == self.expected_bytes):
                    if self.expected_bytes is not None and self.total != self.expected_bytes:
                        raise BackendError("Backend response was truncated")
                    return
                remaining = self.deadline - time.monotonic()
                if remaining <= 0:
                    raise BackendError("Backend exceeded the total request deadline")
                self.sock.settimeout(remaining)
                part = self.response.read1(8192)
                self.check()
                if not part:
                    if self.expected_bytes is not None and self.total != self.expected_bytes:
                        raise BackendError("Backend response was truncated")
                    return
                self.total += len(part)
                if self.total > limit:
                    raise BackendError("Backend response exceeded the configured size limit")
                yield part
        finally:
            self.close()

    def close(self):
        self.timer.cancel()
        self.token.bind(None)
        if self.response:
            self.response.close()
        self.connection.close()


def parse_performance(content: str) -> dict:
    if not isinstance(content, str) or len(content) > 16_000:
        raise BackendError("LLM returned an invalid or oversized response")
    stripped = content.strip()
    if stripped.startswith("```json\n") and stripped.endswith("\n```"):
        stripped = stripped[8:-4]
    try:
        data = json.loads(stripped)
    except (ValueError, TypeError) as exc:
        raise BackendError("LLM did not return the required spoken_text/delivery JSON; no text was sent to speech") from exc
    if not isinstance(data, dict) or set(data) != {"spoken_text", "delivery"}:
        raise BackendError("LLM response must contain exactly spoken_text and delivery")
    for key, limit in (("spoken_text", 4000), ("delivery", 1000)):
        if not isinstance(data[key], str) or not data[key].strip() or len(data[key]) > limit:
            raise BackendError(f"LLM returned invalid {key}")
        data[key] = data[key].strip()
    return data


def chat(config, message, history, token):
    block = config["llm"]
    if not block["base_url"] or not block["model"]:
        raise BackendError("Set the local LLM base URL and exact model ID in the administrator configuration")
    messages = [{"role": "system", "content": DIRECTOR_PROMPT}]
    messages.extend(history[-20:])
    messages.append({"role": "user", "content": message})
    payload = {"model": block["model"], "messages": messages, "stream": False, "max_tokens": block["max_tokens"]}
    if block["reasoning_effort"]:
        payload["reasoning_effort"] = block["reasoning_effort"]
    if block["json_response_format"]:
        payload["response_format"] = {"type": "json_object"}
    headers = {}
    if block["api_key_env"]:
        key = os.environ.get(block["api_key_env"])
        if not key:
            raise BackendError("The configured LLM API-key environment variable is unset")
        headers["Authorization"] = "Bearer " + key
    response = Response(block["base_url"], "/chat/completions", json.dumps(payload).encode(), token,
                        block["timeout_seconds"], headers=headers)
    body = b"".join(response.chunks(1024 * 1024))
    try:
        result = json.loads(body)
        content = result["choices"][0]["message"]["content"]
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise BackendError("Backend did not return an OpenAI-compatible chat response") from exc
    return parse_performance(content)


def chat_segments(config, message, history, token):
    block = config["llm"]
    if not block["base_url"] or not block["model"]:
        raise BackendError("Set the local LLM base URL and exact model ID in the administrator configuration")
    messages = [{"role": "system", "content": STREAMING_DIRECTOR_PROMPT}]
    messages.extend(history[-20:])
    messages.append({"role": "user", "content": message})
    payload = {"model": block["model"], "messages": messages, "stream": True, "max_tokens": block["max_tokens"]}
    if block["reasoning_effort"]:
        payload["reasoning_effort"] = block["reasoning_effort"]
    headers = {}
    if block["api_key_env"]:
        key = os.environ.get(block["api_key_env"])
        if not key:
            raise BackendError("The configured LLM API-key environment variable is unset")
        headers["Authorization"] = "Bearer " + key
    response = Response(block["base_url"], "/chat/completions", json.dumps(payload).encode(), token,
                        block["timeout_seconds"], headers=headers)
    try:
        content_type = response.response.getheader("Content-Type", "")
        if content_type.split(";", 1)[0].strip().lower() != "text/event-stream":
            raise StreamingUnsupported("Backend returned a non-streaming response; use chat() for this turn")

        sse_buffer = bytearray()
        data_lines = []
        pending_record = ""
        spoken_total = 0
        segment_count = 0
        finished = False

        def dispatch(data):
            nonlocal pending_record, spoken_total, segment_count, finished
            if data == "[DONE]":
                finished = True
                return ()
            try:
                event = json.loads(data)
                content = event["choices"][0]["delta"].get("content", "")
            except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
                raise BackendError("Backend did not return an OpenAI-compatible streaming chat response") from exc
            if not isinstance(content, str):
                raise BackendError("Backend returned invalid streaming content")
            pending_record += content
            records = []
            while "\n" in pending_record:
                line, pending_record = pending_record.split("\n", 1)
                if line.endswith("\r"):
                    line = line[:-1]
                try:
                    line_size = len(line.encode("utf-8"))
                except UnicodeEncodeError as exc:
                    raise BackendError("LLM returned invalid UTF-8 performance JSON") from exc
                if line_size > 8 * 1024:
                    raise BackendError("LLM performance record exceeds the 8 KiB limit")
                if not line.strip():
                    continue
                performance = parse_performance(line)
                spoken_total += len(performance["spoken_text"])
                segment_count += 1
                if spoken_total > 4000:
                    raise BackendError("LLM response exceeds the 4,000-character spoken-text limit")
                if segment_count > 32:
                    raise BackendError("LLM response exceeds the 32-segment limit")
                records.append(performance)
            try:
                pending_size = len(pending_record.encode("utf-8"))
            except UnicodeEncodeError as exc:
                raise BackendError("LLM returned invalid UTF-8 performance JSON") from exc
            if pending_size > 8 * 1024:
                raise BackendError("LLM performance record exceeds the 8 KiB limit")
            return records

        def line_received(raw):
            if raw.endswith(b"\r"):
                raw = raw[:-1]
            try:
                line = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise BackendError("Backend returned invalid UTF-8 SSE data") from exc
            if not line:
                if not data_lines:
                    return ()
                data = "\n".join(data_lines)
                data_lines.clear()
                return dispatch(data)
            if line.startswith(":"):
                return ()
            field, separator, value = line.partition(":")
            if field == "data":
                data_lines.append(value[1:] if value.startswith(" ") else value)
            return ()

        for chunk in response.chunks(1024 * 1024):
            sse_buffer.extend(chunk)
            while True:
                try:
                    newline = sse_buffer.index(10)
                except ValueError:
                    break
                records = line_received(bytes(sse_buffer[:newline]))
                del sse_buffer[:newline + 1]
                yield from records
                if finished:
                    break
            if finished:
                break
        if sse_buffer and not finished:
            yield from line_received(bytes(sse_buffer))
        if data_lines and not finished:
            yield from dispatch("\n".join(data_lines))
        if pending_record.strip():
            raise BackendError("LLM ended with an incomplete performance record")
        if not finished:
            raise BackendError("LLM stream ended without the [DONE] marker")
    finally:
        response.close()


def speech_payload(config, text, delivery, voice=None):
    block = config["tts"]
    if delivery and not block["supports_instructions"]:
        raise BackendError("This TTS profile does not support delivery instructions")
    return {"input": text, "instructions": delivery, "voice": voice or block["voice"],
            "language": block["language"], "response_format": "pcm",
            "max_new_tokens": block["max_new_tokens"]}


def speech(config, text, delivery, token, voice=None):
    block = config["tts"]
    response = Response(block["base_url"], "/v1/audio/speech",
                        json.dumps(speech_payload(config, text, delivery, voice)).encode(), token,
                        block["timeout_seconds"], headers={"Accept": "audio/pcm"})
    mime = response.response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
    if mime not in {"audio/pcm", "application/octet-stream"}:
        response.close()
        raise BackendError("TTS did not return the expected raw PCM; refusing to play another format as audio")
    return response


def transcribe(config, wav, token):
    block = config["stt"]
    if not block["base_url"]:
        raise BackendError("Speech recognition is not configured")
    boundary = "VoiceChat" + os.urandom(16).hex()
    prefix = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"recording.wav\"\r\n"
              "Content-Type: audio/wav\r\n\r\n").encode()
    suffix = (f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"response_format\"\r\n\r\njson\r\n"
              f"--{boundary}\r\nContent-Disposition: form-data; name=\"language\"\r\n\r\n{block['language']}\r\n"
              f"--{boundary}--\r\n").encode()
    response = Response(block["base_url"], "/inference", prefix + wav + suffix, token,
                        block["timeout_seconds"], content_type="multipart/form-data; boundary=" + boundary)
    try:
        data = json.loads(b"".join(response.chunks(1024 * 1024)))
        text = data["text"]
    except (ValueError, KeyError, TypeError) as exc:
        raise BackendError("STT did not return a JSON text field") from exc
    if not isinstance(text, str) or len(text) > 4000:
        raise BackendError("STT response is invalid or too long")
    return text.strip()
