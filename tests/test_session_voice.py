"""Focused tests for ephemeral session voice selection and trusted model grants."""
from contextlib import contextmanager
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicechat.backends import BackendError
from voicechat.server import APIError, Application
from voicechat.voice_tools import SessionVoiceBroker, VoiceTools, _preset_id


class SessionVoiceTests(unittest.TestCase):
    def setUp(self):
        self.config = {"tts": {"voice": "Ryan"},
                       "llm": {"read_only_voice_tools": True, "allow_session_voice_writes": True, "timeout_seconds": 30}}
        self.broker = SessionVoiceBroker(self.config)
        self.token = object()
        self.voices = patch("voicechat.voice_tools.runtime_voices", return_value=("Ryan", "Sonia"))
        self.voices.start()
        self.addCleanup(self.voices.stop)
        self.first = self.broker.create()
        self.second = self.broker.create()

    def test_browser_mutations_are_isolated_idempotent_and_revision_checked(self):
        grants = {"voice.session.write"}
        changed = self.broker.select(self.first["session_id"], "Sonia", "r0", "ui:1", grants, self.token)
        replay = self.broker.select(self.first["session_id"], "Sonia", "r0", "ui:1", grants, self.token)
        self.assertEqual(changed["revision"], "r1")
        self.assertFalse(changed["replayed_idempotent_result"])
        self.assertTrue(replay["replayed_idempotent_result"])
        self.assertEqual(replay["voice"], "Sonia")
        self.assertEqual(self.broker.get(self.second["session_id"])["voice"], "Ryan")
        with self.assertRaises(BackendError) as stale:
            self.broker.select(self.first["session_id"], "Ryan", "r0", "ui:2", grants, self.token)
        self.assertEqual(stale.exception.status, 409)
        with self.assertRaisesRegex(BackendError, "reused"):
            self.broker.select(self.first["session_id"], "Ryan", "r0", "ui:1", grants, self.token)

    def test_reset_restores_previous_voice_and_unknown_catalog_voices_are_rejected(self):
        session_id = self.first["session_id"]
        grants = {"voice.session.write"}
        self.broker.select(session_id, "Sonia", "r0", "ui:1", grants, self.token)
        reset = self.broker.reset(session_id, "previous_voice", "r1", "ui:2", grants, self.token)
        self.assertEqual((reset["voice"], reset["revision"]), ("Ryan", "r2"))
        with self.assertRaisesRegex(BackendError, "runtime catalog"):
            self.broker.select(session_id, "Not in runtime", "r2", "ui:3", grants, self.token)

    def test_generation_snapshots_do_not_follow_later_session_changes(self):
        session_id = self.first["session_id"]
        generation = uuid.uuid4().hex
        snapshot = self.broker.snapshot(session_id, generation)
        self.broker.select(session_id, "Sonia", "r0", "ui:1", {"voice.session.write"}, self.token)
        self.assertEqual(self.broker.snapshot(session_id, generation), snapshot)
        self.assertEqual(self.broker.snapshot(session_id, uuid.uuid4().hex)["voice"], "Sonia")
        self.broker.forget_snapshot(session_id, generation)
        self.assertEqual(self.broker.snapshot(session_id, generation)["voice"], "Sonia")

    def test_model_mutations_require_explicit_grant_and_never_receive_session_handle(self):
        session_id = self.first["session_id"]
        generation = uuid.uuid4().hex
        read_only = VoiceTools(self.config, self.token, self.broker, session_id,
                               self.broker.model_grants(session_id), generation)
        names = {item["function"]["name"] for item in read_only.definitions()}
        self.assertIn("voice_session_get", names)
        self.assertNotIn("voice_session_set", names)
        self.assertNotIn("session_id", read_only.call("voice_session_get", {}))
        with self.assertRaises(BackendError):
            read_only.call("voice_session_set", {"expected_revision": "r0",
                "voice_profile_id": _preset_id("Sonia"), "scope": "session"}, call_id="call-1")

        self.broker.set_model_write(session_id, True)
        tools = VoiceTools(self.config, self.token, self.broker, session_id,
                           self.broker.model_grants(session_id), generation)
        self.assertIn("voice_session_set", {item["function"]["name"] for item in tools.definitions()})
        selected = tools.call("voice_session_set", {"expected_revision": "r0",
            "voice_profile_id": _preset_id("Sonia"), "scope": "session"}, call_id="call-1")
        replay = tools.call("voice_session_set", {"expected_revision": "r0",
            "voice_profile_id": _preset_id("Sonia"), "scope": "session"}, call_id="call-1")
        self.assertNotIn("session_id", selected)
        self.assertEqual(selected["revision"], "r1")
        self.assertTrue(replay["replayed_idempotent_result"])
        self.assertIsNone(self.broker.get(session_id)["persona"])
        self.assertNotIn("persona", self.config)

        self.broker.set_model_write(session_id, False)
        with self.assertRaises(BackendError):
            tools.call("voice_session_reset", {"expected_revision": "r1", "target": "previous_voice"},
                       call_id="call-2")
        self.assertEqual(self.broker.get(session_id)["voice"], "Sonia")

    def test_model_opt_in_cannot_override_read_only_configuration(self):
        self.config["llm"]["allow_session_voice_writes"] = False
        with self.assertRaisesRegex(BackendError, "disabled"):
            self.broker.set_model_write(self.first["session_id"], True)
        self.assertFalse(self.broker.get(self.first["session_id"])["model_write_enabled"])

    def test_revocation_during_runtime_lookup_prevents_model_mutation(self):
        session = self.first["session_id"]
        self.broker.set_model_write(session, True)
        tools = VoiceTools(self.config, self.token, self.broker, session, self.broker.model_grants(session), uuid.uuid4().hex)

        def revoke(*_):
            self.broker.set_model_write(session, False)
            return ("Ryan", "Sonia")

        with patch("voicechat.voice_tools.runtime_voices", side_effect=revoke), self.assertRaisesRegex(BackendError, "revoked"):
            tools.call("voice_session_set", {"expected_revision": "r0", "voice_profile_id": _preset_id("Sonia"),
                                             "scope": "session"}, call_id="late")
        self.assertEqual(self.broker.get(session)["voice"], "Ryan")
        self.assertEqual(self.broker.get(session)["revision"], "r0")

    def test_generation_admission_and_failed_speech_retire_only_their_snapshot(self):
        with tempfile.TemporaryDirectory() as root:
            app = Application({"audio_dir": str(Path(root) / "audio"), "max_audio_seconds": 60,
                               "tts": {"voice": "Ryan"}, "llm": {}})
            session_id = app.session_voice.create()["session_id"]
            generation = uuid.uuid4().hex
            run = app.start_generation(generation, session_id)
            snapshot = run.voice_snapshot.copy()
            with self.assertRaises(APIError):
                app.start_generation(generation, session_id)
            self.assertEqual(app.session_voice.sessions[session_id]["snapshots"][generation], snapshot)
            app.finish_generation(run, "cancelled")
            self.assertNotIn(generation, app.session_voice.sessions[session_id]["snapshots"])

            busy_generation = uuid.uuid4().hex
            app.session_voice.snapshot(session_id, busy_generation)
            self.assertTrue(app.llm_gate.acquire(blocking=False))
            self.assertTrue(app.llm_gate.acquire(blocking=False))
            try:
                with self.assertRaises(APIError):
                    app.start_generation(busy_generation, session_id)
                self.assertIn(busy_generation, app.session_voice.sessions[session_id]["snapshots"])
            finally:
                app.llm_gate.release()
                app.llm_gate.release()

            failed_generation = uuid.uuid4().hex
            app.session_voice.snapshot(session_id, failed_generation)

            @contextmanager
            def failed_ownership():
                raise APIError("request gate rejected", 409)
                yield

            with self.assertRaises(APIError):
                with app.snapshot_request(session_id, failed_generation, failed_ownership()):
                    pass
            self.assertNotIn(failed_generation, app.session_voice.sessions[session_id]["snapshots"])

if __name__ == "__main__":
    unittest.main()
