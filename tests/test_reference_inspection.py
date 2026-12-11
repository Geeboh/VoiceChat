"""Focused reference checks use FFmpeg on decoded generated WAV audio."""
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import wave
import threading
from unittest.mock import patch

from voicechat.assets import AssetError, Assets
from voicechat.backends import BackendError
from voicechat.config import DEFAULTS
from voicechat.reference_inspection import inspect_reference, trim_reference
from voicechat.voice_tools import SessionVoiceBroker, VoiceTools


def wav_with_silence():
    descriptor, filename = tempfile.mkstemp(suffix=".wav")
    os.close(descriptor)
    output = Path(filename)
    samples = [int(12000 * math.sin(2 * math.pi * 440 * index / 24000)) for index in range(24000)]
    samples.extend([0] * 24000)
    with wave.open(str(output), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(24000)
        stream.writeframes(struct.pack("<" + "h" * len(samples), *samples))
    return output


class ReferenceInspectionTests(unittest.TestCase):
    def test_reports_measured_audio_and_bounded_silence_warning(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = wav_with_silence()
            try:
                assets = Assets(root / "assets")
                imported = assets.import_audio(source.read_bytes(), "selected.wav", consent=True)
                result = inspect_reference(assets, imported["id"])
            finally:
                source.unlink(missing_ok=True)
        self.assertEqual(result["status"], "available")
        self.assertAlmostEqual(result["measurements"]["duration_seconds"], 2.0, places=2)
        self.assertEqual(result["measurements"]["sample_rate_hz"], 24000)
        self.assertEqual(result["measurements"]["channels"], 1)
        self.assertGreater(result["measurements"]["silence_seconds_detected"], 0.9)
        self.assertIn("extended_silence_detected", result["warnings"])
        self.assertEqual(result["acceptance"], {"quality": "not_assessed", "listening": "not_assessed", "identity": "not_assessed"})
        self.assertFalse(result["cloning"]["enabled"])

    def test_requires_reference_use_authorization(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = wav_with_silence()
            try:
                assets = Assets(root / "assets")
                imported = assets.import_audio(source.read_bytes(), "selected.wav", consent=False)
                result = inspect_reference(assets, imported["id"])
            finally:
                source.unlink(missing_ok=True)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["reason"], "reference_use_not_authorized")
    def test_trim_creates_exact_new_reference_and_preserves_source(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = wav_with_silence()
            try:
                assets = Assets(root / "assets")
                original = assets.import_audio(source.read_bytes(), "selected.wav", consent=True)
                original_path = assets.directory(original["id"]) / original["file"]
                original_bytes = original_path.read_bytes()
                trimmed = trim_reference(
                    assets, reference_id=original["id"], source_sha256=original["sha256"],
                    start_sample=24000, end_sample=48000, consent=True,
                    transcript="manual sample transcript")
                self.assertNotEqual(trimmed["id"], original["id"])
                self.assertEqual(trimmed["kind"], "reference")
                self.assertTrue(trimmed["consent_declared"])
                self.assertEqual(trimmed["provenance"], {
                    "operation": "trim", "derived_from_id": original["id"],
                    "derived_from_sha256": original["sha256"],
                    "start_sample": "24000", "end_sample": "48000",
                    "consent": "same-owner explicit trim"})
                self.assertEqual(trimmed["annotations"]["transcript"], "manual sample transcript")
                self.assertAlmostEqual(trimmed["audio"]["duration_seconds"], 1.0, places=5)
                self.assertEqual(original_path.read_bytes(), original_bytes)
                restored = assets.export(trimmed["id"], "wav", root)
                with wave.open(str(restored), "rb") as stream:
                    self.assertEqual((stream.getnchannels(), stream.getframerate(),
                                      stream.getnframes()), (1, 24000, 24000))
                    self.assertEqual(stream.readframes(24000), b"\0\0\0" * 24000)
                self.assertEqual(len(assets.inventory()["active"]), 2)
            finally:
                source.unlink(missing_ok=True)

    def test_trim_rejects_bad_consent_identity_and_ranges_without_partial_asset(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = wav_with_silence()
            try:
                assets = Assets(root / "assets")
                original = assets.import_audio(source.read_bytes(), "selected.wav", consent=True)
                calls = [
                    {"consent": False},
                    {"source_sha256": "0" * 64},
                    {"start_sample": -1, "end_sample": 10},
                    {"start_sample": 20, "end_sample": 10},
                    {"start_sample": 0, "end_sample": 48001},
                ]
                for values in calls:
                    arguments = {"reference_id": original["id"],
                                 "source_sha256": original["sha256"],
                                 "start_sample": 0, "end_sample": 24000,
                                 "consent": True}
                    arguments.update(values)
                    with self.subTest(values=values), self.assertRaises(AssetError):
                        trim_reference(assets, **arguments)
                unauthorized = assets.import_audio(source.read_bytes(), "no-consent.wav", consent=False)
                unrelated = assets.import_audio(source.read_bytes(), "generated.wav",
                                                kind="generated", consent=True)
                for item in (unauthorized, unrelated):
                    with self.subTest(source=item["id"]), self.assertRaises(AssetError):
                        trim_reference(assets, reference_id=item["id"],
                                       source_sha256=item["sha256"], start_sample=0,
                                       end_sample=24000, consent=True)
                original_path = assets.directory(original["id"]) / original["file"]
                original_bytes = original_path.read_bytes()
                try:
                    original_path.write_bytes(original_bytes + b"changed")
                    with self.assertRaises(AssetError):
                        trim_reference(assets, reference_id=original["id"],
                                       source_sha256=original["sha256"], start_sample=0,
                                       end_sample=24000, consent=True)
                finally:
                    original_path.write_bytes(original_bytes)
                self.assertEqual({item["id"] for item in assets.inventory()["active"]},
                                 {original["id"], unauthorized["id"], unrelated["id"]})
            finally:
                source.unlink(missing_ok=True)


    def test_model_tool_only_sees_one_selected_reference_and_revocation(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = wav_with_silence()
            try:
                assets = Assets(root / "assets")
                item = assets.import_audio(source.read_bytes(), "selected.wav", consent=True)
                sessions = SessionVoiceBroker(DEFAULTS)
                session = sessions.create()
                tools = VoiceTools(DEFAULTS, object(), sessions, session["session_id"], assets=assets)
                self.assertIsNone(tools.call("voice_session_get", {})["inspection_reference_id"])
                with self.assertRaises(BackendError):
                    tools.call("voice_reference_inspect", {"reference_id": item["id"]})
                sessions.set_reference_grant(session["session_id"], item["id"])
                handle = tools.call("voice_session_get", {})["inspection_reference_id"]
                self.assertEqual(handle, item["id"])
                result = tools.call("voice_reference_inspect", {"reference_id": handle})
                self.assertEqual(result["status"], "available")
                with self.assertRaises(BackendError):
                    tools.call("voice_reference_inspect", {"reference_id": "0" * 32})
                sessions.set_reference_grant(session["session_id"], None)
                self.assertIsNone(tools.call("voice_session_get", {})["inspection_reference_id"])
                with self.assertRaises(BackendError):
                    tools.call("voice_reference_inspect", {"reference_id": item["id"]})
            finally:
                source.unlink(missing_ok=True)
    def test_revocation_during_real_inspection_suppresses_result(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = wav_with_silence()
            try:
                assets = Assets(root / "assets")
                item = assets.import_audio(source.read_bytes(), "selected.wav", consent=True)
                sessions = SessionVoiceBroker(DEFAULTS)
                session_id = sessions.create()["session_id"]
                sessions.set_reference_grant(session_id, item["id"])
                tools = VoiceTools(DEFAULTS, object(), sessions, session_id, assets=assets)
                started, continue_check = threading.Event(), threading.Event()
                from voicechat.reference_inspection import inspect_reference as inspect_audio
                def paused_inspection(selected_assets, reference_id):
                    started.set()
                    self.assertTrue(continue_check.wait(10))
                    return inspect_audio(selected_assets, reference_id)
                with patch("voicechat.reference_inspection.inspect_reference", side_effect=paused_inspection):
                    result = []
                    worker = threading.Thread(target=lambda: result.append(
                        tools.call("voice_reference_inspect", {"reference_id": item["id"]})))
                    worker.start()
                    self.assertTrue(started.wait(10))
                    sessions.set_reference_grant(session_id, None)
                    continue_check.set()
                    worker.join(120)
                self.assertFalse(worker.is_alive())
                self.assertEqual(result[0]["status"], "unavailable")
                self.assertEqual(result[0]["reason"], "inspection_authorization_revoked")
            finally:
                source.unlink(missing_ok=True)
    def test_rejects_missing_or_non_reference_assets(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            assets = Assets(root / "assets")
            self.assertEqual(inspect_reference(assets, "0" * 32)["status"], "unavailable")
            source = wav_with_silence()
            try:
                item = assets.import_audio(source.read_bytes(), "selected.wav", kind="generated", consent=True)
                result = inspect_reference(assets, item["id"])
            finally:
                source.unlink(missing_ok=True)
        self.assertEqual(result["reason"], "not_a_reference")


if __name__ == "__main__":
    unittest.main()
