"""Regression checks for verified, non-destructive audio pack imports."""
import copy
import http.client
import hashlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import warnings
import threading
import wave
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from voicechat.assets import AssetError, Assets
from voicechat.config import DEFAULTS
from voicechat.server import Application, Server


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class AudioPackTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        audio = io.BytesIO()
        with wave.open(audio, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(24000)
            wav.writeframes(b"\0\0" * 2400)
        source = Assets(self.root / "source")
        asset = source.import_audio(audio.getvalue(), "voice.wav")
        export = self.root / "export"
        export.mkdir()
        self.pack_path = source.export(asset["id"], "pack", export)
        self.pack = self.pack_path.read_bytes()
        with zipfile.ZipFile(io.BytesIO(self.pack)) as archive:
            self.files = {name: archive.read(name) for name in archive.namelist()}
        self.identifier = asset["id"]

    @staticmethod
    def make_pack(files):
        checksums = "".join(f"{hashlib.sha256(value).hexdigest()}  {name}\n"
                             for name, value in files.items() if name != "SHA256SUMS")
        files = dict(files)
        files["SHA256SUMS"] = checksums.encode("ascii")
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
            for name, value in files.items():
                if name != "SHA256SUMS":
                    archive.writestr(name, value)
            archive.writestr("SHA256SUMS", files["SHA256SUMS"])
        return output.getvalue()

    def target(self):
        return Assets(self.root / "target")

    def assert_rejected_cleanly(self, assets, pack, max_bytes=1024 * 1024):
        with self.assertRaises(AssetError):
            assets.import_pack(pack, max_bytes)
        self.assertEqual(assets.inventory()["active"], [])
        self.assertEqual(list((assets.root / "tmp").iterdir()), [])

    def test_repository_export_round_trips_without_changing_asset_identity(self):
        target = self.target()
        imported = target.import_pack(self.pack, 1024 * 1024)
        self.assertEqual(imported["id"], self.identifier)
        inventory = target.inventory()["active"]
        self.assertEqual([item["id"] for item in inventory], [self.identifier])
        data = target.read(self.identifier)
        self.assertEqual((target.directory(self.identifier) / data["file"]).read_bytes(),
                         (self.root / "source" / "active" / self.identifier / data["file"]).read_bytes())

    def test_long_delivery_annotation_round_trips_in_audio_pack(self):
        source = Assets(self.root / "source")
        source.annotate(self.identifier, {"delivery": "x" * 1001})
        export = self.root / "long-export"
        export.mkdir()
        pack = source.export(self.identifier, "pack", export)
        imported = self.target().import_pack(pack.read_bytes(), 1024 * 1024)
        self.assertEqual(imported["annotations"]["delivery"], "x" * 1001)

    def test_local_capabilities_are_recomputed_and_annotations_validated(self):
        target = self.target()
        forged = dict(self.files)
        manifest = json.loads(forged["manifest.json"])
        manifest["can_flac"] = False
        manifest["consent_declared"] = True
        manifest["in_use"] = True
        forged["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
        imported = target.import_pack(self.make_pack(forged), 1024 * 1024)
        stored = target.read(self.identifier)
        self.assertTrue(imported["can_flac"])
        self.assertFalse(imported["in_use"])
        self.assertTrue(stored["can_flac"])
        self.assertFalse(stored["in_use"])
        self.assertFalse(stored["consent_declared"])
        authorized = Assets(self.root / "authorized")
        allowed = authorized.import_pack(self.make_pack(forged), 1024 * 1024, consent=True)
        self.assertTrue(allowed["consent_declared"])


    def test_import_route_requires_auth_and_accepts_bounded_pack_upload(self):
        config = copy.deepcopy(DEFAULTS)
        config["access_token"] = "test-token-" + "x" * 32
        config["audio_dir"] = str(self.root / "http-assets")
        config["max_upload_bytes"] = 1024 * 1024
        app = Application(config)
        server = Server(("127.0.0.1", 0), app)
        config["allowed_origins"] = [f"http://127.0.0.1:{server.server_port}"]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            connection.request("POST", "/api/assets/import-pack", body=self.pack,
                               headers={"Content-Type": "application/octet-stream"})
            response = connection.getresponse()
            self.assertEqual(response.status, 401)
            response.read()
            connection.close()
            self.assertEqual(app.assets.inventory()["active"], [])
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            connection.putrequest("POST", "/api/assets/import-pack")
            connection.putheader("Authorization", "Bearer " + config["access_token"])
            connection.putheader("Content-Type", "application/octet-stream")
            connection.putheader("Content-Length", str(config["max_upload_bytes"] + 64 * 1024 + 1025))
            connection.endheaders()
            response = connection.getresponse()
            self.assertEqual(response.status, 413)
            response.read()
            connection.close()


            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            connection.request("POST", "/api/assets/import-pack", body=self.pack,
                               headers={"Authorization": "Bearer " + config["access_token"],
                                        "Content-Type": "application/octet-stream",
                                        "Origin": f"http://127.0.0.1:{server.server_port}"})
            response = connection.getresponse()
            raw = response.read()
            self.assertEqual(response.status, 201, raw)
            imported = json.loads(raw)
            self.assertEqual(imported["id"], self.identifier)
            connection.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)

    def test_duplicate_traversal_and_symlink_members_are_rejected(self):
        target = self.target()
        duplicate = io.BytesIO()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(duplicate, "w", compression=zipfile.ZIP_STORED) as archive:
                for name, value in self.files.items():
                    archive.writestr(name, value)
                archive.writestr("manifest.json", self.files["manifest.json"])
        self.assert_rejected_cleanly(target, duplicate.getvalue())

        traversal = dict(self.files)
        audio_name = json.loads(traversal["manifest.json"])["file"]
        traversal["../outside.wav"] = traversal.pop(audio_name)
        self.assert_rejected_cleanly(target, self.make_pack(traversal))

        linked = io.BytesIO()
        with zipfile.ZipFile(linked, "w", compression=zipfile.ZIP_STORED) as archive:
            for name, value in self.files.items():
                info = zipfile.ZipInfo(name)
                if name.endswith(".flac"):
                    info.external_attr = 0o120777 << 16
                    value = b"outside.wav"
                archive.writestr(info, value)
        self.assert_rejected_cleanly(target, linked.getvalue())

        encrypted = bytearray(self.pack)
        encrypted[encrypted.find(b"PK\x03\x04") + 6] |= 1
        encrypted[encrypted.find(b"PK\x01\x02") + 8] |= 1
        self.assert_rejected_cleanly(target, bytes(encrypted))

    def test_corrupt_audio_and_forged_manifest_fields_are_rejected(self):
        target = self.target()
        corrupt = dict(self.files)
        audio_name = json.loads(corrupt["manifest.json"])["file"]
        corrupt[audio_name] = bytes([corrupt[audio_name][0] ^ 1]) + corrupt[audio_name][1:]
        self.assert_rejected_cleanly(target, self.make_pack(corrupt))
        duplicate_field = dict(self.files)
        raw_manifest = duplicate_field["manifest.json"].decode()
        close = raw_manifest.rfind("}")
        duplicate_field["manifest.json"] = (
            raw_manifest[:close] + f',\n  "id": "{self.identifier}"\n' + raw_manifest[close:]
        ).encode()
        self.assert_rejected_cleanly(target, self.make_pack(duplicate_field))

        for field, value in (("duration_seconds", 99), ("codec", "forged"), ("kind", "unknown"),
                             ("annotations", []), ("provenance", [])):
            forged = dict(self.files)
            manifest = json.loads(forged["manifest.json"])
            if field in {"duration_seconds", "codec"}:
                manifest["audio"][field] = value
            else:
                manifest[field] = value
            forged["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
            with self.subTest(field=field):
                self.assert_rejected_cleanly(target, self.make_pack(forged))

    def test_expansion_limit_and_id_collision_preserve_existing_files(self):
        target = self.target()
        audio_name = json.loads(self.files["manifest.json"])["file"]
        with self.assertRaisesRegex(AssetError, "limit"):
            target.import_pack(self.pack, len(self.files[audio_name]) - 1)
        self.assertEqual(target.inventory()["active"], [])

        target.import_pack(self.pack, len(self.files[audio_name]))
        foreign = target.directory(self.identifier) / "foreign.bin"
        foreign.write_bytes(b"leave this file alone")
        with self.assertRaisesRegex(AssetError, "already exists"):
            target.import_pack(self.pack, len(self.files[audio_name]))
        self.assertEqual(foreign.read_bytes(), b"leave this file alone")



if __name__ == "__main__":
    unittest.main()
