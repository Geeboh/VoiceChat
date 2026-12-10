"""Exercise durable preset revisions and a resumable synthesis job through Firefox."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import threading

from playwright.sync_api import sync_playwright

from browser_generation import FixtureBackend, app_server, launch_browser, login


def exercise(page, url, backend, directory):
    login(page, url)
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

    page.get_by_role("button", name="Audio Library").click()
    mixer = page.locator("#scene-mixer")
    mixer.get_by_label("Audio library clip").select_option(asset_id)
    with page.expect_response(lambda r: r.url.endswith(f"/{asset_id}/export?format=native") and r.ok):
        mixer.get_by_role("button", name="Add selected clip").click()
    page.get_by_role("button", name="Stop audio & generation").click()
    return {"profile_restored_as": "r3", "session_selected": True, "job_stopped_and_resumed": True,
            "palette_receipt_played": True, "scene_loaded_studio_asset": True,
            "export": stream, "speech_backend": "local fixture", "listening_tested": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    backend = FixtureBackend()
    thread = threading.Thread(target=backend.serve_forever, daemon=True)
    thread.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            app, serving, url = app_server(backend.server_port, False, directory)
            try:
                with sync_playwright() as playwright:
                    browser = launch_browser(playwright.firefox)
                    page = browser.new_page()
                    page.set_default_timeout(12000)
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    report = exercise(page, url, backend, directory)
                    assert not errors, errors
                    report["firefox"] = browser.version
                    browser.close()
            finally:
                app.shutdown()
                app.server_close()
                serving.join(timeout=3)
    finally:
        backend.events["release_stop"].set()
        backend.shutdown()
        backend.server_close()
        thread.join(timeout=3)
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
