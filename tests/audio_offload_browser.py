"""Firefox browser acceptance for local worker audio analysis and target refusal."""
from __future__ import annotations

import argparse
import copy
import io
import json
from pathlib import Path
import math
import re
import struct
import tempfile
import threading
import time
import wave

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from voicechat.config import DEFAULTS
from voicechat.server import Application, Server

LOGIN_TOKEN = "audio-offload-browser-token-" + "x" * 32
STATIC = Path(__file__).resolve().parents[1] / "src" / "voicechat" / "static"


def wav(samples: bytes, frames: int) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(48000)
        stream.writeframes(samples * frames)
    return output.getvalue()


def start_app(root: Path):
    config = copy.deepcopy(DEFAULTS)
    config.update({"listen_host": "127.0.0.1", "listen_port": 0, "access_token": LOGIN_TOKEN,
                   "state_dir": str(root / "state"), "audio_dir": str(root / "audio")})
    app = Server((config["listen_host"], config["listen_port"]), Application(config))
    config["listen_port"] = app.server_port
    thread = threading.Thread(target=app.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return app, thread, f"http://127.0.0.1:{app.server_port}"


def open_library(page, url: str) -> None:
    page.goto(url, wait_until="domcontentloaded")
    page.get_by_label("Access token").fill(LOGIN_TOKEN)
    with page.expect_response(lambda response: response.url.endswith("/api/session-voice")) as session_response:
        page.get_by_role("button", name="Open VoiceChat").click()
    assert session_response.value.status == 201, (
        f"session creation failed: {session_response.value.status} {session_response.value.text()}")
    page.locator("#workspace").wait_for(state="visible")
    page.get_by_role("button", name="Audio Library").click()
    page.locator('#offload-target option[value="cpu"]').wait_for(state="attached")
    page.wait_for_function("document.querySelector('#offload-target option[value=cpu]').disabled === false")
    page.wait_for_function("!document.querySelector('#offload-status').textContent.includes('Checking WebGPU compute')")

def wait_result(page, sample_count: int, errors: list[dict]) -> str:
    try:
        page.wait_for_function("""() => {
          const status = document.querySelector('#offload-status').textContent;
          const output = document.querySelector('#offload-result').textContent;
          return Boolean(output) || /failed|unavailable|exceeds|invalid|error|decoder/i.test(status);
        }""", timeout=10000)
    except PlaywrightTimeoutError as error:
        raise AssertionError(
            f"analysis did not settle; status={page.locator('#offload-status').inner_text()!r}; "
            f"target={page.locator('#offload-target').input_value()!r}; errors={errors!r}") from error
    output = page.locator("#offload-result").inner_text()
    match = re.fullmatch(r"Peak ([0-9.]+) · RMS ([0-9.]+) · ([0-9,]+) samples", output)
    assert match, f"result={output!r}; status={page.locator('#offload-status').inner_text()!r}"
    peak, rms, samples = float(match[1]), float(match[2]), int(match[3].replace(",", ""))
    assert peak == 1.0 and samples == sample_count and abs(rms - math.sqrt(0.375)) < 0.0001, (
        f"peak={peak}; rms={rms}; samples={samples}; status={page.locator('#offload-status').inner_text()!r}")
    return output


def run(diagnostics: Path) -> dict:
    errors: list[dict] = []
    requests: list[dict] = []
    report = {"browser": "firefox", "browser_errors": errors, "requests": requests,
              "clip_uploaded": False, "gpu_operation": "unavailable"}
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="voicechat-audio-offload-") as temporary:
        app, thread, url = start_app(Path(temporary))
        browser = None
        try:
            with sync_playwright() as playwright:
                print("phase=firefox-launch-default-sandbox", flush=True)
                browser = playwright.firefox.launch(headless=True, timeout=15000)
                report["browser_version"] = browser.version
                page = browser.new_page()
                page.set_default_timeout(15000)
                page.on("pageerror", lambda error: errors.append({"kind": "pageerror", "message": str(error)}))
                page.on("console", lambda message: errors.append({"kind": "console", "message": message.text})
                       if message.type == "error" else None)
                page.on("request", lambda request: requests.append({"method": request.method, "url": request.url}))
                open_library(page, url)
                target = page.locator("#offload-target")
                gpu_option = page.locator('#offload-target option[value="gpu"]')
                report["gpu_probe_available"] = not gpu_option.is_disabled()
                if gpu_option.is_disabled():
                    report["gpu_probe_reason"] = page.locator("#offload-status").inner_text()
                    report["gpu_operation"] = "not run: " + report["gpu_probe_reason"]
                    assert "WebGPU unavailable" in report["gpu_probe_reason"]
                else:
                    label = gpu_option.inner_text().lower()
                    assert "(browser-reported adapter; not independently verified)" in label, label
                    report["gpu_adapter_label"] = gpu_option.inner_text()

                target.select_option("cpu")
                fixture = wav(struct.pack("<hhhh", -32768, 16384, 16384, 0), 1200)
                page.locator("#offload-file").set_input_files({"name": "peak-rms.wav", "mimeType": "audio/wav", "buffer": fixture})
                page.get_by_role("button", name="Analyze clip").click()
                report["cpu_result"] = wait_result(page, 4800, errors)
                assert "selected CPU target" in page.locator("#offload-status").inner_text()
                print("phase=cpu-result-verified", flush=True)

                long_clip = wav(struct.pack("<h", 100), 1_440_000)
                page.locator("#offload-file").set_input_files({"name": "cancel.wav", "mimeType": "audio/wav", "buffer": long_clip})
                # Cancel on the first real worker progress update, before a fast CPU finishes.
                page.locator("#offload-status").evaluate("""status => {
                  const observer = new MutationObserver(() => {
                    if (!status.textContent.startsWith('Measuring ')) return;
                    observer.disconnect();
                    document.getElementById('offload-cancel').click();
                  });
                  observer.observe(status, {childList: true});
                }""")
                page.get_by_role("button", name="Analyze clip").click()
                page.locator("#offload-status").get_by_text("Analysis cancelled").wait_for()
                assert page.locator("#offload-result").inner_text() == ""
                report["cancelled_without_result"] = True
                print("phase=cancellation-verified", flush=True)

                oversized = b"x" * (16 * 1024 * 1024 + 1)
                page.locator("#offload-file").set_input_files({"name": "oversized.wav", "mimeType": "audio/wav", "buffer": oversized})
                page.get_by_role("button", name="Analyze clip").click()
                page.locator("#offload-status").get_by_text("16 MiB").wait_for()
                report["oversized_clip_rejected"] = True
                print("phase=input-bound-verified", flush=True)

                if not gpu_option.is_disabled():
                    target.select_option("gpu")
                    page.locator("#offload-file").set_input_files({"name": "gpu.wav", "mimeType": "audio/wav", "buffer": fixture})
                    page.get_by_role("button", name="Analyze clip").click()
                    report["gpu_operation"] = wait_result(page, 4800, errors)
                    assert "selected GPU target" in page.locator("#offload-status").inner_text()
                    print("phase=gpu-result-verified", flush=True)

                forced_page = browser.new_page()
                forced_page.set_default_timeout(15000)
                forced_page.on("pageerror", lambda error: errors.append({"kind": "forced-pageerror", "message": str(error)}))
                worker_source = (STATIC / "offload-worker.js").read_text(encoding="utf-8")
                assert worker_source.count("const gpu = self.navigator?.gpu;") == 2
                unavailable_worker = worker_source.replace("const gpu = self.navigator?.gpu;", "const gpu = undefined;")
                forced_page.route("**/static/offload-worker.js", lambda route: route.fulfill(
                    status=200, content_type="text/javascript", body=unavailable_worker))
                open_library(forced_page, url)
                forced_target = forced_page.locator("#offload-target")
                forced_gpu = forced_page.locator('#offload-target option[value="gpu"]')
                assert forced_gpu.is_disabled()
                assert "WebGPU unavailable" in forced_page.locator("#offload-status").inner_text()
                assert not forced_target.input_value()
                gpu_failure = forced_page.evaluate("""() => new Promise(resolve => {
                  const worker = new Worker('/static/offload-worker.js');
                  let timer;
                  const finish = result => { clearTimeout(timer); worker.terminate(); resolve(result); };
                  worker.onmessage = event => finish(event.data);
                  worker.onerror = event => finish({type: 'worker-error', message: event.message});
                  timer = setTimeout(() => finish({type: 'timeout'}), 5000);
                  const samples = new Float32Array([0.5]);
                  worker.postMessage({type: 'measure-gpu', samples}, [samples.buffer]);
                })""")
                assert gpu_failure["type"] == "error"
                assert "CPU fallback is disabled" in gpu_failure["message"]
                report["gpu_measurement_refused_no_fallback"] = True
                forced_target.select_option("cpu")
                forced_page.locator("#offload-file").set_input_files({"name": "explicit-cpu.wav", "mimeType": "audio/wav", "buffer": fixture})
                forced_page.get_by_role("button", name="Analyze clip").click()
                wait_result(forced_page, 4800, errors)
                assert "selected CPU target" in forced_page.locator("#offload-status").inner_text()
                report["unavailable_gpu_refused_without_fallback"] = True
                print("phase=unavailable-gpu-refusal-verified", flush=True)

                assert not any(request["method"] == "POST" and "/api/assets" in request["url"]
                               for request in requests), requests
                report["clip_uploaded"] = False
                assert not errors, errors
                report["assertions"] = ["worker CPU peak/RMS result", "explicit target selection",
                                        "worker cancellation suppresses result", "16 MiB input bound",
                                        "unavailable GPU stays disabled without CPU fallback",
                                        "adapter labels disclose identity limits", "GPU runtime refusal never falls back", "no clip POST"]
        finally:
            app.shutdown()
            app.server_close()
            thread.join(timeout=3)
    report["elapsed_seconds"] = round(time.monotonic() - started, 3)
    report["status"] = "passed"
    diagnostics.mkdir(parents=True, exist_ok=True)
    (diagnostics / "firefox-audio-offload.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--diagnostics-dir", type=Path, default=Path(".runtime/diagnostics/audio-offload"))
    args = parser.parse_args()
    print(json.dumps(run(args.diagnostics_dir), indent=2))


if __name__ == "__main__":
    main()
