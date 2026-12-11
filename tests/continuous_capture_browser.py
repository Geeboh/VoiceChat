"""Exercise continuous capture through chat, recovery, barge-in, archive, and stop."""
import json
import shutil
import tempfile
import threading
import time
from pathlib import Path

from browser_generation import FixtureBackend, app_server, launch_browser, login
from playwright.sync_api import sync_playwright


def wait_until(page, predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert predicate()


def test_continuous_capture_chat_pipeline():
    backend = FixtureBackend()
    backend_thread = threading.Thread(target=backend.serve_forever, daemon=True)
    backend_thread.start()
    app = app_thread = browser = None
    root = Path(tempfile.mkdtemp(prefix="continuous-capture-"))
    try:
        backend.events["release_normal"].set()
        app, app_thread, url = app_server(backend.server_port, strict=True, root=root)
        with sync_playwright() as playwright:
            browser = launch_browser(playwright.firefox)
            assert browser.version == "159.0", browser.version
            page = browser.new_page()
            page.add_init_script("""
              window.audioInputs = [];
              window.failNextCapture = false;
              navigator.mediaDevices.getUserMedia = async () => {
                if (window.failNextCapture) {
                  window.failNextCapture = false;
                  throw new DOMException("Permission denied", "NotAllowedError");
                }
                const context = new AudioContext();
                const destination = context.createMediaStreamDestination();
                window.inputContext = context;
                window.inputDestination = destination;
                window.mockStream = destination.stream;
                window.audioInputs.push({context, stream: destination.stream});
                return destination.stream;
              };
              window.emitMicTone = milliseconds => {
                const oscillator = inputContext.createOscillator();
                const gain = inputContext.createGain(); gain.gain.value = 0.18;
                oscillator.connect(gain); gain.connect(inputDestination);
                oscillator.start(); setTimeout(() => oscillator.stop(), milliseconds);
              };
            """)
            transcriptions = []

            def transcribe(route):
                audio = route.request.post_data_buffer or b""
                transcriptions.append({"type": route.request.headers.get("content-type"), "audio": audio,
                                       "id": route.request.headers["x-generation-id"]})
                if len(transcriptions) == 5:
                    return
                route.fulfill(status=200, content_type="application/json",
                              body=json.dumps({"text": f"continuous utterance {len(transcriptions)}"}))

            page.route("**/api/transcribe", transcribe)
            login(page, url)

            page.get_by_label("Your message").fill("typed before continuous capture")
            page.get_by_role("button", name="Send & listen").click()
            page.get_by_text("Ready to listen", exact=True).wait_for(timeout=8000)
            assert backend.seen("typed before continuous capture", True)
            backend.events["normal_first_tts"].clear()
            backend.events["release_normal"].clear()

            continuous = page.locator("#continuous-turn")
            continuous.get_by_role("checkbox").check()
            page.evaluate("failNextCapture = true")
            continuous.get_by_role("button", name="Start hands-free").click()
            continuous.get_by_role("status").filter(has_text="stopped").wait_for(timeout=8000)
            assert "Permission denied" in page.locator("#notification").inner_text()
            assert continuous.get_by_role("checkbox").is_enabled()
            assert continuous.get_by_role("checkbox").is_checked() is False

            continuous.get_by_role("checkbox").check()
            continuous.get_by_role("button", name="Start hands-free").click()
            continuous.get_by_role("status").filter(has_text="listening").wait_for(timeout=8000)
            assert not page.get_by_role("button", name="Stop audio & generation").is_disabled()

            page.context.set_offline(True)
            continuous.get_by_role("status").filter(has_text="stopped").wait_for(timeout=5000)
            assert continuous.get_by_role("checkbox").is_enabled()
            page.context.set_offline(False)
            continuous.get_by_role("checkbox").check()
            continuous.get_by_role("button", name="Start hands-free").click()
            continuous.get_by_role("status").filter(has_text="listening").wait_for(timeout=8000)
            page.evaluate("inputContext.resume()")

            page.locator("#pause-tolerance").focus()
            page.keyboard.press("End")
            assert page.locator("#pause-value").inner_text() == "4.0 seconds"
            page.evaluate("emitMicTone(500)")
            page.wait_for_timeout(2200)
            assert not transcriptions
            wait_until(page, lambda: len(transcriptions) == 1, timeout=8)
            assert transcriptions[0]["type"] == "audio/wav"
            assert transcriptions[0]["audio"].startswith(b"RIFF")
            assert backend.events["normal_first_tts"].wait(8)

            page.locator("#pause-tolerance").focus()
            page.keyboard.press("Home")
            assert page.locator("#pause-value").inner_text() == "0.8 seconds"
            page.evaluate("inputContext.resume(); emitMicTone(900)")
            wait_until(page, lambda: len(transcriptions) == 2, timeout=8)
            deadline = time.monotonic() + 8
            while not (backend.seen("continuous utterance 1", True) and backend.seen("continuous utterance 2", True)) and time.monotonic() < deadline:
                page.wait_for_timeout(50)
            assert backend.seen("continuous utterance 1", True)
            assert backend.seen("continuous utterance 2", True)
            backend.events["release_normal"].set()
            page.get_by_text("continuous utterance 2", exact=True).wait_for(timeout=8000)
            page.locator("#transcript .assistant").last.wait_for(timeout=8000)
            continuous.get_by_role("status").filter(has_text="listening").wait_for(timeout=8000)

            archive = page.locator("#saved-conversations")
            archive.get_by_role("button", name="Save as new").click()
            archive.get_by_text("Conversation saved.").wait_for(timeout=8000)
            archive.get_by_role("button", name="Load").click()
            archive.get_by_role("status").filter(has_text="Stop the active generation before loading").wait_for(timeout=3000)

            page.get_by_role("button", name="Stop audio & generation").click()
            continuous.get_by_role("status").filter(has_text="stopped").wait_for(timeout=5000)
            assert page.evaluate("mockStream.getAudioTracks()[0].readyState") == "ended"
            assert continuous.get_by_role("checkbox").is_enabled()
            assert not continuous.get_by_role("checkbox").is_checked()
            count = len(transcriptions)
            page.evaluate("emitMicTone(900)")
            page.wait_for_timeout(1200)
            assert len(transcriptions) == count

            continuous.get_by_role("checkbox").check()
            continuous.get_by_role("button", name="Start hands-free").click()
            continuous.get_by_role("status").filter(has_text="listening").wait_for(timeout=8000)
            assert page.evaluate("audioInputs.length") == 3
            page.evaluate("inputContext.resume(); emitMicTone(900)")
            wait_until(page, lambda: len(transcriptions) == 3, timeout=8)
            assert backend.seen("continuous utterance 3", True)
            page.get_by_text("continuous utterance 3", exact=True).wait_for(timeout=8000)
            continuous.get_by_role("status").filter(has_text="listening").wait_for(timeout=8000)

            backend.events["normal_first_tts"].clear()
            backend.events["release_normal"].clear()
            page.evaluate("emitMicTone(900)")
            wait_until(page, lambda: len(transcriptions) == 4, timeout=8)
            assert backend.events["normal_first_tts"].wait(8)
            page.get_by_role("button", name="New conversation").click()
            assert page.locator("#transcript .turn").count() == 0
            backend.events["release_normal"].set()
            page.wait_for_timeout(1200)
            assert page.locator("#transcript .turn").count() == 0
            continuous.get_by_role("status").filter(has_text="stopped").wait_for(timeout=5000)

            continuous.get_by_role("checkbox").check()
            continuous.get_by_role("button", name="Start hands-free").click()
            continuous.get_by_role("status").filter(has_text="listening").wait_for(timeout=8000)
            page.evaluate("inputContext.resume(); emitMicTone(900)")
            wait_until(page, lambda: len(transcriptions) == 5)
            with page.expect_response(lambda response: response.url.endswith("/api/cancel") and response.ok) as cancelled:
                page.get_by_role("button", name="Stop audio & generation").click()
            assert cancelled.value.json()["generation_id"] == transcriptions[-1]["id"]
            continuous.get_by_role("status").filter(has_text="stopped").wait_for(timeout=5000)
            browser.close()
            browser = None
    finally:
        backend.events["release_normal"].set()
        backend.events["release_generation"].set()
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        if app:
            app.shutdown()
            app.server_close()
        if app_thread:
            app_thread.join(timeout=2)
        backend.shutdown()
        backend.server_close()
        backend_thread.join(timeout=2)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    test_continuous_capture_chat_pipeline()
