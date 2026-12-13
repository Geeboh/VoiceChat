"""Offline contracts for the bounded native tool-call adapter."""
import contextlib
import copy
import io
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from voicechat.backends import BackendError, Cancelled, RequestToken
from voicechat.config import DEFAULTS
from voicechat.tool_chat import MAX_CALLS, MAX_ROUNDS, tool_messages


class Broker:
    def __init__(self):
        self.calls = []

    def definitions(self):
        return [{"type": "function", "function": {"name": "lookup", "description": "Read facts",
                "parameters": {"type": "object", "properties": {"term": {"type": "string"}},
                               "required": ["term"], "additionalProperties": False}}}]

    def call(self, name, args):
        self.calls.append((name, args))
        return {"found": args["term"]}


def completion(tool_calls=None, content="planning text"):
    message = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {"choices": [{"message": message}]}


def tool_call(call_id="call_1", arguments='{"term":"cats"}', name="lookup"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


class ToolChatTests(unittest.TestCase):
    def setUp(self):
        self.config = copy.deepcopy(DEFAULTS)
        self.config["llm"].update({"read_only_voice_tools": True, "base_url": "http://127.0.0.1:9000",
                                   "model": "exact-checkpoint", "reasoning_effort": "high",
                                   "api_key_env": ""})
        self.token = RequestToken()
        self.token.deadline = time.monotonic() + 30
        self.broker = Broker()
        self.responses = []
        self.requests = []

        def response(_base, _path, payload, token, timeout, **options):
            self.requests.append((json.loads(payload), token, timeout, options))
            body = json.dumps(self.responses.pop(0)).encode()
            return type("FakeResponse", (), {"chunks": lambda _, limit: iter((body,))})()

        self.response_patch = patch("voicechat.tool_chat.Response", side_effect=response)
        self.response_patch.start()
        self.addCleanup(self.response_patch.stop)

    def test_correlates_multiple_calls_and_omits_planner_prose(self):
        self.responses = [completion([tool_call("call_1", '{"term":"cats"}'),
                                      tool_call("call_2", '{"term":"dogs"}')]),
                          completion(content="Private planning prose")]
        history = [{"role": "user", "content": "Earlier"}, {"role": "assistant", "content": "Earlier answer"}]
        self.config["llm"]["api_key_env"] = "TOOL_CHAT_TEST_KEY"
        self.token.generation_id = "gen-1"
        with patch.dict("os.environ", {"TOOL_CHAT_TEST_KEY": "secret"}), contextlib.redirect_stderr(io.StringIO()) as logs:
            result = tool_messages(self.config, "Compare them", history, self.token, self.broker)

        self.assertEqual(self.broker.calls, [("lookup", {"term": "cats"}), ("lookup", {"term": "dogs"})])
        self.assertEqual(result[:4], [
            {"role": "system", "content": result[0]["content"]}, *history,
            {"role": "user", "content": "Compare them"}])
        self.assertIn("vocal performance director", result[0]["content"])
        self.assertEqual(result[4], {"role": "assistant", "tool_calls": [tool_call("call_1", '{"term":"cats"}'),
                                                                            tool_call("call_2", '{"term":"dogs"}')]})
        self.assertEqual([entry["tool_call_id"] for entry in result[5:]], ["call_1", "call_2"])
        self.assertEqual([json.loads(entry["content"]) for entry in result[5:]],
                         [{"found": "cats"}, {"found": "dogs"}])
        self.assertNotIn("Private planning prose", json.dumps(result))
        diagnostic_lines = [json.loads(line) for line in logs.getvalue().splitlines()]
        self.assertEqual([line["event"] for line in diagnostic_lines],
                         ["voice_tool_round", "voice_tool_call", "voice_tool_call", "voice_tool_round"])
        self.assertTrue(all(line["generation_id"] == "gen-1" for line in diagnostic_lines))
        self.assertNotIn("cats", logs.getvalue())
        self.assertNotIn("dogs", logs.getvalue())
        self.assertNotIn("call_1", logs.getvalue())
        self.assertNotIn("secret", logs.getvalue())
        request, request_token, timeout, options = self.requests[0]
        self.assertEqual(request["model"], "exact-checkpoint")
        self.assertEqual(request["reasoning_effort"], "high")
        self.assertEqual(options["headers"], {"Authorization": "Bearer secret"})
        self.assertIs(request_token, self.token)
        self.assertEqual(timeout, self.config["llm"]["timeout_seconds"])

    def test_no_tool_reply_never_enters_final_speech_messages(self):
        self.responses = [completion(content="Do not speak this planner reply")]
        result = tool_messages(self.config, "Question", [], self.token, self.broker)
        self.assertEqual(result[-1], {"role": "user", "content": "Question"})
        self.assertNotIn("Do not speak this planner reply", json.dumps(result))
        self.assertEqual(self.broker.calls, [])

    def test_rejects_bad_arguments_and_duplicate_ids_before_calling_broker(self):
        for arguments, call_id in (("[]", "call_1"), ('{"term":NaN}', "call_1"),
                                   ('{"term":"a","term":"b"}', "call_1"),
                                   ('{"term":"x"}', "bad id")):
            with self.subTest(arguments=arguments, call_id=call_id):
                self.responses = [completion([tool_call(call_id, arguments)])]
                with self.assertRaises(BackendError):
                    tool_messages(self.config, "Question", [], RequestToken(), self.broker)
        self.responses = [completion([tool_call("same"), tool_call("same")])]
        with self.assertRaises(BackendError):
            tool_messages(self.config, "Question", [], RequestToken(), self.broker)
        self.assertEqual(self.broker.calls, [])

    def test_backend_error_is_returned_as_bounded_tool_result(self):
        class FailingBroker(Broker):
            def call(self, name, args):
                raise BackendError("unavailable" * 1000)

        self.responses = [completion([tool_call()]), completion(content="done")]
        result = tool_messages(self.config, "Question", [], self.token, FailingBroker())
        error = json.loads(result[-1]["content"])
        self.assertLessEqual(len(error["error"]), 512)
        self.assertEqual(result[-1]["tool_call_id"], "call_1")

    def test_cancelled_request_stops_after_broker_returns(self):
        class CancellingBroker(Broker):
            def call(self, name, args):
                self_token.cancel()
                return {"ok": True}

        self_token = self.token
        self.responses = [completion([tool_call()])]
        with self.assertRaises(Cancelled):
            tool_messages(self.config, "Question", [], self.token, CancellingBroker())
        self.assertEqual(len(self.requests), 1)

    def test_stops_after_four_rounds_and_eight_calls(self):
        one_round = [tool_call(f"call_{round_no}_{index}", '{"term":"x"}')
                     for round_no in range(MAX_ROUNDS) for index in (1, 2)]
        self.responses = [completion(one_round[index:index + 2])
                          for index in range(0, len(one_round), 2)]
        result = tool_messages(self.config, "Question", [], self.token, self.broker)
        self.assertEqual(len(self.requests), MAX_ROUNDS)
        self.assertEqual(len(self.broker.calls), MAX_CALLS)
        self.assertEqual(len(result), 2 + MAX_ROUNDS * 3)

    def test_shared_deadline_exhaustion_propagates_without_fallback(self):
        self.token.deadline = time.monotonic() - 1

        attempts = []

        def expired(*_args, **_kwargs):
            attempts.append(True)
            raise BackendError("Backend exceeded the total request deadline")

        with patch("voicechat.tool_chat.Response", side_effect=expired):
            with self.assertRaisesRegex(BackendError, "total request deadline"):
                tool_messages(self.config, "Question", [], self.token, self.broker)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(self.broker.calls, [])


    def test_rejects_unconfigured_or_untrusted_tool(self):
        self.config["llm"]["read_only_voice_tools"] = False
        with self.assertRaises(BackendError):
            tool_messages(self.config, "Question", [], self.token, self.broker)
        self.config["llm"]["read_only_voice_tools"] = True
        self.responses = [completion([tool_call(name="shell")])]
        with self.assertRaises(BackendError):
            tool_messages(self.config, "Question", [], self.token, self.broker)
        self.assertEqual(self.broker.calls, [])


if __name__ == "__main__":
    unittest.main()
