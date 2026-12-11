"""Focused contracts for the live, read-only voice tool broker."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicechat.backends import BackendError
from voicechat.voice_tools import ACTIVE, VoiceTools


class LiveVoiceToolsTests(unittest.TestCase):
    def setUp(self):
        self.config = {"tts": {"voice": "Ryan"}}
        self.tools = VoiceTools(self.config, object())

    def test_only_bounded_read_tools_are_advertised_with_catalog_schemas(self):
        definitions = self.tools.definitions()
        self.assertEqual([entry["function"]["name"] for entry in definitions], list(ACTIVE))
        for entry in definitions:
            item = self.tools.tools[entry["function"]["name"]]
            self.assertEqual(entry["function"]["parameters"], item["input_schema"])
        self.assertNotIn("voice_session_set", [entry["function"]["name"] for entry in definitions])

    def test_discovery_is_bounded_and_does_not_advertise_contract_only_operations(self):
        page = self.tools.call("voice_tools_list", {"limit": 2})
        self.assertEqual(len(page["items"]), 2)
        self.assertEqual(page["total_matches"], len(ACTIVE))
        self.assertEqual(page["next_cursor"], "2")
        self.assertEqual(page["read_grants"], ["voice.read"])
        self.assertTrue(all(item["available"] for item in page["items"]))
        expanded = self.tools.call("voice_tools_list", {"include_unavailable": True, "limit": 30})
        unavailable = [item for item in expanded["items"] if not item["available"]]
        self.assertTrue(unavailable)
        self.assertTrue(all(item["reason"] for item in unavailable))

    def test_manual_reads_are_topic_scoped_and_cursor_bounded(self):
        first = self.tools.call("voice_manual_read", {"topic": "discovery", "limit_chars": 256})
        self.assertEqual(len(first["text"]), 256)
        self.assertIsNotNone(first["next_cursor"])
        second = self.tools.call("voice_manual_read", {
            "topic": "discovery", "cursor": first["next_cursor"], "limit_chars": 12000,
        })
        self.assertNotIn("persona_create", first["text"] + second["text"])
        self.assertIsNone(second["next_cursor"])

    @patch("voicechat.voice_tools.runtime_voices", return_value=("Ryan", "English Teacher"))
    def test_runtime_presets_are_inventory_only_and_metadata_is_read_only(self, inventory):
        found = self.tools.call("voice_library_search", {})
        self.assertEqual([item["name"] for item in found["items"]], ["Ryan", "English Teacher"])
        self.assertRegex(found["items"][1]["item_id"], r"^runtime:[0-9a-f]{32}$")
        self.assertIn("no qualification or readiness", found["note"])
        detail = self.tools.call("voice_library_get", {
            "item_id": found["items"][0]["item_id"], "fields": ["summary"],
        })
        self.assertEqual(detail["kind"], "speaker")
        self.assertEqual(detail["qualification"], "not assessed")
        self.assertEqual(inventory.call_count, 2)

    @patch("voicechat.voice_tools.runtime_voices", return_value=("Ryan",))
    def test_capabilities_observe_names_without_claiming_qualification_or_readiness(self, _inventory):
        result = self.tools.call("voice_capabilities_get", {})
        self.assertTrue(result["configured_voice_present"])
        self.assertEqual(result["qualification"], "not assessed")
        self.assertNotIn("ready", result)
        self.assertNotIn("C11", result)

    @patch("voicechat.voice_tools.runtime_voices", return_value=("Ryan",))
    def test_capability_lookup_does_not_silently_substitute_another_build_or_preset(self, inventory):
        with patch.dict(self.tools.config["tts"], runtime_id="test:12", model_revision="model@34",
                        supports_instructions=False):
            declared = self.tools.call("voice_capabilities_get", {})
            self.assertEqual(declared["runtime_id"], "test:12")
            item = self.tools.call("voice_library_search", {})["items"][0]
            selected = self.tools.call("voice_capabilities_get", {
                "runtime_id": declared["runtime_id"], "voice_profile_id": item["item_id"]})
            self.assertEqual((selected["selected_preset"], selected["declared_model_revision"]), ("Ryan", "model@34"))
            self.assertEqual(selected["capabilities"]["delivery_instructions"], "unsupported")
            for args in ({"runtime_id": "build:other"}, {"voice_profile_id": "runtime:other"}):
                with self.subTest(args=args), self.assertRaises(BackendError):
                    self.tools.call("voice_capabilities_get", args)

    def test_model_cannot_supply_grants_or_invoke_unimplemented_mutations(self):
        with self.assertRaises(BackendError):
            self.tools.call("voice_tools_list", {"grants": ["voice.write"]})
        with self.assertRaises(BackendError):
            self.tools.call("voice_session_set", {})
        unavailable = self.tools.call("voice_tools_describe", {"names": ["voice_session_set"]})["items"][0]
        self.assertFalse(unavailable["available"])
        self.assertEqual(unavailable["required_grants"], self.tools.tools["voice_session_set"]["required_grants"])
        with self.assertRaises(BackendError):
            self.tools.call("voice_library_get", {
                "item_id": "runtime:" + "0" * 32, "fields": ["summary", "provenance"],
            })

    def test_runtime_backend_errors_are_preserved(self):
        with patch("voicechat.voice_tools.runtime_voices", side_effect=BackendError("runtime unavailable")):
            with self.assertRaisesRegex(BackendError, "runtime unavailable"):
                self.tools.call("voice_library_search", {})


if __name__ == "__main__":
    unittest.main()
