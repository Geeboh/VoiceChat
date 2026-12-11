import shutil
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from voicechat.assets import Assets
from voicechat.vocal_palette import VocalPaletteError, VocalPaletteStore


class VocalPaletteTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.assets = Assets(root / "assets", max_seconds=30)
        self.store_path = root / "private" / "vocal-palette.json"
        self.store = VocalPaletteStore(self.store_path, self.assets)
        self.asset_id = self.import_audio(seconds=0.25)
        self.profile = self.make_profile()

    @staticmethod
    def make_profile(**overrides):
        resolved = {"item_id": "profile:primary", "revision": "r3",
                    "runtime_id": "qwen-runtime-build-7",
                    "model_revision": "qwen-model-artifact-9"}
        resolved.update(overrides)
        return resolved

    def import_audio(self, seconds=0.25, kind="generated"):
        frames = int(16000 * seconds)
        samples = b"".join(struct.pack("<h", (index % 32) * 300) for index in range(frames))
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "licensed.wav"
            with wave.open(str(path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(16000)
                output.writeframes(samples)
            data = path.read_bytes()
        return self.assets.import_audio(data, "licensed.wav", kind=kind, title="Licensed event")["id"]

    @staticmethod
    def grant():
        return {"authorized": True, "license": "Explicit playback license"}

    def add(self, event=None, asset_id=None, profile=None, grant=None):
        return self.store.add(event if event is not None else {"type": "cough", "label": None},
                              asset_id if asset_id is not None else self.asset_id,
                              profile if profile is not None else self.profile,
                              self.grant() if grant is None else grant)

    def test_resolve_returns_typed_receipt_with_exact_voice_and_duration(self):
        item = self.add()
        receipt = self.store.resolve(item["association_id"], self.profile)
        self.assertEqual(receipt["record_type"], "nonverbal_event_receipt")
        self.assertEqual(receipt["event"], {"type": "cough", "label": None})
        self.assertEqual(receipt["duration_seconds"], item["asset"]["duration_seconds"])
        self.assertEqual(receipt["voice_identity"], item["voice"])
        self.assertEqual(receipt["asset_id"], self.asset_id)
        self.assertEqual(receipt["provenance"]["cache_status"], "verified")
        self.assertNotIn("text", receipt)

    def test_voice_revision_runtime_and_model_must_match_exactly(self):
        item = self.add()
        for changed in (self.make_profile(revision="r4"),
                        self.make_profile(item_id="profile:other"),
                        self.make_profile(runtime_id="qwen-runtime-build-8"),
                        self.make_profile(model_revision="qwen-model-artifact-10")):
            with self.subTest(profile=changed):
                with self.assertRaisesRegex(VocalPaletteError, "exact active voice"):
                    self.store.resolve(item["association_id"], changed)

    def test_rejects_ungranted_and_reference_assets(self):
        with self.assertRaisesRegex(VocalPaletteError, "explicit user license"):
            self.add(grant={"authorized": False, "license": ""})
        with self.assertRaisesRegex(VocalPaletteError, "explicit user license"):
            self.add(grant={"authorized": True, "license": "x" * 241})
        reference_id = self.import_audio(kind="reference")
        with self.assertRaisesRegex(VocalPaletteError, "Only explicitly licensed"):
            self.add(asset_id=reference_id)

    def test_custom_event_label_and_duration_are_bounded(self):
        with self.assertRaisesRegex(VocalPaletteError, "Custom event label"):
            self.add(event={"type": "custom", "label": "x" * 49})
        long_id = self.import_audio(seconds=16)
        with self.assertRaisesRegex(VocalPaletteError, "at most 15 seconds"):
            self.add(asset_id=long_id)

    def test_changed_manifest_or_media_invalidates_association(self):
        item = self.add()
        metadata = self.assets.read(self.asset_id)
        metadata["title"] = "Changed after authorization"
        self.assets.write_metadata(self.assets.directory(self.asset_id), metadata)
        with self.assertRaisesRegex(VocalPaletteError, "metadata changed"):
            self.store.resolve(item["association_id"], self.profile)

        item = self.add(event={"type": "sigh", "label": None})
        audio_path = self.assets.directory(self.asset_id) / metadata["file"]
        with audio_path.open("ab") as stream:
            stream.write(b"changed")
        with self.assertRaisesRegex(VocalPaletteError, "media changed"):
            self.store.resolve(item["association_id"], self.profile)

    def test_trashed_asset_is_unavailable_and_restored_asset_resolves(self):
        item = self.add()
        self.assets.trash(self.asset_id)
        with self.assertRaisesRegex(VocalPaletteError, "missing, trashed"):
            self.store.resolve(item["association_id"], self.profile)
        self.assets.restore(self.asset_id)
        self.assertEqual(self.store.resolve(item["association_id"], self.profile)["asset_id"], self.asset_id)
        shutil.rmtree(self.assets.directory(self.asset_id))
        with self.assertRaisesRegex(VocalPaletteError, "missing, trashed"):
            self.store.resolve(item["association_id"], self.profile)

    def test_corruption_is_preserved_until_explicit_backup_restore(self):
        first = self.add()
        self.add(event={"type": "sigh", "label": None})
        self.store_path.write_text("not json", encoding="utf-8")
        with self.assertRaisesRegex(VocalPaletteError, "corrupt"):
            self.store.list()
        self.assertEqual(self.store_path.read_text(encoding="utf-8"), "not json")
        restored = self.store.restore_backup()
        self.assertEqual([row["association_id"] for row in restored["items"]], [first["association_id"]])
        reopened = VocalPaletteStore(self.store_path, self.assets)
        self.assertEqual(reopened.list(), restored)

    def test_restart_preserves_associations_and_remove_is_durable(self):
        item = self.add(event={"type": "custom", "label": "quiet chuckle"})
        reopened = VocalPaletteStore(self.store_path, self.assets)
        self.assertEqual(reopened.list()["items"][0]["association_id"], item["association_id"])
        reopened.remove(item["association_id"])
        self.assertEqual(VocalPaletteStore(self.store_path, self.assets).list()["items"], [])


if __name__ == "__main__":
    unittest.main()
