"""Private preset profile persistence and revision contracts."""
from pathlib import Path
import os
import json
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicechat.profiles import ProfileError, ProfileStore


class ProfileStoreTests(unittest.TestCase):
    voices = ["Aster", "Borealis"]

    def store(self, path, *, runtime="qwen-tts-local", model="Qwen3-TTS-0.6B"):
        return ProfileStore(path, runtime_id=runtime, model_revision=model)

    def test_disk_restart_history_restore_and_existing_metadata_preservation(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "private" / "voice-profiles.json"
            first = self.store(path)
            created = first.create("Aster", "Warm", self.voices, description="User label", tags=["calm"])
            original = first.get(created["item_id"], self.voices)
            updated = first.update(created["item_id"], "r1", self.voices, name="Clear", tags=["bright"])
            restarted = self.store(path)
            self.assertEqual(restarted.get(created["item_id"], self.voices)["name"], "Clear")
            schema = json.loads((ROOT / "schemas" / "voice-library-entry.schema.json").read_text())
            persisted = json.loads(path.read_text())
            saved = persisted["profiles"][created["item_id"]]["revisions"][-1]
            self.assertLessEqual(set(saved), set(schema["properties"]))
            self.assertTrue(set(schema["required"]) <= set(saved))
            self.assertEqual(created["provenance_status"], "current")
            self.assertEqual(created["voice"], "Aster")
            self.assertEqual(restarted.history(created["item_id"]), [
                {key: value for key, value in original.items() if key not in {
                    "voice", "runtime_status", "provenance_status", "qualification_status"}},
                {key: value for key, value in updated.items() if key not in {
                    "voice", "runtime_status", "provenance_status", "qualification_status"}},
            ])
            restored = restarted.restore(created["item_id"], "r2", "r1", self.voices)
            self.assertEqual((restored["revision"], restored["name"], restored["tags"]), ("r3", "Warm", ["calm"]))
            self.assertEqual(restored["lineage"]["model_revision"], "Qwen3-TTS-0.6B")
            self.assertEqual(restored["qualification_status"], "unqualified")
            self.assertEqual(restarted.get(created["item_id"], ["Borealis"])["runtime_status"], "missing")
            self.assertEqual(restarted.get(created["item_id"], self.voices)["runtime_status"], "listed")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertTrue(path.with_name(path.name + ".bak").exists())

    def test_stale_update_and_restore_conflict_without_losing_current_record(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "profiles.json"
            store = self.store(path)
            item = store.create("Aster", "One", self.voices)
            store.update(item["item_id"], "r1", self.voices, name="Two")
            with self.assertRaisesRegex(ProfileError, "revision conflict"):
                store.update(item["item_id"], "r1", self.voices, name="Stale")
            with self.assertRaisesRegex(ProfileError, "revision conflict"):
                store.restore(item["item_id"], "r1", "r1", self.voices)
            self.assertEqual(store.get(item["item_id"], self.voices)["name"], "Two")
            self.assertEqual([entry["revision"] for entry in store.history(item["item_id"])], ["r1", "r2"])

    def test_create_rejects_unlisted_presets_and_profile_reports_missing_separately(self):
        with tempfile.TemporaryDirectory() as root:
            store = self.store(Path(root) / "profiles.json")
            with self.assertRaisesRegex(ProfileError, "missing from the current runtime catalog"):
                store.create("Not installed", "Invalid", self.voices)
            item = store.create("Aster", "Saved", self.voices)
            missing = store.get(item["item_id"], ["Borealis"])
            self.assertIsNone(missing["voice"])
            self.assertEqual(missing["runtime_status"], "missing")
            self.assertEqual(missing["qualification_status"], "unqualified")
            other_provenance = self.store(
                Path(root) / "profiles.json", runtime="other-runtime", model="Other-Model"
            ).get(item["item_id"], self.voices)
            self.assertEqual(other_provenance["runtime_status"], "listed")
            self.assertEqual(other_provenance["provenance_status"], "different")

    def test_backup_and_unknown_version_refusal_preserve_existing_private_data(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "profiles.json"
            store = self.store(path)
            item = store.create("Aster", "Private", self.voices)
            previous = path.read_bytes()
            store.update(item["item_id"], "r1", self.voices, description="Still private")
            self.assertEqual(path.with_name(path.name + ".bak").read_bytes(), previous)
            unknown = b'{"schema_version":9,"profiles":{"untouched":"private"}}'
            path.write_bytes(unknown)
            with self.assertRaisesRegex(ProfileError, "Unsupported voice profile store version"):
                self.store(path)
            self.assertEqual(path.read_bytes(), unknown)
            self.assertEqual(path.with_name(path.name + ".bak").read_bytes(), previous)

    def test_failed_primary_replace_rolls_back_without_losing_the_valid_file(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "profiles.json"
            store = self.store(path)
            item = store.create("Aster", "Private", self.voices)
            original = path.read_bytes()
            real_replace = os.replace

            def fail_primary(source, destination):
                if Path(destination) == path:
                    raise OSError("injected atomic replace failure")
                return real_replace(source, destination)

            with patch("voicechat.profiles.os.replace", side_effect=fail_primary):
                with self.assertRaisesRegex(OSError, "injected"):
                    store.update(item["item_id"], "r1", self.voices, name="Lost")
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(path.with_name(path.name + ".bak").read_bytes(), original)
            self.assertEqual(self.store(path).get(item["item_id"], self.voices)["name"], "Private")

    def test_store_rejects_symlink_and_nonregular_path_without_following_or_blocking(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            target = root / "private-data"
            target.write_bytes(b"preserve this")
            link = root / "profiles.json"
            link.symlink_to(target)
            with self.assertRaises(ProfileError):
                self.store(link)
            self.assertTrue(link.is_symlink())
            self.assertEqual(target.read_bytes(), b"preserve this")
            link.unlink()
            os.mkfifo(link)
            with self.assertRaisesRegex(ProfileError, "regular file"):
                self.store(link)


    def test_unknown_provenance_is_rejected_before_store_initialization(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "profiles.json"
            with self.assertRaisesRegex(ProfileError, "known model_revision is required"):
                ProfileStore(path, runtime_id="qwen-tts-local", model_revision="")
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
