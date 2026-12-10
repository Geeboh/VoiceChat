import unittest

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
        previous = block["json_response_format"]
        block["json_response_format"] = False
        identifier = test_app.uuid.uuid4().hex
        try:
            status, _, raw = case.request("POST", "/api/chat", {
                "message": "Hello", "history": [], "generation_id": identifier})
            self.assertEqual(status, 200)
            result = test_app.json.loads(raw)
            self.assertEqual(result["spoken_text"], "I hear you.")
            status, headers, audio = case.request("POST", "/api/speak", {
                "spoken_text": result["spoken_text"], "delivery": result["delivery"],
                "generation_id": identifier})
            self.assertEqual(status, 200)
            self.assertEqual(headers["X-Sample-Format"], "s16le")
            self.assertEqual(audio, b"\x00\x00\x10\x00" * 100)
        finally:
            block["json_response_format"] = previous
