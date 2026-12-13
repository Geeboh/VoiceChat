import copy
import unittest

from voicechat.backends import BackendError, speech_payload
from voicechat.config import DEFAULTS
from voicechat.pronunciation import render_spoken_text


class PronunciationTests(unittest.TestCase):
    def test_known_corpus_renders_only_adapter_input_when_opted_in(self):
        config = copy.deepcopy(DEFAULTS)
        spoken_text = "Use the API on 2026-12-10; take 1 kg, then 5 mg."
        delivery = "Quiet, patient delivery."
        payload = speech_payload(config, spoken_text, delivery)
        self.assertEqual(payload["input"], spoken_text)

        config["tts"]["normalize_pronunciation"] = True
        payload = speech_payload(config, spoken_text, delivery)
        self.assertEqual(payload["input"],
                         "Use the A P I on December 10, 2026; take 1 kilogram, then 5 milligrams.")
        self.assertEqual(payload["instructions"], delivery)
        self.assertEqual(spoken_text, "Use the API on 2026-12-10; take 1 kg, then 5 mg.")

    def test_english_guard_and_explicit_technical_names(self):
        text = "OpenAI uses PyTorch and NumPy."
        self.assertEqual(render_spoken_text(text, "English"), "Open A I uses Pie torch and Num pie.")
        self.assertEqual(render_spoken_text(text, "en"), "Open A I uses Pie torch and Num pie.")
        self.assertEqual(render_spoken_text(text, "en-US"), "Open A I uses Pie torch and Num pie.")
        self.assertEqual(render_spoken_text(text, "fr"), text)
        self.assertEqual(render_spoken_text(text, "French"), text)

    def test_private_names_urls_files_and_code_stay_unchanged(self):
        text = ("Alice uses API at https://private.example/API, reads report.API, "
                "and leaves `5 kg API` unchanged.")
        self.assertEqual(render_spoken_text(text, "English"),
                         "Alice uses A P I at https://private.example/API, reads report.API, "
                         "and leaves `5 kg API` unchanged.")

        for code in ("dispatch(API)", "API = 5", "API-key"):
            self.assertEqual(render_spoken_text(code, "English"), code)

    def test_ambiguous_dates_and_unlisted_spellings_stay_unchanged(self):
        text = "The date 03/04/2026 is unclear; 2026-02-30 is invalid; XYZ stays XYZ."
        self.assertEqual(render_spoken_text(text, "en"), text)

    def test_speech_payload_rejects_rendering_over_adapter_budget(self):
        config = copy.deepcopy(DEFAULTS)
        config["tts"]["normalize_pronunciation"] = True
        with self.assertRaisesRegex(BackendError, "shorten the utterance"):
            speech_payload(config, "API " * 1000, "")


if __name__ == "__main__":
    unittest.main()
