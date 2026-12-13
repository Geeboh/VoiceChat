import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from voicechat.assets import AssetError, Assets
from voicechat.backends import Cancelled
from voicechat.generation_studio import GenerationStudio, StudioError


class PCMResponse:
    def __init__(self):
        self.closed = False

    def chunks(self, limit):
        yield b"\x00\x00" * 2400

    def close(self):
        self.closed = True


class GenerationStudioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.config = {
            "state_dir": str(root / "state"), "audio_dir": str(root / "assets"),
            "max_audio_seconds": 20,
            "tts": {"base_url": "http://127.0.0.1:8080", "voice": "test", "language": "English",
                    "sample_rate": 24000, "timeout_seconds": 5, "max_new_tokens": 128,
                    "runtime_id": "qwentts-ct580", "model_revision": "sha256:test-model",
                    "supports_instructions": True, "normalize_pronunciation": False},
        }
        self.assets = Assets(self.config["audio_dir"], 20)
        self.gate = threading.BoundedSemaphore(1)
        self.studio = GenerationStudio(self.config, self.assets, self.gate)

    def tearDown(self):
        for thread in list(self.studio.threads.values()):
            thread.join(2)
        self.temp.cleanup()

    def wait(self, studio, job_id, status):
        result = None
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            result = studio.status(job_id)
            if result["status"] == status:
                return result
            time.sleep(.01)
        self.fail(f"generation did not reach {status}: {result}")

    def test_resume_after_interrupted_segment_does_not_repeat_completed_work(self):
        calls = []

        def interrupted(config, text, delivery, token, voice):
            calls.append(text)
            if len(calls) == 2:
                raise Cancelled("controlled interruption")
            return PCMResponse()

        with patch("voicechat.generation_studio.speech", side_effect=interrupted):
            created = self.studio.create({"text": "First paragraph.\n\nSecond paragraph.",
                                          "voice": "test", "delivery": "calm"})
            stopped = self.wait(self.studio, created["job_id"], "cancelled")
        self.assertEqual(stopped["completed_segments"], [0])

        restarted = GenerationStudio(self.config, self.assets, self.gate)
        resumed_calls = []

        def resumed(config, text, delivery, token, voice):
            resumed_calls.append(text)
            return PCMResponse()

        with patch("voicechat.generation_studio.speech", side_effect=resumed):
            restarted.resume(created["job_id"])
            complete = self.wait(restarted, created["job_id"], "complete")
        self.assertEqual(resumed_calls, ["Second paragraph."])
        self.assertEqual(complete["completed_segments"], [0, 1])
        self.assertTrue(complete["asset"]["id"])
        self.assertEqual(len(calls), 2)

    def test_text_bound_and_recipe_change(self):
        with self.assertRaises(StudioError):
            self.studio.create({"text": "x" * 16001, "voice": "test", "delivery": ""})
        with patch("voicechat.generation_studio.speech", return_value=PCMResponse()):
            created = self.studio.create({"text": "A sentence.", "voice": "test", "delivery": ""})
            self.wait(self.studio, created["job_id"], "complete")
        self.config["tts"]["max_new_tokens"] += 1
        with self.assertRaisesRegex(StudioError, "recipe changed"):
            self.studio.resume(created["job_id"])

    def test_generated_pcm_bound_is_enforced(self):
        class OversizedResponse(PCMResponse):
            def chunks(self, limit):
                yield b"\x00\x00" * 25_001

        self.config["max_audio_seconds"] = 1
        with patch("voicechat.generation_studio.speech", return_value=OversizedResponse()):
            created = self.studio.create({"text": "A sentence.", "voice": "test", "delivery": ""})
            result = self.wait(self.studio, created["job_id"], "failed")
        self.assertIsNone(result["asset_id"])

    def test_stop_does_not_allow_a_second_worker_until_cancellation_finishes(self):
        started = threading.Event()
        release = threading.Event()

        def blocking(config, text, delivery, token, voice):
            started.set()
            token.event.wait(30)
            release.wait(30)
            token.check()

        try:
            with patch("voicechat.generation_studio.speech", side_effect=blocking):
                created = self.studio.create({"text": "One sentence.", "voice": "test", "delivery": ""})
                self.assertTrue(started.wait(10))
                stopping = self.studio.stop(created["job_id"])
                self.assertEqual(stopping["status"], "cancelling")
                with self.assertRaisesRegex(StudioError, "still stopping"):
                    self.studio.resume(created["job_id"])
        finally:
            release.set()
        cancelled = self.wait(self.studio, created["job_id"], "cancelled")
        self.assertEqual(cancelled["completed_segments"], [])
        with patch("voicechat.generation_studio.speech", return_value=PCMResponse()):
            self.studio.resume(created["job_id"])
            self.assertEqual(self.wait(self.studio, created["job_id"], "complete")["completed_segments"], [0])

    def test_runtime_identity_is_required_and_terminal_jobs_are_reclaimable(self):
        self.config["tts"].pop("model_revision")
        with self.assertRaisesRegex(StudioError, "runtime_id and model_revision"):
            self.studio.create({"text": "A sentence.", "voice": "test", "delivery": ""})
        self.config["tts"]["model_revision"] = "sha256:test-model"
        with patch("voicechat.generation_studio.speech", return_value=PCMResponse()):
            created = self.studio.create({"text": "A sentence.", "voice": "test", "delivery": ""})
            complete = self.wait(self.studio, created["job_id"], "complete")
        (self.studio.root / created["job_id"] / "state.json").write_text("{", encoding="utf-8")
        count = len(self.assets.inventory()["active"])
        restarted = GenerationStudio(self.config, self.assets, self.gate)
        recovered = restarted.resume(created["job_id"])
        self.assertEqual(recovered["status"], "complete")
        self.assertEqual(len(self.assets.inventory()["active"]), count)
        with patch.object(self.assets, "read", side_effect=AssetError("asset moved to trash")):
            self.assertFalse(restarted.list()[0]["asset_available"])
        self.assertEqual(restarted.delete(created["job_id"]), {"job_id": created["job_id"], "deleted": True})
        self.assertTrue(self.assets.read(complete["asset_id"]))
        self.assertEqual(restarted.list(), [])


if __name__ == "__main__":
    unittest.main()
