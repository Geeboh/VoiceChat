"""Source-package integrity, exclusion, archive, and documentation checks."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import package as packaging
import validate_package as validation


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "source"
        self.root.mkdir()
        (self.root / "VERSION").write_text("0.1.0-bootstrap\n")
        (self.root / "README.md").write_text("# Fixture\n\nSource packaging test.\n")
        (self.root / "hello.py").write_text("#!/usr/bin/env python3\nprint('fixture')\n")

    def tearDown(self):
        self.temp.cleanup()

    def test_manifest_covers_all_public_files_once(self):
        self.assertEqual(packaging.write_manifest(self.root), 3)
        self.assertEqual(packaging.check_manifest(self.root), 3)
        self.assertNotIn("MANIFEST.sha256\n", (self.root / packaging.MANIFEST).read_text())

    def test_private_assets_caches_and_local_config_excluded(self):
        private = [".audit/private-evidence.tsv", ".env", "reference.flac", "conversation.opus", "model.gguf", "recording.wav", "secret.key", "secret.pem", "config/config.json", "secrets.env", ".voicechat-source-revision", "dist/old.provenance.json", "__pycache__/cache.pyc", "local/my-notes.md", ".runtime/diagnostics/run/report.json"]
        private.extend(["tts-base-runtime.json", "tts-base-runtime-receipt.json"])
        for name in private:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("private fixture")
        files = packaging.source_files(self.root)
        self.assertEqual(files, ["README.md", "VERSION", "hello.py"])

    def test_runtime_diagnostics_are_excluded_from_source_archive(self):
        diagnostics = self.root / ".runtime" / "diagnostics"
        diagnostics.mkdir(parents=True)
        checksum = diagnostics / "private.sha256"
        note = diagnostics / "private.txt"
        checksum.write_text("private hash")
        note.write_text("private evidence")
        output = self.root / "dist"
        packaging.write_manifest(self.root)
        receipt = packaging.package(self.root, output)
        archive_path = output / "VoiceChat-0.1.0-bootstrap.zip"
        with zipfile.ZipFile(archive_path) as archive:
            names = archive.namelist()
        self.assertEqual(receipt["manifest_files"], 3)
        self.assertIn("VoiceChat-0.1.0-bootstrap/hello.py", names)
        self.assertFalse(any("/.runtime/" in name for name in names))
        self.assertEqual(checksum.read_text(), "private hash")
        self.assertEqual(note.read_text(), "private evidence")

    def test_simple_gitignore_rules_are_honored(self):
        (self.root / ".gitignore").write_text("scratch/\n*.private.json\n")
        for name in ("scratch/notes.md", "config.private.json"):
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("private")
        self.assertEqual(packaging.source_files(self.root), [".gitignore", "README.md", "VERSION", "hello.py"])

    def test_unsupported_gitignore_negation_fails_closed(self):
        (self.root / ".gitignore").write_text("*.json\n!important.json\n")
        with self.assertRaisesRegex(packaging.PackageError, "explicit packaging support"):
            packaging.source_files(self.root)

    def test_changed_or_new_source_invalidates_manifest(self):
        packaging.write_manifest(self.root)
        (self.root / "hello.py").write_text("changed")
        with self.assertRaisesRegex(packaging.PackageError, "differs"):
            packaging.check_manifest(self.root)
        packaging.write_manifest(self.root)
        (self.root / "new.md").write_text("new source")
        with self.assertRaisesRegex(packaging.PackageError, "differs"):
            packaging.check_manifest(self.root)

    def test_manifest_traversal_and_duplicate_entries_rejected(self):
        packaging.write_manifest(self.root)
        text = (self.root / packaging.MANIFEST).read_text()
        for suffix in ("0" * 64 + "  ../escape\n", text.splitlines()[0] + "\n", "0" * 64 + "  MANIFEST.sha256\n"):
            (self.root / packaging.MANIFEST).write_text(text + suffix)
            with self.assertRaisesRegex(packaging.PackageError, "Unsafe"):
                packaging.check_manifest(self.root)

    def test_source_file_and_directory_symlinks_rejected(self):
        link = self.root / "linked.py"
        link.symlink_to(self.root / "hello.py")
        with self.assertRaisesRegex(packaging.PackageError, "Non-regular"):
            packaging.source_files(self.root)
        link.unlink()
        link = self.root / "linked-dir"
        link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(packaging.PackageError, "symlink"):
            packaging.source_files(self.root)

    def test_zip_round_trip_and_repeatable_bytes(self):
        packaging.write_manifest(self.root)
        output = self.root / "dist"
        receipt = packaging.package(self.root, output)
        archive = output / receipt["archive"]
        original = archive.read_bytes()
        second = packaging.package(self.root, output)
        self.assertEqual(archive.read_bytes(), original)
        self.assertEqual(receipt["archive_sha256"], second["archive_sha256"])
        self.assertFalse(receipt["source"]["immutable_release_claim"])
        with zipfile.ZipFile(archive) as bundle:
            names = bundle.namelist()
            self.assertEqual(len(names), 4)
            self.assertTrue(all(name.startswith("VoiceChat-0.1.0-bootstrap/") for name in names))
            self.assertEqual(bundle.read("VoiceChat-0.1.0-bootstrap/hello.py"), (self.root / "hello.py").read_bytes())
            self.assertIsNone(bundle.testzip())

    def test_archive_output_cannot_pollute_source_root(self):
        packaging.write_manifest(self.root)
        with self.assertRaisesRegex(packaging.PackageError, "under dist"):
            packaging.package(self.root, self.root / "docs")

    def test_unsafe_version_cannot_change_output_path(self):
        (self.root / "VERSION").write_text("../../outside")
        packaging.write_manifest(self.root)
        with self.assertRaisesRegex(packaging.PackageError, "safe version"):
            packaging.package(self.root, self.root / "dist")

    def test_markdown_local_links_and_anchors_checked(self):
        page = self.root / "README.md"
        page.write_text("# Fixture\n\n[Here](#fixture)\n")
        validation.validate_markdown(self.root, page)
        page.write_text("# Fixture\n\n[Missing](absent.md)\n")
        with self.assertRaisesRegex(ValueError, "Missing local"):
            validation.validate_markdown(self.root, page)
        page.write_text("# Fixture\n\n[Missing](#wrong-heading)\n")
        with self.assertRaisesRegex(ValueError, "heading"):
            validation.validate_markdown(self.root, page)

    def test_json_duplicate_keys_and_missing_schema_pointer_rejected(self):
        path = self.root / "fixture.json"
        path.write_text('{"key": 1, "key": 2}')
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            validation.read_json(path)
        path.write_text('{"$defs": {"known": {"type": "string"}}, "$ref": "#/$defs/missing"}')
        with self.assertRaisesRegex(ValueError, "Missing JSON pointer"):
            validation.validate_json_references(self.root, path, validation.read_json(path))

    def test_external_links_are_not_claimed_verified(self):
        target, fragment = validation.local_target(self.root, self.root / "README.md", "https://example.invalid/source")
        self.assertIsNone(target)
        self.assertIsNone(fragment)


if __name__ == "__main__":
    unittest.main()
