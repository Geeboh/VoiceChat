"""Versioned persona, profile provenance, and browser callback contracts."""
from pathlib import Path
import tempfile
import unittest

from voicechat.personas import PersonaError, PersonaStore
from voicechat.profiles import ProfileStore


ROOT = Path(__file__).resolve().parents[1]


class PersonaStoreTests(unittest.TestCase):
    voices = ["Aster", "Borealis"]

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.profiles = ProfileStore(self.root / "profiles.json", runtime_id="runtime-a",
                                     model_revision="model-a")
        self.profile = self.profiles.create("Aster", "Saved voice", self.voices)
        self.store = PersonaStore(self.root / "personas.json", self.profiles)

    def tearDown(self):
        self.temporary.cleanup()

    def create(self):
        return self.store.create(self.profile["item_id"], self.profile["revision"], "Rowan",
                                 description="Patient navigator", personality="Dry humour; concise")

    def test_revision_restore_restart_and_default_listing_privacy(self):
        persona = self.create()
        revised = self.store.update(persona["persona_id"], "r1", personality="Warm and precise")
        reopened = PersonaStore(self.root / "personas.json", self.profiles)
        self.assertEqual(reopened.get(persona["persona_id"])["personality"], "Warm and precise")
        restored = reopened.restore(persona["persona_id"], "r2", "r1")
        self.assertEqual((restored["revision"], restored["personality"]), ("r3", "Dry humour; concise"))
        self.assertEqual((restored["profile_id"], restored["profile_revision"]),
                         (self.profile["item_id"], self.profile["revision"]))
        history = reopened.history(persona["persona_id"])["revisions"]
        self.assertEqual([item["revision"] for item in history], ["r1", "r2", "r3"])
        self.assertTrue(all("description" not in item and "personality" not in item for item in history))
        listed = reopened.list()["personas"][0]
        self.assertNotIn("description", listed)
        self.assertNotIn("personality", listed)
        self.assertNotIn("Dry humour", repr(listed))
        self.assertEqual(revised["profile_revision"], self.profile["revision"])

    def test_profile_id_and_revision_must_exist_and_binding_cannot_change(self):
        with self.assertRaisesRegex(PersonaError, "revision is unavailable"):
            self.store.create(self.profile["item_id"], "r99", "Rowan")
        persona = self.create()
        with self.assertRaisesRegex(PersonaError, "Only name, description and personality"):
            self.store.update(persona["persona_id"], "r1", profile_id="profile:other")
        other = self.profiles.create("Borealis", "Other", self.voices)
        with self.assertRaisesRegex(PersonaError, "Only name, description and personality"):
            self.store.update(persona["persona_id"], "r1", profile_id=other["item_id"])

    def test_conflicting_revisions_do_not_overwrite_and_restore_is_new_revision(self):
        persona = self.create()
        self.store.update(persona["persona_id"], "r1", name="Rowan 2")
        with self.assertRaisesRegex(PersonaError, "revision conflict"):
            self.store.update(persona["persona_id"], "r1", name="Lost update")
        with self.assertRaisesRegex(PersonaError, "revision conflict"):
            self.store.restore(persona["persona_id"], "r1", "r1")
        self.assertEqual(self.store.get(persona["persona_id"])["name"], "Rowan 2")

    def test_activation_resolves_exact_binding_and_rejects_unavailable_provenance(self):
        persona = self.create()
        self.profiles.update(self.profile["item_id"], "r1", self.voices, name="Renamed profile")
        snapshot = self.store.resolve_for_activation(persona["persona_id"], self.voices)
        self.assertEqual(snapshot["profile"], {"item_id": self.profile["item_id"], "revision": "r1",
                                              "voice": "Aster", "runtime_id": "runtime-a",
                                              "model_revision": "model-a"})
        self.assertEqual((snapshot["persona_id"], snapshot["revision"], snapshot["personality"]),
                         (persona["persona_id"], "r1", "Dry humour; concise"))
        with self.assertRaisesRegex(PersonaError, "provenance is unavailable"):
            self.store.resolve_for_activation(persona["persona_id"], ["Borealis"])
        changed_runtime = ProfileStore(self.root / "profiles.json", runtime_id="runtime-b",
                                       model_revision="model-a")
        with self.assertRaisesRegex(PersonaError, "provenance is unavailable"):
            PersonaStore(self.root / "personas.json", changed_runtime).resolve_for_activation(
                persona["persona_id"], self.voices)

    def test_corrupt_store_is_preserved_and_text_bounds_are_checked(self):
        persona = self.create()
        path = self.root / "personas.json"
        backup = path.with_name(path.name + ".bak").read_bytes()
        with self.assertRaisesRegex(PersonaError, "at most 4096"):
            self.store.update(persona["persona_id"], "r1", personality="x" * 4097)
        path.write_bytes(b'{"schema_version":9,"private":"preserve"}')
        with self.assertRaisesRegex(PersonaError, "unsupported or invalid shape"):
            PersonaStore(path, self.profiles)
        self.assertEqual(path.read_bytes(), b'{"schema_version":9,"private":"preserve"}')
        self.assertEqual((self.root / "personas.json.bak").read_bytes(), backup)


class PersonaBrowserContractTests(unittest.TestCase):
    def test_ui_uses_injected_session_callbacks_and_keeps_personality_out_of_list(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("Playwright is not installed")
        script = (ROOT / "src" / "voicechat" / "static" / "personas.js").read_text(encoding="utf-8")
        with sync_playwright() as playwright:
            browser = playwright.firefox.launch(headless=True)
            try:
                page = browser.new_page()
                page.set_content('<main id="personas"></main>')
                page.add_script_tag(content=script)
                page.evaluate("""() => {
                  const saved = [];
                  const profile = {item_id: 'profile:one', revision: 'r1', name: 'Saved',
                    runtime_status: 'listed', provenance_status: 'current'};
                  window.profileData = [profile];
                  window.apiCalls = [];
                  window.api = async (url, body) => {
                    window.apiCalls.push(url);
                    if (url === '/api/voice-profiles') return {profiles: window.profileData};
                    if (url === '/api/voice-personas' && !body) return {personas: saved.map(item => ({
                      persona_id: item.persona_id, revision: item.revision, name: item.name,
                      profile_id: item.profile_id, profile_revision: item.profile_revision
                    }))};
                    if (url === '/api/voice-personas' && body) {
                      const item = {persona_id: 'persona:one', revision: 'r1', ...body};
                      saved.push(item);
                      window.createdBody = body;
                      return item;
                    }
                    if (url === '/api/voice-personas/persona%3Aone') return saved[0];
                    throw new Error(`unexpected API call ${url}`);
                  };
                  window.activationCalls = [];
                  window.deactivationCalls = [];
                  window.pauseActivation = false;
                  window.personaUi = VoicePersonas.create({container: document.querySelector('#personas'), api: window.api,
                    activatePersona: async item => {
                      window.activationCalls.push(item);
                      if (window.pauseActivation) await new Promise(resolve => { window.releaseActivation = resolve; });
                    },
                    deactivatePersona: async item => window.deactivationCalls.push(item)});
                }""")
                page.wait_for_function("document.querySelector('[aria-label=\"Saved voice profile\"] option')")
                page.get_by_label("Persona name").fill("Rowan")
                page.get_by_label("Persona description").fill("Patient guide")
                page.get_by_label("Personality preferences").fill("private personality text")
                page.get_by_role("button", name="Save persona").click()
                page.get_by_role("button", name="Activate in this session").wait_for()
                created = page.evaluate("window.createdBody")
                self.assertEqual(created, {"profile_id": "profile:one", "profile_revision": "r1",
                                          "name": "Rowan", "description": "Patient guide",
                                          "personality": "private personality text"})
                self.assertNotIn("private personality text", page.locator("#personas").inner_text())
                page.evaluate("""() => window.profileData.push({item_id: 'profile:two', revision: 'r2',
                  name: 'New saved voice', runtime_status: 'listed', provenance_status: 'current'})""")
                page.get_by_label("Saved voice profile").focus()
                page.wait_for_function("document.querySelectorAll('[aria-label=\"Saved voice profile\"] option').length === 2")
                page.evaluate("window.pauseActivation = true")
                page.get_by_role("button", name="Activate in this session").click()
                page.wait_for_function("window.activationCalls.length === 1")
                self.assertEqual(page.evaluate("window.activationCalls[0]"),
                                 {"persona_id": "persona:one", "revision": "r1"})
                page.evaluate("window.personaUi.syncActive(null); window.releaseActivation()")
                deactivate = page.get_by_role("button", name="Deactivate persona")
                self.assertTrue(deactivate.is_disabled())
                page.evaluate("window.personaUi.syncActive({persona_id: 'persona:one', revision: 'r1'})")
                page.get_by_role("button", name="Deactivate persona").click()
                page.wait_for_function("window.deactivationCalls.length === 1")
                self.assertEqual(page.evaluate("window.deactivationCalls[0]"),
                                 {"persona_id": "persona:one", "revision": "r1"})
                before_sync = page.evaluate("window.apiCalls.length")
                synced = deactivate.evaluate("""button => {
                  window.personaUi.syncActive({persona_id: 'persona:stale', revision: 'r9'});
                  const enabled = !button.disabled;
                  window.personaUi.syncActive(null);
                  return {enabled, cleared: button.disabled, apiCalls: window.apiCalls.length};
                }""")
                self.assertTrue(synced["enabled"])
                self.assertTrue(synced["cleared"])
                self.assertEqual(synced["apiCalls"], before_sync)
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
