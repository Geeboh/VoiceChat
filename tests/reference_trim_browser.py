"""Exercise consented reference trimming through the real Firefox Library controls."""
import argparse
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import threading
import wave

from playwright.sync_api import sync_playwright

from browser_generation import ACCESS_TOKEN, FixtureBackend, app_server, launch_browser


def write_reference(path):
    samples = [int(12000 * math.sin(2 * math.pi * 440 * index / 24000))
               for index in range(24000)]
    samples.extend([0] * 24000)
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(24000)
        audio.writeframes(struct.pack("<" + "h" * len(samples), *samples))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    args.report.parent.mkdir(parents=True, exist_ok=True)

    backend = FixtureBackend()
    backend_thread = threading.Thread(target=backend.serve_forever, daemon=True)
    backend_thread.start()
    report = {"browser": "firefox", "status": "running"}
    try:
        with tempfile.TemporaryDirectory(prefix="voicechat-reference-trim-") as temporary:
            root = Path(temporary)
            audio = root / "reference.wav"
            write_reference(audio)
            app, server_thread, url = app_server(backend.server_port, False, root)
            try:
                with sync_playwright() as playwright:
                    browser = launch_browser(playwright.firefox)
                    page = browser.new_page()
                    page.set_default_timeout(15000)
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(url, wait_until="commit")
                    page.get_by_label("Access token").fill(ACCESS_TOKEN)
                    page.get_by_role("button", name="Open VoiceChat").click()
                    page.locator("#workspace").wait_for(state="visible")
                    page.get_by_role("button", name="Audio Library", exact=True).click()
                    page.get_by_label("Audio file").set_input_files(str(audio))
                    page.get_by_label("I have permission to use this voice for the intended purpose.").check()
                    page.get_by_role("button", name="Upload audio", exact=True).click()
                    page.get_by_text("Audio uploaded and validated.", exact=True).wait_for()

                    response = page.request.get(url + "/api/assets",
                                                headers={"Authorization": "Bearer " + ACCESS_TOKEN})
                    assert response.ok, f"Library request failed: {response.status}"
                    original, = response.json()["active"]
                    assert original["kind"] == "reference" and original["audio"]["duration_seconds"] == 2.0
                    original_path = app.app.assets.directory(original["id"]) / original["file"]
                    original_bytes = original_path.read_bytes()

                    reference = page.locator("#assets article").filter(has_text="reference.wav")
                    reference.get_by_label("Start (seconds)").fill("1")
                    reference.get_by_label("End (seconds)").fill("1")
                    consent = reference.get_by_role("checkbox").last
                    create = reference.get_by_role("button", name="Create trimmed reference")
                    assert create.is_disabled()
                    consent.check()
                    create.click()
                    reference.get_by_role("status").filter(
                        has_text="Choose a finite, non-empty range").wait_for()
                    assert original_path.read_bytes() == original_bytes
                    assert len(page.locator("#assets article").all()) == 1
                    report["invalid_range_recovered"] = True

                    reference.get_by_label("Start (seconds)").fill("0.25")
                    reference.get_by_label("End (seconds)").fill("1.25")
                    with page.expect_response(lambda item: item.url.endswith("/api/references/trim") and item.status == 201) as result:
                        create.click()
                    created = result.value.json()["reference"]
                    assert created["id"] != original["id"]
                    assert created["provenance"]["derived_from_id"] == original["id"]
                    assert created["provenance"]["derived_from_sha256"] == original["sha256"]
                    assert created["provenance"]["start_sample"] == "6000"
                    assert created["provenance"]["end_sample"] == "30000"
                    assert created["consent_declared"] is True
                    reference.get_by_role("status").filter(
                        has_text="Created reference.wav (trim)").wait_for()
                    assert original_path.read_bytes() == original_bytes

                    page.get_by_role("button", name="Refresh", exact=True).click()
                    child = page.locator("#assets article").filter(has_text="reference.wav (trim)")
                    child.wait_for()
                    assert page.locator("#assets article").count() == 2
                    assert reference.get_by_text("reference · 2.0 s", exact=False).count() == 1
                    child.locator("select").select_option("wav")
                    with page.expect_download() as download:
                        child.get_by_role("button", name="Download", exact=True).click()
                    trimmed_path = root / "trimmed.wav"
                    download.value.save_as(trimmed_path)
                    probe = subprocess.run(
                        ["ffprobe", "-v", "error", "-show_entries",
                         "stream=codec_name,sample_rate,channels,duration_ts,time_base",
                         "-of", "json", str(trimmed_path)], check=True,
                        capture_output=True, text=True, timeout=10)
                    stream, = json.loads(probe.stdout)["streams"]
                    assert (stream["codec_name"], stream["sample_rate"], stream["channels"],
                            stream["duration_ts"], stream["time_base"]) == (
                                "pcm_s24le", "24000", 1, 24000, "1/24000"), stream
                    assert not errors, errors
                    report.update({"status": "passed", "firefox_version": browser.version,
                                   "source_sha256": original["sha256"],
                                   "trimmed_sha256": created["sha256"],
                                   "trimmed_duration_seconds": created["audio"]["duration_seconds"],
                                   "decoded_trim_shape": stream,
                                   "original_preserved": True, "page_errors": errors})
                    browser.close()
            finally:
                app.shutdown()
                app.server_close()
                server_thread.join(timeout=3)
    finally:
        backend.shutdown()
        backend.server_close()
        backend_thread.join(timeout=3)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
