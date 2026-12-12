"""Retention is opt-in, receipt-owned and limited to recoverable Trash moves."""
import io
from pathlib import Path
import struct
import sys
import tempfile
import threading
import time
import unittest
import uuid
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from voicechat.assets import Assets
from voicechat.retention import MAX_AGE_DAYS, Retention, RetentionError


def wav_bytes():
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(struct.pack("<h", 400) * 2400)
    return output.getvalue()


class Studio:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir()
        self.lock = threading.RLock()
        self.states = {}

    def _read(self, job_id):
        return self.states[job_id]

    def receipt(self, asset):
        job_id = uuid.uuid4().hex
        (self.root / job_id).mkdir()
        self.states[job_id] = {
            "status": "complete", "asset_id": asset["id"],
            "merge_sha256": asset["source_sha256"], "output_sha256": asset["sha256"],
        }


class Palette:
    def __init__(self):
        self.lock = threading.RLock()
        self.associations = {}

    def _load(self):
        return {"associations": self.associations}


class Clone:
    def __init__(self):
        self.lock = threading.RLock()
        self.enabled = True
        self.entries = []

    def protected_source_ids(self):
        return {entry["asset_id"] for entry in self.entries}


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.assets = Assets(self.root / "assets")
        self.studio = Studio(self.root / "studio")
        self.palette = Palette()
        self.clone = Clone()
        self.retention = Retention(self.assets, self.studio, self.palette, self.clone)

    def tearDown(self):
        self.temporary.cleanup()

    def asset(self, kind="generated", *, owned=False, pinned=False):
        item = self.assets.import_audio(wav_bytes(), "fixture.wav", kind=kind)
        item["created_at"] = time.time() - 400 * 86400
        item["pinned"] = pinned
        self.assets.write_metadata(self.assets.directory(item["id"]), item)
        if owned:
            self.studio.receipt(item)
        return item

    def preview(self, days=365):
        return self.retention.preview(days)

    def test_only_old_receipt_owned_generated_audio_moves_to_trash(self):
        owned = self.asset(owned=True)
        reference = self.asset("reference")
        self.clone.entries.append({"asset_id": reference["id"]})
        foreign = self.asset(owned=False)
        preview = self.preview()
        self.assertEqual([entry["id"] for entry in preview["candidates"]], [owned["id"]])
        self.assertEqual(preview["total_bytes"], owned["size_bytes"])
        self.assertEqual(preview["excluded_counts"]["not_generated"], 1)
        self.assertEqual(preview["excluded_counts"]["unverified_origin"], 1)
        self.assertEqual(self.assets.read(reference["id"])["id"], reference["id"])
        self.assertEqual(self.assets.read(foreign["id"])["id"], foreign["id"])
        result = self.retention.move_to_trash(preview["plan_id"], "MOVE TO TRASH")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["moved"], [owned["id"]])
        self.assertEqual(self.assets.read(owned["id"], trash=True)["id"], owned["id"])
        self.assertEqual(self.assets.read(reference["id"])["id"], reference["id"])
        self.assertEqual(self.assets.read(foreign["id"])["id"], foreign["id"])

    def test_palette_and_clone_holds_are_excluded(self):
        palette_asset = self.asset(owned=True)
        clone_asset = self.asset(owned=True)
        self.palette.associations["hold"] = {"asset": {"asset_id": palette_asset["id"]}}
        self.clone.entries.append({"asset_id": clone_asset["id"]})
        preview = self.preview()
        self.assertEqual(preview["candidate_count"], 0)
        self.assertEqual(preview["excluded_counts"]["palette_held"], 1)
        self.assertEqual(preview["excluded_counts"]["clone_held"], 1)

    def test_changed_candidate_and_new_owned_candidate_reject_stale_scope(self):
        first = self.asset(owned=True)
        preview = self.preview()
        self.assets.pin(first["id"], True)
        with self.assertRaises(RetentionError) as error:
            self.retention.move_to_trash(preview["plan_id"], "MOVE TO TRASH")
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.assets.read(first["id"])["id"], first["id"])

        self.assets.pin(first["id"], False)
        preview = self.preview()
        second = self.asset(owned=True)
        with self.assertRaises(RetentionError) as error:
            self.retention.move_to_trash(preview["plan_id"], "MOVE TO TRASH")
        self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.assets.read(first["id"])["id"], first["id"])
        self.assertEqual(self.assets.read(second["id"])["id"], second["id"])

    def test_foreign_file_blocks_scope_and_remains_untouched(self):
        owned = self.asset(owned=True)
        preview = self.preview()
        foreign = self.assets.directory(owned["id"]) / "foreign.bin"
        foreign.write_bytes(b"foreign data")
        with self.assertRaises(RetentionError) as error:
            self.retention.move_to_trash(preview["plan_id"], "MOVE TO TRASH")
        self.assertEqual(error.exception.status, 409)
        self.assertTrue(foreign.exists())
        self.assertEqual(self.assets.read(owned["id"])["id"], owned["id"])

    def test_io_failure_reports_partial_movement(self):
        first = self.asset(owned=True)
        second = self.asset(owned=True)
        preview = self.preview()
        original_trash = self.assets.trash
        calls = 0

        def fail_second(identifier):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("fixture failure")
            return original_trash(identifier)

        self.assets.trash = fail_second
        result = self.retention.move_to_trash(preview["plan_id"], "MOVE TO TRASH")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["moved_count"], 1)
        self.assertEqual(result["not_moved_count"], 1)
        self.assertEqual(set(result["moved"] + result["not_moved"]), {first["id"], second["id"]})
        self.assertEqual(len(self.assets.inventory()["trash"]), 1)

    def test_preview_bounds_and_exact_confirmation(self):
        for value in (0, MAX_AGE_DAYS + 1, True, 1.5):
            with self.subTest(value=value), self.assertRaises(RetentionError):
                self.preview(value)
        preview = self.preview()
        for confirmation in ("", "move to trash", "PURGE"):
            with self.subTest(confirmation=confirmation), self.assertRaises(RetentionError):
                self.retention.move_to_trash(preview["plan_id"], confirmation)
        self.assertEqual(self.assets.inventory()["trash"], [])


if __name__ == "__main__":
    unittest.main()
