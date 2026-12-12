"""Incremental framed speech contract checks against a delayed local backend."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from voicechat.backends import BackendError, Cancelled, RequestToken, chat_segments
from voicechat.framed_generation import FramedJSONError, FramedSegments


class _Backend(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, suffix):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.prefix = '{"segments":[{"spoken_text":"First sentence.","delivery":"Calm."},'
        self.suffix = suffix
        self.first_sent = threading.Event()
        self.release_suffix = threading.Event()
        self.request = None


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_POST(self):
        backend = self.server
        backend.request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()
        self._sse(backend.prefix)
        backend.first_sent.set()
        backend.release_suffix.wait(4)
        if backend.suffix and not self._sse(backend.suffix):
            return
        try:
            done = b"data: [DONE]\n\n"
            self.wfile.write(f"{len(done):x}\r\n".encode() + done + b"\r\n")
            self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except OSError:
            pass

    def _sse(self, content):
        data = ("data: " + json.dumps({"choices": [{"delta": {"content": content}}]}) + "\n\n").encode()
        try:
            self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
            self.wfile.flush()
        except OSError:
            return False
        return True


def _config(port):
    return {"llm": {
        "base_url": f"http://127.0.0.1:{port}", "model": "fixture", "strict_json_schema": True,
        "framed_segments": True, "max_tokens": 256, "reasoning_effort": "", "api_key_env": "",
        "timeout_seconds": 5, "read_only_voice_tools": False,
    }}


class ParserTests(unittest.TestCase):
    def test_split_unicode_escape_and_surrogate_pair(self):
        parser = FramedSegments()
        parts = [
            '{"segments":[{"spoken_text":"Hi \\uD83D',
            '\\uDE03!","delivery":"Warm"}]}',
        ]
        emitted = [segment for part in parts for segment in parser.feed(part)]
        self.assertEqual(emitted, [{"spoken_text": "Hi 😃!", "delivery": "Warm"}])
        self.assertEqual(parser.finish(), {"spoken_text": "Hi 😃!", "delivery": "Warm"})

    def test_rejects_duplicate_unknown_and_legacy_root_fields(self):
        malformed = (
            '{"segments":[{"spoken_text":"Hi.","spoken_text":"No.","delivery":"Calm"}]}',
            '{"segments":[{"spoken_text":"Hi.","delivery":"Calm","metadata":"x"}]}',
            '{"spoken_text":"Hi.","delivery":"Calm"}',
            '{"segments":[{"spoken_text":"Hi.","delivery":"Calm"}],"metadata":true}',
        )
        for content in malformed:
            with self.subTest(content=content):
                parser = FramedSegments()
                with self.assertRaises(FramedJSONError):
                    list(parser.feed(content))

    def test_rejects_trailing_comma_nested_values_and_oversized_root_key(self):
        malformed = (
            '{"segments":[{"spoken_text":"Hi.","delivery":"Calm"},]}',
            '{"segments":[{"spoken_text":"Hi.","delivery":{"instruction":"Calm"}}]}',
            '{"' + "x" * 65 + '": []}',
        )
        for content in malformed:
            with self.subTest(content=content[:80]):
                with self.assertRaises(FramedJSONError):
                    list(FramedSegments().feed(content))

    def test_rejects_joined_transcript_and_delivery_over_limits(self):
        text = "x" * FramedSegments.MAX_SEGMENT_TEXT
        too_much_text = json.dumps({"segments": [
            {"spoken_text": text, "delivery": "Calm"} for _ in range(3)
        ]})
        with self.assertRaises(FramedJSONError):
            list(FramedSegments().feed(too_much_text))
        too_much_delivery = json.dumps({"segments": [
            {"spoken_text": "Hi.", "delivery": "x" * 600},
            {"spoken_text": "Hi.", "delivery": "y" * 600},
        ]})
        with self.assertRaises(FramedJSONError):
            list(FramedSegments().feed(too_much_delivery))

    def test_transport_bound(self):
        parser = FramedSegments()
        with self.assertRaises(FramedJSONError):
            list(parser.feed(" " * (FramedSegments.MAX_RESPONSE_CHARS + 1)))

    def test_emits_segment_before_parsing_later_bytes(self):
        parser = FramedSegments()
        feed = parser.feed('{"segments":[{"spoken_text":"First.","delivery":"Calm"},not-json')
        self.assertEqual(next(feed), {"spoken_text": "First.", "delivery": "Calm"})
        with self.assertRaises(FramedJSONError):
            next(feed)


class FramedChatTests(unittest.TestCase):
    def setUp(self):
        self.backend = _Backend('{"spoken_text":"Second sentence.","delivery":"Gentle"}]}')
        self.thread = threading.Thread(target=self.backend.serve_forever, daemon=True)
        self.thread.start()
        self.token = RequestToken()
        self.stream = chat_segments(_config(self.backend.server_port), "Hello", [], self.token)

    def tearDown(self):
        self.backend.release_suffix.set()
        self.stream.close()
        self.backend.shutdown()
        self.backend.server_close()
        self.thread.join(2)

    def test_delayed_backend_releases_first_segment_and_completes_transcript(self):
        result = []
        ready = threading.Event()

        def receive_first():
            result.append(next(self.stream))
            ready.set()

        reader = threading.Thread(target=receive_first)
        reader.start()
        self.assertTrue(self.backend.first_sent.wait(2))
        self.assertTrue(ready.wait(2), "first segment waited for final response bytes")
        self.assertEqual(result, [{"spoken_text": "First sentence.", "delivery": {"instruction": "Calm."}}])
        self.assertEqual(self.backend.request["response_format"]["json_schema"]["schema"]["required"], ["segments"])
        prompt = self.backend.request["messages"][0]["content"]
        self.assertIn("explicitly override", prompt)
        self.backend.release_suffix.set()
        reader.join(2)
        self.assertFalse(reader.is_alive())
        self.assertEqual(next(self.stream), {"spoken_text": "Second sentence.", "delivery": {"instruction": "Gentle"}})
        self.assertEqual(next(self.stream), {"type": "complete", "spoken_text": "First sentence. Second sentence.",
                                            "delivery": "Calm. / Gentle"})
        with self.assertRaises(StopIteration):
            next(self.stream)

    def test_malformed_legacy_object_never_emits_a_speech_segment(self):
        self.backend.prefix = '{"spoken_text":"Legacy output.","delivery":"Calm"}'
        self.backend.suffix = ""
        with self.assertRaises(BackendError):
            next(self.stream)

    def test_malformed_suffix_after_emission_fails_without_complete(self):
        self.backend.suffix = '"extra":true} trailing'
        self.assertEqual(next(self.stream)["spoken_text"], "First sentence.")
        self.backend.release_suffix.set()
        with self.assertRaises(BackendError):
            next(self.stream)

    def test_cancellation_after_emission_closes_generation(self):
        self.assertEqual(next(self.stream)["spoken_text"], "First sentence.")
        self.token.cancel()
        with self.assertRaises(Cancelled):
            next(self.stream)


if __name__ == "__main__":
    unittest.main()
