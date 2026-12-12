"""Exercise durable preset revisions and a resumable synthesis job through Firefox."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import threading

from playwright.sync_api import sync_playwright

from browser_generation import FixtureBackend, app_server, assert_audio_rendered, launch_browser, login, submit_message
from test_clone_studio import MODEL_ID, base_fixture, reference_wav


def exercise_clone(page, backend):
    clone = page.locator("#clone-studio")
    clone.get_by_role("button", name="Connect Base backend", exact=True).click()
    clone.get_by_text("Local Base model ready.", exact=False).wait_for()
    clone.get_by_label("Your voice reference audio").set_input_files(
        {"name": "protocol-fixture.wav", "mimeType": "audio/wav", "buffer": reference_wav()})
    clone.get_by_role("checkbox").first.check()
    clone.get_by_role("button", name="Add reference audio").click()
    clone.get_by_label("Managed reference audio").locator("option").filter(has_text="protocol-fixture").wait_for(state="attached")
    clone.get_by_label("Reference transcript").fill("Protocol fixture.")
    clone.get_by_role("checkbox").nth(1).check()
    clone.get_by_role("button", name="Register voice").click()
    clone.get_by_role("button", name="Remove").wait_for()
    voice = clone.get_by_label("Registered voice", exact=True).input_value()
    clone.get_by_label("Text to speak").fill("Audition fixture.")
    with page.expect_response(lambda r: r.url.endswith("/api/clone-studio/speak") and r.ok):
        clone.get_by_role("button", name="Speak with clone").click()
    page.get_by_text("Ready to listen", exact=True).wait_for(timeout=8000)
    assert page.evaluate("state.lastAudio?.bytes === 32 && !state.current")
    assert backend.speech == [{"input": "Audition fixture.", "voice": voice,
                               "language": "English", "response_format": "pcm"}]
    page.once("dialog", lambda prompt: prompt.accept("DELETE"))
    clone.get_by_role("button", name="Remove").click()
    clone.get_by_text("No clone voices registered.", exact=True).wait_for()
    assert not backend.voices


def exercise_preferences(page, backend):
    dictionary = page.locator("#pronunciation")
    dictionary.get_by_label("Original word or phrase").fill("Fallback")
    dictionary.get_by_label("Speak as").fill("spoken alternative")
    dictionary.get_by_label("Sample text").fill("Fallback reply.")
    dictionary.get_by_role("button", name="Preview pronunciation").click()
    dictionary.get_by_text("spoken alternative reply.", exact=True).wait_for()
    dictionary.get_by_role("button", name="Save pronunciation rule").click()
    dictionary.get_by_text("Pronunciation rule saved.", exact=True).wait_for()
    dictionary.get_by_role("checkbox").check()
    dictionary.get_by_text("Pronunciation lexicon enabled for TTS.", exact=True).wait_for()
    personas = page.locator("#voice-personas")
    personas.get_by_label("Saved voice profile").focus()
    personas.get_by_label("Saved voice profile").select_option(label="Reading voice · r3")
    personas.get_by_label("Persona name").fill("Guide")
    personas.get_by_label("Personality preferences").fill("Cite concrete landmarks.")
    personas.get_by_role("button", name="Save persona").click()
    personas.get_by_role("button", name="Activate in this session").click()
    personas.get_by_text("Persona active in this session: Guide.", exact=True).wait_for()
    page.get_by_role("button", name="Conversation", exact=True).click()
    submit_message(page, "Give a brief reply.")
    assert_audio_rendered(page)
    assert "Fallback reply is rendered." in page.locator("#transcript").inner_text()
    with backend.lock:
        assert any(r.get("text") == "spoken alternative reply is rendered." for r in backend.requests)
    archive = page.locator("#saved-conversations")
    archive.get_by_role("button", name="Save as new").click()
    archive.get_by_text("Conversation saved.", exact=True).wait_for()
    page.get_by_role("button", name="New conversation").click()
    assert archive.get_by_role("button", name="Save changes").is_disabled()
    assert not page.locator("#transcript .turn").count()
    archive.get_by_role("button", name="Load").click()
    archive.get_by_text("Conversation loaded.", exact=True).wait_for()
    assert page.locator("#transcript .assistant > p").inner_text() == "Fallback reply is rendered."
    page.once("dialog", lambda prompt: prompt.accept())
    archive.get_by_role("button", name="Delete").click()
    archive.get_by_text("Conversation deleted.", exact=True).wait_for()
    page.get_by_role("button", name="Voice Laboratory").click()
    personas.get_by_role("button", name="Deactivate persona").click()
    personas.get_by_text("Persona deactivated for this session: Guide.", exact=True).wait_for()
    dictionary.get_by_role("checkbox").uncheck()
    dictionary.get_by_text("Pronunciation lexicon disabled.", exact=True).wait_for()


def exercise(page, url, backend, base, directory, assets):
    login(page, url)
    page.get_by_role("button", name="System", exact=True).click()
    page.get_by_role("button", name="List models from the configured endpoint").click()
    page.get_by_text("Configured model listed. Reported models: fixture-model, other.", exact=False).wait_for()
    page.get_by_role("button", name="Voice Laboratory").click()
    profiles = page.locator("#voice-profiles")
    profiles.get_by_label("Runtime voice preset").select_option("reader")
    profiles.get_by_label("Profile name").fill("Reading voice")
    profiles.get_by_role("button", name="Save profile").click()
    row = profiles.get_by_role("listitem").filter(has_text="Reading voice")
    row.get_by_role("button", name="Edit labels").click()
    profiles.get_by_role("button", name="Save changes").wait_for()
    profiles.get_by_label("Profile name").fill("Narrator")
    profiles.get_by_role("button", name="Save changes").click()
    row = profiles.get_by_role("listitem").filter(has_text="Narrator")
    page.once("dialog", lambda prompt: prompt.accept("r1"))
    row.get_by_role("button", name="History").click()
    restored = profiles.get_by_role("listitem").filter(has_text="Reading voice").filter(has_text="r3")
    restored.get_by_role("button", name="Use in this session").click()
    profiles.get_by_role("status").filter(has_text="Session voice selected").wait_for()
    assert page.locator("#voice").input_value() == "reader"
    exercise_preferences(page, backend)

    page.get_by_role("button", name="Generation Studio", exact=True).click()
    studio = page.locator("#generation-studio")
    studio.get_by_label("Text to synthesize").fill("A cancellable reply for testing.\n\nThe second paragraph.")
    studio.get_by_label("Voice", exact=True).fill("fixture")
    studio.get_by_label("Delivery instruction").fill("Read clearly.")
    studio.get_by_role("button", name="Create generation").click()
    assert backend.events["stop_first_tts"].wait(5), "Studio did not reach the local speech service"
    try:
        page.get_by_role("button", name="Stop audio & generation").click()
    finally:
        backend.events["release_stop"].set()
    studio.get_by_text("cancelled:", exact=False).wait_for()
    studio.get_by_role("button", name="Resume").click()
    with page.expect_download() as download:
        studio.get_by_role("button", name="Download audio").click(timeout=20000)
    path = directory / "output.flac"
    download.value.save_as(path)
    result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,sample_rate,channels,duration_ts",
                             "-of", "json", str(path)], check=True, capture_output=True, timeout=5)
    stream, = json.loads(result.stdout)["streams"]
    assert (stream["codec_name"], stream["sample_rate"], stream["channels"], stream["duration_ts"]) == (
        "flac", "24000", 1, 9600), stream
    asset_id = Path(download.value.suggested_filename).stem
    page.get_by_role("button", name="Voice Laboratory").click()
    palette = page.locator("#vocal-palette")
    palette.get_by_label("Licensed generated or recording asset").select_option(asset_id)
    palette.get_by_label("Nonverbal event type").select_option("sigh")
    palette.get_by_label("License and playback rights").fill("Self-generated QA fixture; local playback authorized.")
    palette.get_by_role("checkbox").check()
    palette.get_by_role("button", name="Add association").click()
    association = palette.get_by_role("listitem").filter(has_text=asset_id)
    with page.expect_response(lambda r: r.url.endswith(f"/{asset_id}/export?format=native") and r.ok):
        association.get_by_role("button", name="Preview").click()
    association.get_by_role("button", name="Remove").click()
    association.wait_for(state="detached")

    exercise_clone(page, base)

    page.get_by_role("button", name="Audio Library").click()
    page.get_by_role("button", name="Preview eligible audio").click()
    page.locator("#retention-status").filter(has_text="0 eligible").wait_for()
    assert not page.get_by_role("button", name="Move reviewed audio to Trash").is_visible()
    mixer = page.locator("#scene-mixer")
    mixer.get_by_label("Audio library clip").select_option(asset_id)
    with page.expect_response(lambda r: r.url.endswith(f"/{asset_id}/export?format=native") and r.ok):
        mixer.get_by_role("button", name="Add selected clip").click()
    page.get_by_role("button", name="Stop audio & generation").click()
    with assets.lock:
        aged = assets.read(asset_id)
        aged["created_at"] -= 31 * 86400
        assets.write_metadata(assets.directory(asset_id), aged)
    page.get_by_role("button", name="Preview eligible audio").click()
    page.locator("#retention-items li").filter(has_text=asset_id).wait_for()
    move = page.get_by_role("button", name="Move reviewed audio to Trash")
    assert move.is_disabled()
    page.get_by_label("Type MOVE TO TRASH").fill("MOVE TO TRASH")
    with page.expect_response(lambda r: r.url.endswith("/api/retention/trash") and r.ok) as moved:
        move.click()
    assert moved.value.json()["moved"] == [asset_id]
    with page.expect_response(lambda r: r.url.endswith(f"/{asset_id}/restore") and r.ok):
        page.locator("#trash").get_by_role("button", name="Restore").click()
    assert assets.read(asset_id)["sha256"] == aged["sha256"]
    return {"profile_restored_as": "r3", "session_selected": True, "job_stopped_and_resumed": True,
            "persona_activated_and_deactivated": True, "dictionary_tts_only": True,
            "palette_receipt_played": True, "scene_loaded_studio_asset": True,
            "saved_conversation_restored_and_deleted": True, "base_fixture_audition_and_delete": True,
            "retention_review_moved_and_restored": True,
            "export": stream, "speech_backend": "local fixture", "listening_tested": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    backend = FixtureBackend()
    thread = threading.Thread(target=backend.serve_forever, daemon=True)
    thread.start()
    base = base_fixture()
    base_thread = threading.Thread(target=base.serve_forever, daemon=True)
    base_thread.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            app, serving, url = app_server(backend.server_port, False, directory, clone_studio={
                "enabled": True, "base_url": f"http://127.0.0.1:{base.server_port}", "model_id": MODEL_ID})
            try:
                with sync_playwright() as playwright:
                    browser = launch_browser(playwright.firefox)
                    page = browser.new_page()
                    page.set_default_timeout(12000)
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    try:
                        report = exercise(page, url, backend, base, directory, app.app.assets)
                    except Exception:
                        print(json.dumps({"page_errors": errors,
                                          "playback": page.locator("#playback-state").inner_text(),
                                          "notice": page.locator("#notification").inner_text()}))
                        raise
                    assert not errors, errors
                    report["firefox"] = browser.version
                    browser.close()
            finally:
                app.shutdown()
                app.server_close()
                serving.join(timeout=3)
    finally:
        base.shutdown()
        base.server_close()
        base_thread.join(timeout=3)
        backend.events["release_stop"].set()
        backend.shutdown()
        backend.server_close()
        thread.join(timeout=3)
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
