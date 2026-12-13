"""Offline tool-catalog contracts. Execute this suite in the authorized test VM only."""
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("voice_tool_catalog", ROOT / "tools" / "voice-tools.py")
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


def tool(name, category, topic, description):
    return {"name": name, "category": category, "description": description,
            "execution_status": "contract_only", "required_capabilities": [],
            "required_grants": [], "mutates": name != "voice_list", "job": False,
            "manual_topic": topic,
            "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
            "returns": ["Fixture result"], "errors": ["UNSUPPORTED"]}


class VoiceToolCatalogTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.root = Path(self.work.name) / "repository"
        (self.root / "config").mkdir(parents=True)
        (self.root / "docs").mkdir()
        self.data = {"schema_version": 1, "status": "specification", "execution_connected": False,
                     "manual": {"path": helper.MANUAL_PATH, "topics": [
                         {"id": "voices", "title": "Voices"}, {"id": "personas", "title": "Personas"}]},
                     "tools": [tool("voice_list", "discovery", "voices", "Find available voice identities"),
                               tool("voice_select", "session", "voices", "Change a session voice"),
                               tool("persona_create", "personas", "personas", "Create a fresh persona")]}
        self.manual = ("# Fixture manual\n\n<!-- topic: voices -->\n"
                       "Use `voice_list` to discover. Use `voice_select` to change.\n<!-- /topic -->\n"
                       "<!-- topic: personas -->\nUse `persona_create` to create a persona.\n<!-- /topic -->\n")
        self.save()

    def tearDown(self):
        self.work.cleanup()

    def save(self):
        (self.root / helper.CATALOG_PATH).write_text(json.dumps(self.data), encoding="utf-8")
        (self.root / helper.MANUAL_PATH).write_text(self.manual, encoding="utf-8")

    def call(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = helper.main(list(args), root=self.root)
        response = json.loads(out.getvalue())
        self.assertEqual(response["status"], "contract_only")
        self.assertIs(response["execution_connected"], False)
        self.assertIs(response["specification_only"], True)
        return code, response

    def test_discovery_filters_and_pages_without_claiming_availability(self):
        code, first = self.call("list", "--query", "VOICE", "--limit", "1")
        self.assertEqual(code, 0)
        self.assertEqual(first["result"]["total_matches"], 2)
        self.assertEqual(first["result"]["next_offset"], 1)
        self.assertEqual(first["result"]["items"][0]["name"], "voice_list")
        _, second = self.call("list", "--query", "voice", "--limit", "1", "--offset", "1")
        self.assertEqual(second["result"]["items"][0]["name"], "voice_select")
        self.assertIsNone(second["result"]["next_offset"])
        _, filtered = self.call("list", "--query", "voice", "--category", "session")
        self.assertEqual(filtered["result"]["total_matches"], 1)
        self.assertIn("not verified", filtered["note"])

    def test_openai_export_is_explicitly_not_a_live_advertisement(self):
        code, result = self.call("describe", "voice_select", "--format", "openai")
        self.assertEqual(code, 0)
        self.assertEqual(result["result"]["advertisement"], "not_live")
        definition = result["result"]["definition"]
        self.assertEqual(definition["type"], "function")
        self.assertEqual(definition["function"]["name"], "voice_select")
        self.assertEqual(definition["function"]["parameters"], self.data["tools"][1]["input_schema"])

    def test_manual_paging_has_no_cross_topic_content(self):
        _, result = self.call("manual", "voices", "--limit", "12")
        self.assertEqual(len(result["result"]["text"]), 12)
        self.assertEqual(result["result"]["next_offset"], 12)
        self.assertNotIn("persona_create", result["result"]["text"])
        _, tail = self.call("manual", "voices", "--offset", "12", "--limit", "12000")
        body = helper.manual_sections(self.manual)["voices"]
        self.assertEqual(result["result"]["text"] + tail["result"]["text"], body)

    def test_execute_is_not_a_command_and_helper_never_calls_network_or_processes(self):
        with patch("socket.socket", side_effect=AssertionError("network forbidden")), \
             patch("subprocess.run", side_effect=AssertionError("process forbidden")):
            code, response = self.call("execute", "voice_select")
            self.assertEqual(code, 2)
            self.assertFalse(response["ok"])
            code, response = self.call("describe", "voice_select")
            self.assertEqual(code, 0)
        self.assertEqual(json.loads((self.root / helper.CATALOG_PATH).read_text()), self.data)

    def test_invalid_paging_arguments_return_wrapped_error(self):
        for args in (("list", "--limit", "51"), ("list", "--offset", "-1"),
                     ("manual", "voices", "--limit", "12001"), ("list", "--limit", "bad")):
            with self.subTest(args=args):
                code, response = self.call(*args)
                self.assertEqual(code, 2)
                self.assertFalse(response["ok"])

    def test_fixed_manual_path_blocks_traversal_and_arbitrary_files(self):
        for path in ("../secret.md", "/etc/passwd", "docs/unapproved.md"):
            with self.subTest(path=path):
                self.data["manual"]["path"] = path
                self.save()
                with self.assertRaisesRegex(helper.CatalogError, "fixed repository manual"):
                    helper.load_catalog(self.root)

    def test_symlink_file_directory_and_fifo_are_rejected(self):
        manual = self.root / helper.MANUAL_PATH
        original = manual.read_text()
        outside = Path(self.work.name) / "outside.md"
        outside.write_text(original)
        manual.unlink()
        manual.symlink_to(outside)
        with self.assertRaises(helper.CatalogError):
            helper.load_catalog(self.root)
        manual.unlink()
        os.mkfifo(manual)
        with self.assertRaises(helper.CatalogError):
            helper.load_catalog(self.root)
        manual.unlink()
        (self.root / "docs").rmdir()
        directory = Path(self.work.name) / "elsewhere"
        directory.mkdir()
        (directory / "VOICE-TOOLS-MANUAL.md").write_text(original)
        (self.root / "docs").symlink_to(directory, target_is_directory=True)
        with self.assertRaises(helper.CatalogError):
            helper.load_catalog(self.root)

    def test_duplicate_names_missing_fields_and_live_claims_rejected(self):
        baseline = copy.deepcopy(self.data)
        for change in ("duplicate", "missing", "live"):
            self.data = copy.deepcopy(baseline)
            if change == "duplicate":
                self.data["tools"].append(copy.deepcopy(self.data["tools"][0]))
            elif change == "missing":
                del self.data["tools"][0]["required_grants"]
            else:
                self.data["execution_connected"] = True
            self.save()
            with self.subTest(change=change), self.assertRaises(helper.CatalogError):
                helper.load_catalog(self.root)

    def test_inline_schema_requires_declared_properties_and_no_external_reference(self):
        for schema in ({"type": "object", "properties": {}, "required": ["undeclared"], "additionalProperties": False},
                       {"type": "object", "properties": {"x": {"$ref": "https://example.invalid/schema"}}, "additionalProperties": False},
                       {"type": "object", "properties": {}, "additionalProperties": True}):
            self.data["tools"][0]["input_schema"] = schema
            self.save()
            with self.subTest(schema=schema), self.assertRaises(helper.CatalogError):
                helper.load_catalog(self.root)

    def test_manual_name_coverage_and_marker_integrity_are_checked(self):
        baseline = self.manual
        for text in (baseline.replace("`voice_select`", "`not_voice_select`"),
                     baseline.replace("<!-- topic: personas -->", "<!-- topic: voices -->"),
                     baseline.rsplit("<!-- /topic -->", 1)[0]):
            self.manual = text
            self.save()
            with self.subTest(text=text), self.assertRaises(helper.CatalogError):
                helper.load_catalog(self.root)

    def test_json_duplicate_keys_are_rejected(self):
        path = self.root / helper.CATALOG_PATH
        path.write_text('{"schema_version":1,"schema_version":1}')
        with self.assertRaisesRegex(helper.CatalogError, "Duplicate JSON key"):
            helper.load_catalog(self.root)

    def test_validation_names_its_structural_scope(self):
        code, result = self.call("validate")
        self.assertEqual(code, 0)
        self.assertEqual(result["result"]["tools"], 3)
        self.assertFalse(result["result"]["complete_json_schema_validation"])

    def add_scene_manual(self):
        self.data["manual"]["additional_manuals"] = [{
            "path": helper.SCENE_MANUAL_PATH, "topics": [{"id": "scenes", "title": "Scene control"}]}]
        self.data["tools"].append(tool("scene_create", "scenes", "scenes", "Create an audio scene"))
        (self.root / helper.SCENE_MANUAL_PATH).write_text(
            "# Scene fixture\n<!-- topic: scenes -->\nUse `scene_create` for a bounded scene.\n<!-- /topic -->\n")
        self.save()

    def test_additional_trusted_manual_is_discoverable_with_source_identity(self):
        self.add_scene_manual()
        code, result = self.call("manual", "scenes")
        self.assertEqual(code, 0)
        self.assertEqual(result["result"]["source_path"], helper.SCENE_MANUAL_PATH)
        self.assertIn("scene_create", result["result"]["text"])
        self.assertNotIn("voice_select", result["result"]["text"])
        _, listing = self.call("list", "--category", "scenes")
        self.assertEqual([item["name"] for item in listing["result"]["items"]], ["scene_create"])
        _, validation = self.call("validate")
        self.assertEqual(validation["result"]["manual_sources"], 2)
        self.assertEqual(validation["result"]["manual_topics"], 3)

    def test_additional_manual_cannot_name_arbitrary_path_or_repeat_primary(self):
        for path in ("../private.md", "/etc/passwd", "docs/unknown.md", helper.MANUAL_PATH):
            self.data["manual"]["additional_manuals"] = [{
                "path": path, "topics": [{"id": "scenes", "title": "Scene control"}]}]
            self.save()
            with self.subTest(path=path), self.assertRaisesRegex(helper.CatalogError, "trusted repository manual"):
                helper.load_catalog(self.root)
        self.data["manual"]["additional_manuals"] = {"path": helper.SCENE_MANUAL_PATH}
        self.save()
        with self.assertRaisesRegex(helper.CatalogError, "bounded list"):
            helper.load_catalog(self.root)

    def test_duplicate_topic_across_trusted_manuals_is_rejected(self):
        self.add_scene_manual()
        self.data["manual"]["additional_manuals"][0]["topics"] = [{"id": "voices", "title": "Conflict"}]
        (self.root / helper.SCENE_MANUAL_PATH).write_text(
            "<!-- topic: voices -->\nConflicting duplicate topic.\n<!-- /topic -->\n")
        self.save()
        with self.assertRaisesRegex(helper.CatalogError, "Duplicate declared manual topic"):
            helper.load_catalog(self.root)

    def test_additional_trusted_manual_still_rejects_symlink_files(self):
        self.add_scene_manual()
        path = self.root / helper.SCENE_MANUAL_PATH
        outside = Path(self.work.name) / "scene-outside.md"
        outside.write_text(path.read_text())
        path.unlink()
        path.symlink_to(outside)
        with self.assertRaises(helper.CatalogError):
            helper.load_catalog(self.root)

    def test_published_catalog_and_manual_are_consistent(self):
        data, sections = helper.load_catalog(ROOT)
        self.assertGreaterEqual(len(data["tools"]), 1)
        self.assertEqual(set(sections), {topic["id"] for document in helper.declared_manuals(data["manual"])
                                        for topic in document["topics"]})


if __name__ == "__main__":
    unittest.main()
