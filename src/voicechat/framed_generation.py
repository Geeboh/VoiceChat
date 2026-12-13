"""Incremental, bounded parser for strictly framed speech segments."""
from __future__ import annotations

import json


class FramedJSONError(ValueError):
    pass


class FramedSegments:
    MAX_RESPONSE_CHARS = 1024 * 1024
    MAX_ROOT_KEY_CHARS = 64
    MAX_SEGMENTS = 16
    MAX_SEGMENT_TEXT = 2000
    MAX_TOTAL_TEXT = 4000
    MAX_DELIVERY = 1000
    MAX_INCOMPLETE_SEGMENT_CHARS = 24_000

    def __init__(self):
        self.decoder = json.JSONDecoder(object_pairs_hook=self._unique_object)
        self.content = ""
        self.position = 0
        self.total_chars = 0
        self.state = "root_start"
        self.segments = []
        self.total_text = 0

    @staticmethod
    def _unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise FramedJSONError("LLM returned duplicate JSON fields")
            result[key] = value
        return result

    def _root_key_end(self, start):
        limit = min(len(self.content), start + self.MAX_ROOT_KEY_CHARS + 1)
        cursor = start + 1
        while cursor < limit:
            char = self.content[cursor]
            if char == '"':
                return cursor + 1
            if char == "\\":
                cursor += 1
            cursor += 1
        if len(self.content) - start > self.MAX_ROOT_KEY_CHARS:
            raise FramedJSONError("LLM returned an oversized root key")
        return None

    def _segment_end(self, start):
        quoted = escaped = False
        limit = min(len(self.content), start + self.MAX_INCOMPLETE_SEGMENT_CHARS + 1)
        for cursor in range(start, limit):
            char = self.content[cursor]
            if quoted:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    quoted = False
            elif char == '"':
                quoted = True
            elif char == "}":
                if cursor + 1 - start > self.MAX_INCOMPLETE_SEGMENT_CHARS:
                    raise FramedJSONError("LLM returned an oversized speech segment")
                return cursor + 1
            elif char in "[{" and cursor != start:
                raise FramedJSONError("LLM segments cannot contain nested metadata")
        if len(self.content) - start > self.MAX_INCOMPLETE_SEGMENT_CHARS:
            raise FramedJSONError("LLM returned an oversized incomplete segment")
        return None

    def _validate_segment(self, value):
        if not isinstance(value, dict) or set(value) != {"delivery", "spoken_text"}:
            raise FramedJSONError("LLM segment must contain exactly spoken_text and delivery")
        text, delivery = value["spoken_text"], value["delivery"]
        if not isinstance(text, str) or not text.strip() or len(text) > self.MAX_SEGMENT_TEXT:
            raise FramedJSONError("LLM returned invalid spoken_text")
        if not isinstance(delivery, str) or not delivery.strip() or len(delivery) > self.MAX_DELIVERY:
            raise FramedJSONError("LLM returned invalid delivery")
        text, delivery = text.strip(), delivery.strip()
        try:
            text.encode("utf-8")
            delivery.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise FramedJSONError("LLM returned invalid Unicode in a segment") from exc
        total_text = self.total_text + len(text) + bool(self.segments)
        if total_text > self.MAX_TOTAL_TEXT:
            raise FramedJSONError("LLM returned oversized spoken_text")
        if len(self.segments) >= self.MAX_SEGMENTS:
            raise FramedJSONError("LLM returned too many speech segments")
        deliveries = [segment["delivery"] for segment in self.segments] + [delivery]
        total_delivery = (len(deliveries[0]) if all(value == deliveries[0] for value in deliveries)
                          else sum(map(len, deliveries)) + 3 * (len(deliveries) - 1))
        if total_delivery > self.MAX_DELIVERY:
            raise FramedJSONError("LLM returned oversized delivery instructions")
        self.total_text = total_text
        segment = {"spoken_text": text, "delivery": delivery}
        self.segments.append(segment)
        return segment

    def feed(self, delta):
        if not isinstance(delta, str):
            raise FramedJSONError("LLM returned invalid streamed content")
        self.total_chars += len(delta)
        if self.total_chars > self.MAX_RESPONSE_CHARS:
            raise FramedJSONError("LLM response exceeds the configured size limit")
        self.content += delta
        while self.position < len(self.content):
            if self.state == "root_start":
                self.position = self._whitespace(self.position)
                if self.position == len(self.content):
                    break
                if self.content[self.position] != "{":
                    raise FramedJSONError("LLM did not return the required framed-segments object")
                self.position += 1
                self.state = "root_key"
            elif self.state == "root_key":
                self.position = self._whitespace(self.position)
                if self.position == len(self.content):
                    break
                end = self._root_key_end(self.position)
                if end is None:
                    break
                try:
                    key = json.loads(self.content[self.position:end])
                except (ValueError, RecursionError) as exc:
                    raise FramedJSONError("LLM returned an invalid root key") from exc
                self.position = end
                if key != "segments":
                    raise FramedJSONError("LLM response must contain only segments")
                self.state = "root_colon"
            elif self.state == "root_colon":
                self.position = self._whitespace(self.position)
                if self.position == len(self.content):
                    break
                if self.content[self.position] != ":":
                    raise FramedJSONError("LLM returned invalid framed-segments JSON")
                self.position += 1
                self.state = "array_start"
            elif self.state == "array_start":
                self.position = self._whitespace(self.position)
                if self.position == len(self.content):
                    break
                if self.content[self.position] != "[":
                    raise FramedJSONError("LLM segments must be an array")
                self.position += 1
                self.state = "item_or_end"
            elif self.state in {"item_or_end", "item_required"}:
                self.position = self._whitespace(self.position)
                if self.position == len(self.content):
                    break
                if self.state == "item_or_end" and self.content[self.position] == "]":
                    self.position += 1
                    self.state = "root_end"
                    continue
                if self.content[self.position] != "{":
                    raise FramedJSONError("LLM segments must contain objects")
                end = self._segment_end(self.position)
                if end is None:
                    break
                try:
                    value, parsed_end = self.decoder.raw_decode(self.content, self.position)
                except (json.JSONDecodeError, RecursionError, FramedJSONError) as exc:
                    raise FramedJSONError("LLM returned an invalid speech segment") from exc
                if parsed_end != end:
                    raise FramedJSONError("LLM returned an invalid speech segment")
                segment = self._validate_segment(value)
                self.position = end
                self.state = "item_end"
                self._compact()
                yield segment
            elif self.state == "item_end":
                self.position = self._whitespace(self.position)
                if self.position == len(self.content):
                    break
                char = self.content[self.position]
                if char == ",":
                    self.position += 1
                    self.state = "item_required"
                elif char == "]":
                    self.position += 1
                    self.state = "root_end"
                else:
                    raise FramedJSONError("LLM returned invalid framed-segments JSON")
            elif self.state == "root_end":
                self.position = self._whitespace(self.position)
                if self.position == len(self.content):
                    break
                if self.content[self.position] != "}":
                    raise FramedJSONError("LLM response must contain only segments")
                self.position += 1
                self.state = "trailing"
            else:
                if self.content[self.position] not in " \t\r\n":
                    raise FramedJSONError("LLM returned trailing data after framed segments")
                self.position += 1
        self._compact()

    def _compact(self):
        if self.position:
            self.content = self.content[self.position:]
            self.position = 0

    def _whitespace(self, position):
        while position < len(self.content) and self.content[position] in " \t\r\n":
            position += 1
        return position

    def finish(self):
        if self.state != "trailing" or self.content.strip():
            raise FramedJSONError("LLM stream ended before framed-segments validation completed")
        if not self.segments:
            raise FramedJSONError("LLM returned no speech segments")
        text = " ".join(segment["spoken_text"] for segment in self.segments)
        deliveries = [segment["delivery"] for segment in self.segments]
        delivery = (deliveries[0] if all(value == deliveries[0] for value in deliveries)
                    else " / ".join(deliveries))
        return {"spoken_text": text, "delivery": delivery}
