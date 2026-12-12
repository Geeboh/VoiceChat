import json
import os
import tempfile
import unittest
from pathlib import Path

from voicechat.pronunciation_lexicon import PronunciationError, PronunciationLexicon


class PronunciationLexiconTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "private" / "pronunciation.json"
        self.lexicon = PronunciationLexicon(self.path)

    def test_disabled_until_enabled_and_apply_changes_tts_text_only(self):
        state = self.lexicon.add("Mira", "Mee rah", 0)
        self.assertEqual(self.lexicon.apply("Mira sings."), "Mira sings.")
        state = self.lexicon.set_enabled(True, state["revision"])
        self.assertEqual(self.lexicon.apply("Mira sings."), "Mee rah sings.")
        state = self.lexicon.set_enabled(False, state["revision"])
        self.assertEqual(self.lexicon.apply("Mira sings."), "Mira sings.")
        self.assertEqual(state["revision"], 3)

    def test_preview_candidate_is_not_saved_and_reports_exact_matches(self):
        result = self.lexicon.preview("Mira met MIRA.", "Mira", "Mee rah")
        self.assertEqual(result["text"], "Mee rah met Mee rah.")
        self.assertEqual(result["matches"], [{"rule_id": "preview", "source": "Mira",
                                                "replacement": "Mee rah", "matches": 2}])
        self.assertTrue(result["candidate"])
        self.assertEqual(self.lexicon.get()["rules"], [])
        self.assertTrue(self.path.exists())

    def test_unicode_word_boundaries_and_phrase_precedence_are_deterministic(self):
        state = self.lexicon.add("York", "Y", 0)
        state = self.lexicon.add("New York", "N Y", state["revision"])
        state = self.lexicon.add("café", "cafeh", state["revision"])
        preview = self.lexicon.preview("NEW   YORK, caféteria; CAFÉ!")
        self.assertEqual(preview["text"], "N Y, caféteria; cafeh!")
        self.assertEqual([(item["source"], item["matches"]) for item in preview["matches"]],
                         [("New York", 1), ("café", 1)])
        state = self.lexicon.add("cafe", "coffee", state["revision"])
        combining = self.lexicon.preview("cafe\u0301 cafe!")
        self.assertEqual(combining["text"], "cafe\u0301 coffee!")
        self.assertEqual(combining["matches"][0]["matches"], 1)

    def test_literal_validation_rejects_patterns_paths_and_executable_content(self):
        for source in (".*", "folder/file", "run()", "under_score", "too many words right here now"):
            with self.subTest(source=source), self.assertRaises(PronunciationError):
                self.lexicon.add(source, "sound", 0)
        for replacement in ("/tmp/file", "launch()", "five words is too much for this rule"):
            with self.subTest(replacement=replacement), self.assertRaises(PronunciationError):
                self.lexicon.add("term", replacement, 0)

    def test_application_leaves_urls_paths_code_and_code_lines_unchanged(self):
        state = self.lexicon.add("API", "A P I", 0)
        self.lexicon.set_enabled(True, state["revision"])
        text = ("API at https://private.example/API, see report.API, `API`, "
                "or C:\\private\\API.")
        self.assertEqual(self.lexicon.apply(text),
                         "A P I at https://private.example/API, see report.API, `API`, "
                         "or C:\\private\\API.")
        self.assertEqual(self.lexicon.apply("API = 1"), "API = 1")

    def test_stale_revision_fails_without_overwriting_new_state(self):
        other = PronunciationLexicon(self.path)
        state = self.lexicon.add("Mira", "Mee rah", 0)
        with self.assertRaisesRegex(PronunciationError, "revision conflict") as raised:
            other.add("Ravi", "Rah vee", 0)
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(other.get(), state)

    def test_remove_requires_existing_rule_and_revision(self):
        state = self.lexicon.add("Mira", "Mee rah", 0)
        rule_id = state["rules"][0]["id"]
        with self.assertRaisesRegex(PronunciationError, "revision conflict"):
            self.lexicon.remove(rule_id, 0)
        state = self.lexicon.remove(rule_id, state["revision"])
        self.assertEqual(state["rules"], [])
        with self.assertRaises(PronunciationError):
            self.lexicon.remove(rule_id, state["revision"])

    def test_private_versioned_file_and_corruption_are_preserved(self):
        self.lexicon.add("Mira", "Mee rah", 0)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        stored = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(stored["schema_version"], 1)
        self.assertEqual(stored["revision"], 1)
        self.path.write_text("not json", encoding="utf-8")
        with self.assertRaisesRegex(PronunciationError, "refusing to overwrite"):
            PronunciationLexicon(self.path)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "not json")


if __name__ == "__main__":
    unittest.main()
