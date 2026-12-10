"""Firefox UI checks for browser-discovered microphone choices and device removal."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile
import threading
import time

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_generation import ACCESS_TOKEN, FixtureBackend, app_server, login


def start_app(root: Path):
    backend = FixtureBackend()
    backend_thread = threading.Thread(target=backend.serve_forever, daemon=True)
    backend_thread.start()
    app, app_thread, url = app_server(backend.server_port, True, root)
    return app, app_thread, backend, backend_thread, url


def run(diagnostics: Path) -> dict:
    errors: list[dict] = []
    report = {"browser": "firefox", "device_capture_requested": False,
              "permission_granted_by_test": False, "simulated_inputs": ["fixture-mic-a", "fixture-mic-b"],
              "browser_errors": errors}
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="voicechat-device-choice-") as temporary:
        app, thread, backend, backend_thread, url = start_app(Path(temporary))
        try:
            with sync_playwright() as playwright:
                print("phase=firefox-launch", flush=True)
                browser = playwright.firefox.launch(headless=True, timeout=120000)
                report["browser_version"] = browser.version
                page = browser.new_page()
                page.set_default_timeout(10000)
                print(f"phase=firefox-ready version={browser.version}", flush=True)
                page.on("pageerror", lambda error: errors.append({"kind": "pageerror", "message": str(error)}))
                page.on("console", lambda message: errors.append({"kind": "console", "message": message.text})
                       if message.type == "error" else None)
                page.on("request", lambda request: print(f"request={request.url}", flush=True))
                page.on("response", lambda response: print(
                    f"response={response.status} url={response.url}", flush=True))
                page.add_init_script("""(() => {
                  window.__fixtureEnumerationFails = false;
                  window.__fixtureDevices = [
                    {kind: "audioinput", deviceId: "fixture-mic-a", label: "Fixture microphone A"},
                    {kind: "audioinput", deviceId: "fixture-mic-b", label: "Fixture microphone B"},
                    {kind: "audiooutput", deviceId: "fixture-speaker", label: "Not an input"},
                  ];
                  const mediaDevices = navigator.mediaDevices;
                  Object.defineProperty(mediaDevices, "enumerateDevices", {
                    configurable: true, value: async () => {
                      if (window.__fixtureEnumerationFails) throw new Error("fixture enumeration unavailable");
                      return window.__fixtureDevices;
                    },
                  });
                })();""")
                print("phase=page-navigation", flush=True)
                login(page, url)
                print("phase=workspace-ready", flush=True)
                select = page.locator("#microphone")
                page.wait_for_function("document.querySelectorAll('#microphone option').length === 3")
                assert select.locator("option").all_text_contents() == [
                    "System default microphone", "Fixture microphone A", "Fixture microphone B"]
                page.select_option("#microphone", "fixture-mic-b")
                assert page.locator("#microphone-status").inner_text() == "Microphone selected: Fixture microphone B."
                print("phase=explicit-choice", flush=True)
                page.evaluate("""() => {
                  window.__fixtureEnumerationFails = true;
                  navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
                }""")
                page.get_by_text("Microphone list refresh failed", exact=False).wait_for()
                assert select.input_value() == "fixture-mic-b"
                assert "selection is unchanged" in page.locator("#microphone-status").inner_text()
                print("phase=enumeration-failure-preserved", flush=True)

                page.evaluate("""() => {
                  window.__fixtureEnumerationFails = false;
                  window.__fixtureDevices = [
                    {kind: "audioinput", deviceId: "fixture-mic-a", label: "Fixture microphone A"},
                    {kind: "audiooutput", deviceId: "fixture-speaker", label: "Not an input"},
                  ];
                  navigator.mediaDevices.dispatchEvent(new Event("devicechange"));
                }""")

                page.get_by_text("Selected microphone was removed", exact=False).wait_for()
                assert select.input_value() == ""
                assert select.locator("option").all_text_contents() == [
                    "System default microphone", "Fixture microphone A"]
                assert "next turn uses the system default" in page.locator("#microphone-status").inner_text()
                print("phase=removed-fallback-verified", flush=True)
                assert not errors, errors
                report["assertions"] = ["only enumerated audio inputs displayed", "explicit selection reflected",
                                        "enumeration failure preserves selection", "removed selection explained",
                                        "system-default next-turn fallback"]
        finally:
            app.shutdown()
            app.server_close()
            thread.join(timeout=3)
            backend.shutdown()
            backend.server_close()
            backend_thread.join(timeout=3)
    report["elapsed_seconds"] = round(time.monotonic() - started, 3)
    report["status"] = "passed"
    diagnostics.mkdir(parents=True, exist_ok=True)
    (diagnostics / "firefox-device-choice.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--diagnostics-dir", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.diagnostics_dir), indent=2))


if __name__ == "__main__":
    main()
