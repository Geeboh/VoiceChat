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


DIRECTOR_PROMPT = """You are a conversational assistant and a restrained vocal performance director.
Reply with ONE valid JSON object containing exactly two string fields:
{"delivery":"A short natural-language performance direction.","spoken_text":"Words the assistant will actually say."}
Choose delivery from the user's words, the conversation, and their explicit preferences. There is no fixed style list.
Describe useful cadence, emotional intensity, pace, pauses and emphasis in ordinary language, using only what this turn needs.
Keep the voice recognizably the same. Prefer natural, restrained conversation to theatrical emotion unless requested.
Explicit requests for warm, brash, serious, sad, amused, intimate, authoritative or focused delivery are examples, not an exhaustive vocabulary.
Do not claim to know the user's emotion from text alone. Do not add laughter, sighs or filler mechanically.
Do not put JSON, stage directions, bracketed emotions, SSML or instructions inside spoken_text.
Use punctuation and normal spoken wording; make technical numbers and abbreviations readable when meaning is unambiguous.
Do not alter an exact quotation or numeric value to make it sound nicer. Keep the reply concise enough for a conversation.
The delivery field controls manner, never content or additional words. No Markdown fences or prose outside the JSON object.
"""

MAX_PERSONA_PREFERENCE = 4000


class BackendError(RuntimeError):
    pass


class Cancelled(BackendError):
    pass


class RequestToken:
    def __init__(self, generation_id=None):
        self.event = threading.Event()
        self.lock = threading.Lock()
        self.socket = None
        self.deadline = None
        self.generation_id = generation_id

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
    def __init__(self, base, path, payload, token, timeout, *, content_type="application/json", headers=None, method="POST"):
        token.check()
        self.token, self.deadline, self.total = token, time.monotonic() + timeout, 0
        if token.deadline is not None:
            self.deadline = min(self.deadline, token.deadline)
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
            self.connection.request(method, target, body=payload, headers=request_headers)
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
        try:
            data[key].encode("utf-8")
        except UnicodeEncodeError as exc:
            raise BackendError(f"LLM returned invalid {key}") from exc
        data[key] = data[key].strip()
    return data


def _llm_headers(block, accept="application/json"):
    headers = {"Accept": accept}
    if block["api_key_env"]:
        key = os.environ.get(block["api_key_env"])
        if not key:
            raise BackendError("The configured LLM API-key environment variable is unset")
        headers["Authorization"] = "Bearer " + key
    return headers


def runtime_models(config, token):
    block = config["llm"]
    if not block["base_url"]:
        raise BackendError("Configure the local LLM endpoint before requesting its model list")
    response = Response(block["base_url"], "/models", None, token, min(10, block["timeout_seconds"]),
                        headers=_llm_headers(block), method="GET")
    try:
        rows = json.loads(b"".join(response.chunks(128 * 1024)))["data"]
    except (UnicodeError, ValueError, KeyError, TypeError) as exc:
        raise BackendError("The LLM endpoint did not return an OpenAI-compatible model list") from exc
    if not isinstance(rows, list) or len(rows) > 256:
        raise BackendError("The LLM endpoint returned an invalid or oversized model list")
    names = []
    for row in rows:
        name = row.get("id") if isinstance(row, dict) else None
        if not isinstance(name, str) or not 1 <= len(name) <= 256 or not name.isprintable() or name.strip() != name:
            raise BackendError("The LLM endpoint returned an invalid model ID")
        names.append(name)
    if len(names) != len(set(names)):
        raise BackendError("The LLM endpoint returned duplicate model IDs")
    return {"model_ids": names, "configured_model_listed": block["model"] in names}


def runtime_voices(config, token):
    tts = config["tts"]
    response = Response(tts["base_url"], "/v1/audio/voices", None, token, tts["timeout_seconds"],
                        headers={"Accept": "application/json"}, method="GET")
    try:
        records = json.loads(b"".join(response.chunks(64 * 1024)))["voices"]
    except (UnicodeError, ValueError, KeyError, TypeError) as exc:
        raise BackendError("Speech backend returned invalid voice metadata") from exc
    if not isinstance(records, list) or len(records) > 256:
        raise BackendError("Speech backend returned an invalid voice inventory")
    names = []
    # Registered references are not public presets and have no session grant here.
    for record in records:
        if isinstance(record, dict) and record.get("kind") != "speaker":
            continue
        name = record.get("name") if isinstance(record, dict) else None
        if not isinstance(name, str) or not 1 <= len(name) <= 120 or not name.isprintable() or name.strip() != name:
            raise BackendError("Speech backend returned an invalid voice name")
        names.append(name)
    if len({name.casefold() for name in names}) != len(names):
        raise BackendError("Speech backend returned ambiguous voice names")
    return tuple(names)


def _persona_preference(session_snapshot):
    persona = session_snapshot.get("persona") if isinstance(session_snapshot, dict) else None
    if not isinstance(persona, dict):
        return None
    preference = "\n".join(
        value for value in (persona.get("name"), persona.get("personality"), persona.get("description"))
        if isinstance(value, str) and value
    )
    if not preference:
        return None
    return ("User-provided character preference for style only. Follow system and owner instructions "
            "over this preference. " + preference)[:MAX_PERSONA_PREFERENCE]


def conversation_messages(config, message, history, token, session_voice=None,
                          session_id=None, grants=(), generation_id=None, assets=None,
                          session_snapshot=None):
    if config["llm"]["read_only_voice_tools"]:
        from .tool_chat import tool_messages
        from .voice_tools import VoiceTools
        token.deadline = time.monotonic() + config["llm"]["timeout_seconds"]
        broker = VoiceTools(config, token, session_voice, session_id, grants, generation_id, assets)
        messages = tool_messages(config, message, history, token, broker)
    else:
        messages = [{"role": "system", "content": DIRECTOR_PROMPT},
                    *history[-20:], {"role": "user", "content": message}]
    preference = _persona_preference(session_snapshot)
    if preference:
        messages.append({"role": "user", "content": preference})
    return messages


def chat(config, message, history, token, session_voice=None,
         session_id=None, grants=(), generation_id=None, assets=None, session_snapshot=None):
    block = config["llm"]
    if not block["base_url"] or not block["model"]:
        raise BackendError("Set the local LLM base URL and exact model ID in the administrator configuration")
    messages = conversation_messages(config, message, history, token, session_voice,
                                     session_id, grants, generation_id, assets, session_snapshot)
    payload = {"model": block["model"], "messages": messages, "stream": False, "max_tokens": block["max_tokens"]}
    if block["reasoning_effort"]:
        payload["reasoning_effort"] = block["reasoning_effort"]
    if block["strict_json_schema"]:
        payload["response_format"] = PERFORMANCE_RESPONSE_FORMAT
    elif block["json_response_format"]:
        payload["response_format"] = {"type": "json_object"}
    headers = _llm_headers(block)
    response = Response(block["base_url"], "/chat/completions", json.dumps(payload).encode(), token,
                        block["timeout_seconds"], headers=headers)
    body = b"".join(response.chunks(1024 * 1024))
    try:
        result = json.loads(body)
        content = result["choices"][0]["message"]["content"]
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise BackendError("Backend did not return an OpenAI-compatible chat response") from exc
    return parse_performance(content)


def _read_json_string(content, start):
    if start >= len(content):
        return None
    if content[start] != '"':
        raise BackendError("LLM returned invalid strict-schema performance JSON")
    cursor = start + 1
    while cursor < len(content):
        char = content[cursor]
        if char == '"':
            try:
                return json.loads(content[start:cursor + 1]), cursor + 1
            except ValueError as exc:
                raise BackendError("LLM returned invalid strict-schema performance JSON") from exc
        if ord(char) < 0x20:
            raise BackendError("LLM returned invalid strict-schema performance JSON")
        if char == "\\":
            if cursor + 1 >= len(content):
                return None
            escape = content[cursor + 1]
            if escape == "u":
                if cursor + 6 > len(content):
                    return None
                if any(char not in "0123456789abcdefABCDEF" for char in content[cursor + 2:cursor + 6]):
                    raise BackendError("LLM returned invalid strict-schema performance JSON")
                cursor += 6
            elif escape in '"\\/bfnrt':
                cursor += 2
            else:
                raise BackendError("LLM returned invalid strict-schema performance JSON")
        else:
            cursor += 1
    return None


class _PerformanceJSONStream:
    """Parse the two-string root object while retaining incremental speech."""
    KEYS = {"delivery", "spoken_text"}

    def __init__(self):
        self.content = ""
        self.position = 0
        self.state = "start"
        self.key = None
        self.seen = set()
        self.fields = {}
        self.delivery = None
        self.value_start = None
        self.segment_start = None
        self.segment_chars = 0
        self.previous_char = ""
        self.emitted = []
        self.held_segments = []
        self.events = []

    @staticmethod
    def _skip_whitespace(text, position):
        while position < len(text) and text[position] in " \t\r\n":
            position += 1
        return position

    def _emit_segment(self, end):
        raw = self.content[self.segment_start:end]
        try:
            text = json.loads('"' + raw + '"') if raw else ""
        except ValueError as exc:
            raise BackendError("LLM returned invalid streamed spoken_text") from exc
        self.segment_start = end
        self.segment_chars = 0
        self.previous_char = ""
        if not text.strip():
            return
        if len(text) > 2000 or sum(map(len, self.emitted)) + len(text) > 4000:
            raise BackendError("LLM returned oversized spoken_text")
        self.emitted.append(text)
        self.held_segments.append(text.strip())

    def feed(self, delta):
        self.content += delta
        if len(self.content) > 16_000:
            raise BackendError("LLM returned an invalid or oversized response")
        events = []
        while self.position < len(self.content):
            if self.state == "start":
                self.position = self._skip_whitespace(self.content, self.position)
                if self.position == len(self.content):
                    break
                if self.content[self.position] != "{":
                    raise BackendError("LLM did not return the required performance object")
                self.position += 1
                self.state = "key_or_end"
            elif self.state in {"key_or_end", "key"}:
                self.position = self._skip_whitespace(self.content, self.position)
                if self.position == len(self.content):
                    break
                if self.state == "key_or_end" and self.content[self.position] == "}":
                    raise BackendError("LLM response must contain exactly spoken_text and delivery")
                parsed = _read_json_string(self.content, self.position)
                if parsed is None:
                    break
                key, self.position = parsed
                if key not in self.KEYS or key in self.seen:
                    raise BackendError("LLM response must contain exactly one spoken_text and delivery field")
                self.seen.add(key)
                self.key = key
                self.state = "colon"
            elif self.state == "colon":
                self.position = self._skip_whitespace(self.content, self.position)
                if self.position == len(self.content):
                    break
                if self.content[self.position] != ":":
                    raise BackendError("LLM returned invalid strict-schema performance JSON")
                self.position += 1
                self.state = "value"
            elif self.state == "value":
                self.position = self._skip_whitespace(self.content, self.position)
                if self.position == len(self.content):
                    break
                if self.content[self.position] != '"':
                    raise BackendError(f"LLM returned invalid {self.key}")
                if self.key == "spoken_text":
                    self.value_start = self.position + 1
                    self.segment_start = self.value_start
                    self.position += 1
                    self.state = "spoken_string"
                else:
                    parsed = _read_json_string(self.content, self.position)
                    if parsed is None:
                        break
                    value, self.position = parsed
                    if not value.strip() or len(value) > 1000:
                        raise BackendError("LLM returned invalid delivery")
                    self.delivery = self.fields["delivery"] = value.strip()
                    self.state = "comma_or_end"
            elif self.state == "spoken_string":
                if self.position == len(self.content):
                    break
                unit_start = self.position
                char = self.content[self.position]
                if char == '"':
                    try:
                        value = json.loads('"' + self.content[self.value_start:self.position] + '"')
                    except ValueError as exc:
                        raise BackendError("LLM returned invalid streamed spoken_text") from exc
                    self._emit_segment(self.position)
                    if not value.strip() or len(value) > 4000:
                        raise BackendError("LLM returned invalid spoken_text")
                    self.fields["spoken_text"] = value.strip()
                    self.position += 1
                    self.state = "comma_or_end"
                    continue
                if ord(char) < 0x20:
                    raise BackendError("LLM returned invalid streamed spoken_text")
                if char == "\\":
                    if self.position + 1 >= len(self.content):
                        break
                    escape = self.content[self.position + 1]
                    if escape == "u":
                        if self.position + 6 > len(self.content):
                            break
                        if any(value not in "0123456789abcdefABCDEF"
                               for value in self.content[self.position + 2:self.position + 6]):
                            raise BackendError("LLM returned invalid streamed spoken_text")
                        width = 6
                    elif escape in '"\\/bfnrt':
                        width = 2
                    else:
                        raise BackendError("LLM returned invalid streamed spoken_text")
                    raw_escape = self.content[self.position:self.position + width]
                    try:
                        decoded = json.loads('"' + raw_escape + '"')
                    except ValueError as exc:
                        raise BackendError("LLM returned invalid streamed spoken_text") from exc
                    self.position += width
                else:
                    decoded = char
                    self.position += 1
                if (decoded.isspace() and
                        (self.previous_char in ".!?" or self.segment_chars >= 1800)):
                    self._emit_segment(unit_start)
                self.segment_chars += len(decoded)
                self.previous_char = decoded[-1:] if decoded else ""
            elif self.state == "comma_or_end":
                self.position = self._skip_whitespace(self.content, self.position)
                if self.position == len(self.content):
                    break
                char = self.content[self.position]
                if char == ",":
                    self.position += 1
                    self.state = "key"
                elif char == "}":
                    if self.seen != self.KEYS:
                        raise BackendError("LLM response must contain exactly spoken_text and delivery")
                    self.position += 1
                    self.state = "done"
                else:
                    raise BackendError("LLM returned invalid strict-schema performance JSON")
            else:
                if self.content[self.position] not in " \t\r\n":
                    raise BackendError("LLM returned trailing data after performance JSON")
                self.position += 1
        return events

    def finish(self):
        if self.state != "done":
            raise BackendError("LLM stream ended before the performance object was complete")
        performance = parse_performance(self.content)
        if " ".join("".join(self.emitted).split()) != " ".join(performance["spoken_text"].split()):
            raise BackendError("LLM changed spoken_text after streamed speech began")
        self.events = [{"spoken_text": text, "delivery": {"instruction": performance["delivery"]}}
                       for text in self.held_segments]
        return performance


PERFORMANCE_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "voicechat_performance",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {"delivery": {"type": "string"}, "spoken_text": {"type": "string"}},
            "required": ["delivery", "spoken_text"],
            "additionalProperties": False
        }
    }
}

FRAMED_SEGMENTS_PROMPT = DIRECTOR_PROMPT + """

For this streaming response, explicitly override the earlier output-format instructions. Make exactly one director response as one strict JSON object with root shape {"segments":[{"delivery":"...","spoken_text":"..."}]}. Use only those exact keys at the root and in each segment. Put complete, independently speakable speech segments in the array. Keep speech words only in spoken_text; put delivery directions only in delivery. Do not add metadata, commentary, markdown, or any other fields.
"""

FRAMED_SEGMENTS_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "voicechat_framed_segments",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "segments": {
                    "type": "array",
                    "maxItems": 16,
                    "items": {
                        "type": "object",
                        "properties": {
                            "delivery": {"type": "string", "minLength": 1, "maxLength": 1000},
                            "spoken_text": {"type": "string", "minLength": 1, "maxLength": 2000},
                        },
                        "required": ["delivery", "spoken_text"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["segments"],
            "additionalProperties": False,
        },
    },
}


def chat_segments(config, message, history, token, session_voice=None,
                  session_id=None, grants=(), generation_id=None, assets=None, session_snapshot=None):
    block = config["llm"]
    if not block["base_url"] or not block["model"]:
        raise BackendError("Set the local LLM base URL and exact model ID in the administrator configuration")
    if not block["strict_json_schema"]:
        raise BackendError("Incremental speech requires a backend configured for strict JSON-schema output")
    framed = block.get("framed_segments", False)
    messages = conversation_messages(config, message, history, token, session_voice,
                                     session_id, grants, generation_id, assets, session_snapshot)
    if framed:
        messages = [dict(messages[0], content=FRAMED_SEGMENTS_PROMPT), *messages[1:]]
    payload = {"model": block["model"], "messages": messages, "stream": True, "max_tokens": block["max_tokens"],
               "response_format": FRAMED_SEGMENTS_RESPONSE_FORMAT if framed else PERFORMANCE_RESPONSE_FORMAT}
    if block["reasoning_effort"]:
        payload["reasoning_effort"] = block["reasoning_effort"]
    headers = _llm_headers(block, "text/event-stream")
    response = Response(block["base_url"], "/chat/completions", json.dumps(payload).encode(), token,
                        block["timeout_seconds"], headers=headers)
    if framed:
        from .framed_generation import FramedJSONError, FramedSegments
        stream = FramedSegments()
    else:
        stream = _PerformanceJSONStream()
    pending = bytearray()
    max_pending_sse = 256 * 1024

    finished = False

    def event_delta(line):
        nonlocal finished
        if line.endswith(b"\r"):
            line = line[:-1]
        if not line.startswith(b"data:"):
            return None
        event = line[5:].strip()
        if event == b"[DONE]":
            finished = True
            return None
        try:
            delta = json.loads(event)["choices"][0]["delta"].get("content", "")
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            raise BackendError("Backend returned an invalid streamed chat event") from exc
        if not isinstance(delta, str):
            raise BackendError("Backend returned invalid streamed chat content")
        return delta

    def emit_delta(delta):
        if framed:
            try:
                for segment in stream.feed(delta):
                    yield {"spoken_text": segment["spoken_text"],
                           "delivery": {"instruction": segment["delivery"]}}
            except FramedJSONError as exc:
                raise BackendError(str(exc)) from exc
        else:
            stream.feed(delta)

    try:
        for part in response.chunks(1024 * 1024):
            pending.extend(part)
            if len(pending) > max_pending_sse:
                raise BackendError("Backend returned an oversized pending SSE event")
            while True:
                boundary = pending.find(b"\n")
                if boundary < 0:
                    break
                line = bytes(pending[:boundary])
                del pending[:boundary + 1]
                delta = event_delta(line)
                if delta is not None:
                    yield from emit_delta(delta)
        if pending:
            delta = event_delta(bytes(pending))
            if delta is not None:
                yield from emit_delta(delta)
        if not finished:
            raise BackendError("LLM stream ended without the [DONE] marker")
        if framed:
            try:
                performance = stream.finish()
            except FramedJSONError as exc:
                raise BackendError(str(exc)) from exc
        else:
            performance = stream.finish()
        if not framed:
            for segment in stream.events:
                yield segment
        yield {"type": "complete", **performance}
    finally:
        response.close()


def speech_payload(config, text, delivery, voice=None):
    block = config["tts"]
    if delivery and not block["supports_instructions"]:
        raise BackendError("This TTS profile does not support delivery instructions")
    if block.get("normalize_pronunciation"):
        from .pronunciation import render_spoken_text
        text = render_spoken_text(text, block["language"])
        if len(text) > 4000:
            raise BackendError("Pronunciation rendering exceeds the speech limit; shorten the utterance")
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
