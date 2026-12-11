import unittest
from unittest.mock import patch

import test_app


class ExplicitTurnFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_app.HTTPTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        test_app.HTTPTests.tearDownClass()

    def test_chat_and_speech_work_without_strict_schema(self):
        case = test_app.HTTPTests("test_turn_contract_and_pcm_adapter")
        block = case.application.config["llm"]
        identifier = test_app.uuid.uuid4().hex
        with patch.dict(block, strict_json_schema=False, json_response_format=False):
            status, _, raw = case.request("POST", "/api/chat", {
                "message": "Hello", "history": [], "generation_id": identifier})
            self.assertEqual(status, 200)
            result = test_app.json.loads(raw)
            self.assertEqual(result["spoken_text"], "I hear you.")
            self.assertNotIn("response_format", case.backend.recorded[-1][1])
            status, headers, audio = case.request("POST", "/api/speak", {
                "spoken_text": result["spoken_text"], "delivery": result["delivery"],
                "generation_id": identifier})
            self.assertEqual(status, 200)
            self.assertEqual(headers["X-Sample-Format"], "s16le")
            self.assertEqual(audio, b"\x00\x00\x10\x00" * 100)

    def test_json_object_only_uses_explicit_turns(self):
        case = test_app.HTTPTests("test_turn_contract_and_pcm_adapter")
        with patch.dict(case.application.config["llm"], strict_json_schema=False, json_response_format=True):
            status, _, raw = case.request("GET", "/api/status")
            self.assertEqual(status, 200)
            self.assertFalse(test_app.json.loads(raw)["capabilities"]["streaming_llm_segments"])
            turn = {"message": "Hello", "history": [], "generation_id": test_app.uuid.uuid4().hex}
            status, _, _ = case.request("POST", "/api/generations", turn)
            self.assertEqual(status, 409)
            status, _, raw = case.request("POST", "/api/chat", turn)
            self.assertEqual(status, 200)
            self.assertEqual(test_app.json.loads(raw)["spoken_text"], "I hear you.")
            self.assertEqual(case.backend.recorded[-1][1]["response_format"], {"type": "json_object"})
