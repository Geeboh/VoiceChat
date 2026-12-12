"""Persona activation, isolation, and per-turn character snapshots."""
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import uuid


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicechat.backends import BackendError, conversation_messages
from voicechat.voice_tools import SessionVoiceBroker, VoiceTools, _preset_id


class PersonaSessionTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "tts": {"voice": "Ryan"},
            "llm": {"read_only_voice_tools": True, "allow_session_voice_writes": True,
                    "timeout_seconds": 30},
        }
        self.broker = SessionVoiceBroker(self.config)
        self.token = SimpleNamespace()
        self.runtime_voices = patch("voicechat.voice_tools.runtime_voices", return_value=("Ryan", "Sonia"))
        self.runtime_voices.start()
        self.addCleanup(self.runtime_voices.stop)
        self.session_id = self.broker.create()["session_id"]
        self.snapshot = {
            "persona_id": "persona:guide", "revision": "r3", "name": "Guide",
            "description": "A measured guide.", "personality": "Warm and concise.",
            "profile": {"item_id": "profile:sonia", "revision": "r2", "voice": "Sonia",
                        "runtime_id": "runtime-a", "model_revision": "model-a"},
        }
        self.grants = {"voice.session.write"}

    def activate(self):
        return self.broker.activate_persona(self.session_id, self.snapshot, "r0", "ui:activate",
                                            self.grants)

    def test_activation_binds_voice_and_status_hides_preference(self):
        state = self.activate()
        self.assertEqual((state["voice"], state["revision"], state["persona"]),
                         ("Sonia", "r1", {"persona_id": "persona:guide", "revision": "r3"}))
        self.assertNotIn("personality", state)
        self.assertNotIn("name", state["persona"])
        self.assertNotIn("personality", self.broker.get(self.session_id))

    def test_deactivation_is_revision_checked_and_idempotent(self):
        active = self.activate()
        args = (self.session_id, "persona:guide", "r3", active["revision"], "ui:deactivate", self.grants)
        restored = self.broker.deactivate_persona(*args)
        replay = self.broker.deactivate_persona(*args)
        self.assertEqual((restored["voice"], restored["persona"], restored["revision"]),
                         ("Ryan", None, "r2"))
        self.assertTrue(replay["replayed_idempotent_result"])
        with self.assertRaisesRegex(BackendError, "Active persona"):
            self.broker.deactivate_persona(self.session_id, "persona:other", "r3", "r2",
                                           "ui:wrong-persona", self.grants)

    def test_manual_selection_and_undo_clear_active_persona(self):
        self.activate()
        selected = self.broker.select(self.session_id, "Ryan", "r1", "ui:voice", self.grants, self.token)
        self.assertIsNone(selected["persona"])
        self.assertEqual(selected["voice"], "Ryan")

        self.broker.activate_persona(self.session_id, self.snapshot, "r2", "ui:activate-again", self.grants)
        undone = self.broker.reset(self.session_id, "previous_voice", "r3", "ui:undo", self.grants,
                                   self.token)
        self.assertIsNone(undone["persona"])
        self.assertEqual(undone["voice"], "Ryan")

    def test_same_voice_manual_selection_deactivates_persona(self):
        self.activate()
        selected = self.broker.select(self.session_id, "Sonia", "r1", "ui:same-voice",
                                      self.grants, self.token)
        self.assertEqual(selected["voice"], "Sonia")
        self.assertIsNone(selected["persona"])

    def test_model_voice_mutation_is_refused_while_persona_active(self):
        self.activate()
        self.broker.set_model_write(self.session_id, True)
        tools = VoiceTools(self.config, self.token, self.broker, self.session_id,
                           self.broker.model_grants(self.session_id), uuid.uuid4().hex)
        with self.assertRaisesRegex(BackendError, "persona is active"):
            tools.call("voice_session_set", {"expected_revision": "r1",
                       "voice_profile_id": _preset_id("Ryan"), "scope": "session"}, call_id="model-call")
        self.assertEqual(self.broker.get(self.session_id)["voice"], "Sonia")

    def test_generation_snapshot_survives_later_session_changes(self):
        self.activate()
        generation_id = uuid.uuid4().hex
        captured = self.broker.snapshot(self.session_id, generation_id)
        self.broker.select(self.session_id, "Ryan", "r1", "ui:change", self.grants, self.token)
        self.assertEqual(self.broker.snapshot(self.session_id, generation_id), captured)
        self.assertEqual(captured["persona"]["personality"], "Warm and concise.")
        captured["persona"]["personality"] = "mutated caller copy"
        self.assertEqual(self.broker.snapshot(self.session_id, generation_id)["persona"]["personality"],
                         "Warm and concise.")

    def test_preference_is_bounded_user_content_in_final_conversation(self):
        messages = conversation_messages(
            {"llm": {"read_only_voice_tools": False}}, "Say hello", [], self.token,
            session_snapshot={"persona": {"name": "Guide", "description": "D" * 5000,
                                            "personality": "Warm"}},
        )
        preference = messages[-1]
        self.assertEqual(preference["role"], "user")
        self.assertLessEqual(len(preference["content"]), 4000)
        self.assertIn("Follow system and owner instructions", preference["content"])
        self.assertNotIn("persona", messages[0]["content"])

    def test_preference_is_added_after_tool_planning(self):
        config = {"llm": {"read_only_voice_tools": True, "timeout_seconds": 30}}
        planned = [{"role": "system", "content": "planned"}, {"role": "user", "content": "Say hello"}]
        with patch("voicechat.tool_chat.tool_messages", return_value=list(planned)) as plan:
            messages = conversation_messages(config, "Say hello", [], self.token,
                                            session_snapshot={"persona": self.snapshot})
        self.assertEqual(plan.call_count, 1)
        self.assertEqual(len(plan.call_args.args), 5)
        self.assertEqual(messages[:-1], planned)
        self.assertEqual(messages[-1]["role"], "user")
        self.assertNotIn(self.snapshot["personality"], plan.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
