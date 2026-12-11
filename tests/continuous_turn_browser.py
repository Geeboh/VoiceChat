"""Firefox integration coverage for sustained hands-free turns and cleanup."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import unittest

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "src/voicechat/static/continuous-turn.js"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == "/continuous-turn.js":
            body = SCRIPT.read_bytes()
            content_type = "text/javascript; charset=utf-8"
        else:
            body = b"""<!doctype html><meta charset=utf-8><div id=root></div>
<script>
const sourceContext = new AudioContext();
window.mediaRequests = 0;
window.mockDestination = null;
window.mockStream = null;
navigator.mediaDevices.getUserMedia = async () => {
  window.mediaRequests++;
  window.mockDestination = sourceContext.createMediaStreamDestination();
  window.mockStream = window.mockDestination.stream;
  return window.mockStream;
};
window.emitTone = milliseconds => {
  const oscillator = sourceContext.createOscillator();
  const gain = sourceContext.createGain();
  gain.gain.value = 0.18;
  oscillator.connect(gain); gain.connect(window.mockDestination);
  oscillator.start(); setTimeout(() => oscillator.stop(), milliseconds);
};
window.turns = []; window.interrupts = 0; window.stops = [];
</script><script src=/continuous-turn.js></script><script>
window.capture = mountContinuousTurn({
  root: document.querySelector('#root'),
  getConstraints: () => ({audio: true}),
  onState: state => {
    window.lastState = state;
    if (state === 'processing' && window.handoffAbort) window.capture.stop('handoff-boundary');
  },
  onInterrupt: () => { window.interrupts++; },
  onStop: reason => { window.stops.push(reason); },
  onTurn: (blob, signal) => {
    window.turns.push({blob, signal});
    return new Promise(resolve => signal.addEventListener('abort', resolve, {once: true}));
  }
});
</script>"""
            content_type = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@unittest.skipUnless(sync_playwright, "Playwright is required for Firefox browser coverage")
class ContinuousTurnBrowserTests(unittest.TestCase):
    def test_two_turns_interruption_and_stop_release_capture(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.firefox.launch(headless=True)
                context = browser.new_context()
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                self.assertIn("headphones", page.locator("#root").inner_text())
                start = page.locator("#root button").nth(0)
                self.assertTrue(start.is_disabled())
                self.assertEqual(page.evaluate("window.mediaRequests"), 0)
                page.locator("input[type=checkbox]").check()
                page.locator("button", has_text="Start hands-free").click()
                page.wait_for_function("window.lastState === 'listening'", timeout=5000)
                page.evaluate("sourceContext.resume()")
                page.evaluate("window.silenceStarted = performance.now()")
                page.wait_for_function("performance.now() - window.silenceStarted > 900 && window.turns.length === 0", timeout=3000)

                page.evaluate("window.emitTone(550)")
                page.wait_for_function("window.turns.length === 1", timeout=5000)
                page.evaluate("window.emitTone(550)")
                page.wait_for_function("window.turns.length === 2 && window.interrupts === 1", timeout=5000)
                self.assertTrue(page.evaluate("window.turns[0].signal.aborted"))
                self.assertTrue(page.evaluate("window.turns[1].blob.size > 44"))
                self.assertEqual(page.evaluate("window.turns[1].blob.type"), "audio/wav")
                self.assertEqual(page.evaluate("window.turns[1].blob.slice(0, 4).text()"), "RIFF")

                page.locator("button", has_text="Stop listening").click()
                page.wait_for_function("window.lastState === 'stopped'")
                self.assertEqual(page.evaluate("window.mockStream.getAudioTracks()[0].readyState"), "ended")
                page.evaluate("window.afterStop = performance.now(); window.emitTone(550)")
                page.wait_for_function("performance.now() - window.afterStop > 900 && window.turns.length === 2", timeout=3000)
                self.assertEqual(page.evaluate("window.lastState"), "stopped")
                self.assertEqual(page.evaluate("window.stops"), ["user-stop"])
                consent = page.locator("input[type=checkbox]")
                self.assertFalse(consent.is_disabled())
                consent.check()
                self.assertFalse(page.locator("button", has_text="Start hands-free").is_disabled())
                page.locator("button", has_text="Start hands-free").click()
                page.wait_for_function("window.lastState === 'listening'", timeout=5000)
                self.assertEqual(page.evaluate("window.mediaRequests"), 2)
                page.locator("button", has_text="Stop listening").click()
                page.wait_for_function("window.lastState === 'stopped'")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
    def test_abort_at_callback_handoff_does_not_dispatch_old_turn(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.firefox.launch(headless=True)
                context = browser.new_context()
                page = context.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                page.locator("input[type=checkbox]").check()
                page.locator("button", has_text="Start hands-free").click()
                page.wait_for_function("window.lastState === 'listening'", timeout=5000)
                page.evaluate("sourceContext.resume()")
                page.evaluate("window.handoffAbort = true; window.emitTone(550)")
                page.wait_for_function("window.lastState === 'stopped'", timeout=5000)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
