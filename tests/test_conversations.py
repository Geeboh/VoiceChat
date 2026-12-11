"""Bounded private conversation persistence and explicit browser callbacks."""
from pathlib import Path
import os
import tempfile
import unittest

from voicechat.conversations import ConversationError, ConversationStore


ROOT = Path(__file__).resolve().parents[1]


class ConversationStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = ConversationStore(self.root)

    def tearDown(self):
        self.temporary.cleanup()

    def test_save_reopen_list_privacy_and_separate_delivery(self):
        turns = [
            {"role": "user", "text": "  exact user text\n"},
            {"role": "assistant", "text": "intended, not confirmed heard", "interrupted": True,
             "delivery": {"instruction": "quietly"}},
        ]
        record = self.store.create("local-owner", {"turns": turns})
        reopened = ConversationStore(self.root)
        self.assertEqual(reopened.load("local-owner", record["conversation_id"])["turns"], turns)
        listed = reopened.list("local-owner")["conversations"][0]
        self.assertEqual(listed["turn_count"], 2)
        self.assertNotIn("turns", listed)
        self.assertNotIn("text", listed)
        self.assertNotIn("delivery", listed)
        self.assertNotIn("exact user text", repr(listed))
        self.assertEqual(reopened.list("another-owner")["conversations"], [])

    def test_optional_titles_search_metadata_and_v1_migration(self):
        first = self.store.create("owner", {
            "title": "Planning notes", "turns": [{"role": "user", "text": "Orchid garden"}]})
        self.assertNotIn("title", self.store.list("owner")["conversations"][0])
        result = self.store.search("owner", "ORCHID")
        self.assertEqual(result["conversations"][0]["title"], "Planning notes")
        self.assertNotIn("turns", result["conversations"][0])
        self.assertNotIn("text", result["conversations"][0])
        self.assertNotIn("Orchid", repr(result))
        revised = self.store.update("owner", first["conversation_id"], 1, {
            "title": "", "turns": [{"role": "user", "text": "Changed"}]})
        self.assertNotIn("title", revised)

        legacy = self.store.create("legacy", {"turns": [{"role": "user", "text": "old"}]})
        path, backup = self.store._paths("legacy")
        state = self.store._read(path, backup)
        state["schema_version"] = 1
        self.store._replace(path, self.store._encode(state))
        legacy_updated = self.store.update("legacy", legacy["conversation_id"], 1, {
            "turns": [{"role": "user", "text": "new"}]})
        self.assertEqual(legacy_updated["revision"], 2)
        self.assertEqual(self.store._decode(path.read_bytes())["schema_version"], 2)

    def test_search_is_bounded_and_returns_only_metadata(self):
        self.store.create("owner", {"turns": [{"role": "user", "text": "needle"}]})
        self.assertEqual(len(self.store.search("owner", "needle")["conversations"]), 1)
        with self.assertRaisesRegex(ConversationError, "at most 200"):
            self.store.search("owner", "x" * 201)

        stored_path = next((self.root / "conversations").glob("*.json"))
        self.assertEqual(os.stat(stored_path).st_mode & 0o777, 0o600)

    def test_update_is_compare_and_swap_and_delete_requires_confirmation(self):
        created = self.store.create("owner", {"turns": [{"role": "user", "text": "first"}]})
        revised = self.store.update("owner", created["conversation_id"], 1,
                                    {"turns": [{"role": "user", "text": "second"}]})
        self.assertEqual(revised["revision"], 2)
        with self.assertRaisesRegex(ConversationError, "revision conflict"):
            self.store.update("owner", created["conversation_id"], 1,
                              {"turns": [{"role": "user", "text": "stale"}]})
        with self.assertRaisesRegex(ConversationError, "requires confirmation"):
            self.store.delete("owner", created["conversation_id"], 2, False)
        self.assertEqual(self.store.load("owner", created["conversation_id"])["turns"][0]["text"], "second")
        self.store.delete("owner", created["conversation_id"], 2, True)
        self.assertEqual(self.store.list("owner")["conversations"], [])
        backup = next((self.root / "conversations").glob("*.json.bak"))
        self.assertNotIn(b"second", backup.read_bytes())
        primary = next((self.root / "conversations").glob("*.json"))
        self.assertNotIn(b"second", primary.read_bytes())

    def test_backup_recovers_corrupt_primary_without_losing_last_good_revision(self):
        created = self.store.create("owner", {"turns": [{"role": "user", "text": "one"}]})
        self.store.update("owner", created["conversation_id"], 1,
                          {"turns": [{"role": "user", "text": "two"}]})
        path = next((self.root / "conversations").glob("*.json"))
        path.write_bytes(b"truncated")
        recovered = self.store.load("owner", created["conversation_id"])
        self.assertEqual((recovered["revision"], recovered["turns"][0]["text"]), (1, "one"))
        self.assertEqual(path.read_bytes(), path.with_name(path.name + ".bak").read_bytes())

    def test_future_schema_does_not_restore_older_backup_over_primary(self):
        created = self.store.create("owner", {"turns": [{"role": "user", "text": "one"}]})
        self.store.update("owner", created["conversation_id"], 1,
                          {"turns": [{"role": "user", "text": "two"}]})
        path = next((self.root / "conversations").glob("*.json"))
        backup = path.with_name(path.name + ".bak")
        previous_backup = backup.read_bytes()
        future = b'{"schema_version":3,"conversations":{}}'
        path.write_bytes(future)
        with self.assertRaisesRegex(ConversationError, "newer schema version"):
            self.store.list("owner")
        self.assertEqual(path.read_bytes(), future)
        self.assertEqual(backup.read_bytes(), previous_backup)


    def test_store_rejects_symlinked_state_ancestor_and_root_before_chmod(self):
        destination = self.root / "destination"
        destination.mkdir(mode=0o755)
        os.chmod(destination, 0o755)
        ancestor = self.root / "state-alias"
        ancestor.symlink_to(destination, target_is_directory=True)
        with self.assertRaisesRegex(ConversationError, "symlink"):
            ConversationStore(ancestor)
        self.assertEqual(os.stat(destination).st_mode & 0o777, 0o755)
        self.assertEqual(list(destination.iterdir()), [])

        state = self.root / "state"
        state.mkdir()
        (state / "conversations").symlink_to(destination, target_is_directory=True)
        with self.assertRaisesRegex(ConversationError, "symlink"):
            ConversationStore(state)
        self.assertEqual(os.stat(destination).st_mode & 0o777, 0o755)
        self.assertEqual(list(destination.iterdir()), [])
        guarded = ConversationStore(self.root / "guarded-state")
        real_root = guarded.root
        real_root.rename(self.root / "moved-root")
        real_root.symlink_to(destination, target_is_directory=True)
        with self.assertRaisesRegex(ConversationError, "symlink"):
            guarded.create("owner", {"turns": [{"role": "user", "text": "blocked"}]})
        self.assertEqual(os.stat(destination).st_mode & 0o777, 0o755)
        self.assertEqual(list(destination.iterdir()), [])

    def test_text_and_schema_bounds_reject_unsafe_or_nonconversation_data(self):
        with self.assertRaisesRegex(ConversationError, "at most 4000"):
            self.store.create("owner", {"turns": [{"role": "user", "text": "x" * 4001}]})
        for unsafe in (
            {"role": "user", "text": "hello", "audio": "AAAA"},
            {"role": "assistant", "text": "hello", "interrupted": "yes"},
            {"role": "user", "text": "hello", "delivery": {"instruction": "x"}},
            {"role": "assistant", "text": "hello", "delivery": {"path": "/tmp/a"}},
        ):
            with self.subTest(turn=unsafe), self.assertRaises(ConversationError):
                self.store.create("owner", {"turns": [unsafe]})
        with self.assertRaisesRegex(ConversationError, "requires turns"):
            self.store.create("owner", {"turns": [{"role": "user", "text": "hello"}], "token": "secret"})


class ConversationBrowserContractTests(unittest.TestCase):
    def test_mount_blocks_active_load_and_reset_invalidates_late_selections(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("Playwright is not installed")
        script = (ROOT / "src" / "voicechat" / "static" / "conversations.js").read_text(encoding="utf-8")
        with sync_playwright() as playwright:
            browser = playwright.firefox.launch(headless=True)
            try:
                page = browser.new_page(accept_downloads=True)
                page.set_default_timeout(30000)
                page.set_content('<main id="conversations"></main>', wait_until="domcontentloaded")
                page.add_script_tag(content=script)
                page.evaluate("""() => {
                  window.active = true;
                  window.restored = [];
                  window.calls = [];
                  window.deferPath = null;
                  window.pending = null;
                  window.api = async (path, body) => {
                    calls.push({path, body});
                    if (deferPath === path) {
                      deferPath = null;
                      return await new Promise(resolve => {
                        window.pending = {path, resolve(value) { window.pending = null; resolve(value); }};
                      });
                    }
                    if (path === '/api/conversations' && !body) return {conversations: [
                      {conversation_id: 'a'.repeat(32), revision: 1, updated_at: 'now', turn_count: 1}
                    ]};
                    if (path === '/api/conversations' && body) return {conversation_id: 'b'.repeat(32), revision: 1};
                    if (path === '/api/conversations/search') return {conversations: [
                      {conversation_id: 'a'.repeat(32), revision: 1, title: 'Search title', turn_count: 1}
                    ]};
                    if (path === '/api/conversations/load') return {conversation_id: 'a'.repeat(32), revision: 1,
                      title: 'Loaded title', turns: [{role: 'assistant', text: 'unconfirmed', interrupted: true}]};
                    return {conversation_id: 'a'.repeat(32), revision: 2};
                  };
                  window.ui = VoiceConversations.mount({root: document.querySelector('#conversations'), api,
                    getSnapshot: () => ({turns: [{role: 'user', text: 'saved exactly'}]}),
                    restoreSnapshot: record => restored.push(record), isGenerationActive: () => active});
                }""")
                self.assertIn("up to 40 turns", page.locator("section").inner_text())
                self.assertIn("up to 20 prior completed messages", page.locator("section").inner_text())
                page.get_by_role("button", name="Load").click()
                self.assertEqual(page.evaluate("calls.filter(call => call.path === '/api/conversations/load').length"), 0)
                self.assertEqual(page.evaluate("restored.length"), 0)
                self.assertIn("Stop the active generation", page.locator('[role="status"]').inner_text())
                page.evaluate("window.active = false")
                page.get_by_role("button", name="Load").click()
                page.wait_for_function("restored.length === 1", timeout=5000)
                self.assertTrue(page.evaluate("restored[0].turns[0].interrupted"))
                page.get_by_role("textbox", name="Conversation title").fill("Private title")
                page.get_by_role("button", name="Save as new").click()
                page.wait_for_function("calls.some(call => call.path === '/api/conversations' && call.body)")
                saved = page.evaluate("calls.find(call => call.path === '/api/conversations' && call.body).body")
                self.assertEqual(saved, {"title": "Private title", "turns": [{"role": "user", "text": "saved exactly"}]})
                page.get_by_role("searchbox", name="Search saved conversations").fill("secret")
                page.get_by_role("button", name="Search").click()
                page.wait_for_function("calls.some(call => call.path === '/api/conversations/search')")
                page.get_by_text("Search title").wait_for()
                self.assertNotIn("saved exactly", page.locator("li").inner_text())
                with page.expect_download() as download_info:
                    page.get_by_role("button", name="Export JSON").click()
                exported = download_info.value
                self.assertEqual(exported.suggested_filename, f"conversation-{'a' * 32}.json")
                self.assertIn('"text": "unconfirmed"', Path(exported.path()).read_text(encoding="utf-8"))
                page.evaluate("deferPath = '/api/conversations'")
                page.get_by_role("button", name="Save as new").click()
                page.wait_for_function("pending?.path === '/api/conversations'", timeout=5000)
                page.evaluate("""() => {
                  ui.resetSelection();
                  pending.resolve({conversation_id: 'c'.repeat(32), revision: 1});
                }""")
                self.assertTrue(page.get_by_role("button", name="Save changes").is_disabled())
                self.assertEqual(page.evaluate("calls.filter(call => call.path === '/api/conversations/update').length"), 0)

                page.evaluate("deferPath = '/api/conversations/load'")
                page.get_by_role("button", name="Load").click()
                page.wait_for_function("pending?.path === '/api/conversations/load'", timeout=5000)
                page.evaluate("""() => {
                  ui.resetSelection();
                  pending.resolve({conversation_id: 'a'.repeat(32), revision: 1,
                    turns: [{role: 'assistant', text: 'late load'}]});
                }""")
                self.assertEqual(page.evaluate("restored.length"), 1)
                self.assertTrue(page.get_by_role("button", name="Save changes").is_disabled())

                page.get_by_role("button", name="Load").click()
                page.wait_for_function("restored.length === 2", timeout=5000)
                page.evaluate("deferPath = '/api/conversations/update'")
                page.get_by_role("button", name="Save changes").click()
                page.wait_for_function("pending?.path === '/api/conversations/update'", timeout=5000)
                page.evaluate("""() => {
                  ui.resetSelection();
                  pending.resolve({conversation_id: 'a'.repeat(32), revision: 2});
                }""")
                self.assertTrue(page.get_by_role("button", name="Save changes").is_disabled())
                self.assertEqual(page.evaluate("calls.filter(call => call.path === '/api/conversations/update').length"), 1)
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
