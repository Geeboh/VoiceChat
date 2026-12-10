"""Firefox acceptance for blind playback, human ratings, private export, and cancellation."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import tempfile
import threading
import time
import wave
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

STATIC = Path(__file__).resolve().parents[1] / "src" / "voicechat" / "static"
SCRIPT = STATIC / "blind-auditions.js"


def fixture_wav(frequency: int) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(24000)
        frames = [int(math.sin(index * 2 * math.pi * frequency / 24000) * 5000)
                  for index in range(7200)]
        stream.writeframes(b"".join(sample.to_bytes(2, "little", signed=True) for sample in frames))
    return output.getvalue()


def entry(item_id: str, name: str, audio: bytes) -> dict:
    return {
        "item_id": item_id,
        "name": name,
        "kind": "audio",
        "origin": "generated_audio",
        "authorized": True,
        "revision": hashlib.sha256(audio).hexdigest(),
        "checksum": hashlib.sha256(audio).hexdigest(),
        "dry": True,
        "duration_seconds": 0.3,
    }


def run(diagnostics_dir: Path) -> dict:
    diagnostics_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    diagnostics_dir.chmod(0o700)
    started = time.monotonic()
    report = {
        "browser": "firefox",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "command": "python3 tests/blind_auditions_browser.py --diagnostics-dir <private-dir>",
        "cwd": str(Path.cwd()),
        "checks": {},
        "page_errors": [],
        "network_writes": [],
        "requests": [],
    }
    audio = {
        "voice-a": fixture_wav(440),
        "voice-b": fixture_wav(660),
        "voice-c": fixture_wav(880),
        "voice-d": fixture_wav(330),
    }
    unverified = entry("voice-c", "Unverified dry clip", audio["voice-c"])
    unverified.pop("dry")
    catalog = [
        entry("voice-a", "Private name A", audio["voice-a"]),
        entry("voice-b", "Private name B", audio["voice-b"]),
        unverified,
    ]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = urlparse(self.path).path
            report["requests"].append(path)
            if path == "/":
                body = b'<!doctype html><html><body><main id="auditions"></main><script src="/blind-auditions.js"></script><script src="/fixture.js"></script></body></html>'
                content_type = "text/html; charset=utf-8"
            elif path == "/blind-auditions.js":
                body = SCRIPT.read_bytes()
                content_type = "text/javascript; charset=utf-8"
            elif path == "/fixture.js":
                entries_json = json.dumps(catalog)
                body = f"""\
window.holdFetch = false;
window.abortObserved = false;
window.blindFixtureCatalog = {entries_json};
window.blindAuditions = window.BlindAuditions.mount({{
  root: document.querySelector('#auditions'),
  catalog: window.blindFixtureCatalog,
  fetchAudio: async (id, {{signal}}) => {{
    if (window.holdFetch) return new Promise((resolve, reject) => {{
      signal.addEventListener('abort', () => {{
        window.abortObserved = signal.aborted;
        reject(new DOMException('aborted', 'AbortError'));
      }}, {{once: true}});
    }});
    const response = await fetch('/audio/' + encodeURIComponent(id), {{signal}});
    if (!response.ok) throw new Error('fixture audio unavailable');
    return response.blob();
  }},
}});
""".encode()
                content_type = "text/javascript; charset=utf-8"
            elif path.startswith("/audio/"):
                item_id = path.rsplit("/", 1)[-1]
                body = audio.get(item_id, b"")
                if not body:
                    self.send_error(404)
                    return
                content_type = "audio/wav"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_POST(self) -> None:
            report["network_writes"].append(urlparse(self.path).path)
            self.send_error(405)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    browser = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.firefox.launch(headless=True)
            page = browser.new_page(accept_downloads=True)
            page.on("pageerror", lambda error: report["page_errors"].append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded", timeout=8000)
            page.get_by_role("heading", name="Blind auditions").wait_for()
            page.get_by_role("button", name="Start new blind comparison").click()
            page.get_by_role("heading", name="Clip A").wait_for()
            visible = page.locator("body").inner_text()
            assert "Private name A" not in visible and "Private name B" not in visible
            assert "voice-a" not in visible and "voice-b" not in visible and "voice-c" not in visible
            report["checks"]["mapping_masked_before_submit"] = True

            mismatched_catalog = [dict(item) for item in catalog if item["item_id"] != "voice-c"]
            mismatched_catalog[0]["checksum"] = "0" * 64
            page.evaluate("catalog => blindAuditions.updateCatalog(catalog)", mismatched_catalog)
            page.get_by_role("button", name="Start new blind comparison").click()
            page.get_by_role("button", name="Prepare blind clips").click()
            page.wait_for_function(
                "() => document.querySelector('[role=status]').textContent.includes('could not be verified')",
                timeout=8000,
            )
            assert page.locator("audio[hidden]").count() == 2
            report["checks"]["checksum_mismatch_rejected"] = True
            page.evaluate("catalog => blindAuditions.updateCatalog(catalog)", catalog)
            page.get_by_role("button", name="Start new blind comparison").click()
            page.get_by_role("button", name="Prepare blind clips").click()
            try:
                page.wait_for_function(
                    """() => [...document.querySelectorAll('audio')].every(audio => !audio.hidden) ||
                      document.querySelector('[role="status"]').textContent.includes('could not be loaded')""",
                    timeout=8000,
                )
            except Exception as error:
                raise AssertionError(
                    f"clip preparation stalled; status={page.get_by_role('status').inner_text()}; "
                    f"page_errors={report['page_errors']}"
                ) from error
            assert page.locator("audio").nth(1).is_visible(), page.get_by_role("status").inner_text()
            for index in (0, 1):
                player = page.locator("audio").nth(index)
                player.evaluate("audio => audio.play()")
                page.wait_for_function(f"() => document.querySelectorAll('audio')[{index}].ended",
                                       timeout=5000)
            page.get_by_text("Both clips played.", exact=False).wait_for()
            report["checks"]["both_clips_played"] = True

            page.get_by_label("Human-supplied provenance").fill("Fixture listener, pinned local generation run")
            page.get_by_label("I listened to both clips and entered any ratings myself.").check()
            page.get_by_role("button", name="Submit reviewed comparison").click()
            assert page.locator("select[required]:invalid").count() == 10
            assert page.locator("[aria-label='Revealed clip identities']").is_hidden()
            report["checks"]["missing_ratings_rejected"] = True

            invalid_score = page.get_by_label("Clip A: Naturalness")
            invalid_score.evaluate("select => { select.value = '9'; }")
            assert invalid_score.evaluate("select => !select.validity.valid")
            assert page.locator("[aria-label='Revealed clip identities']").is_hidden()
            report["checks"]["invalid_rating_rejected"] = True

            scores = {
                "Naturalness": "4",
                "Instruction adherence": "5",
                "Speaker consistency": "4",
                "Pronunciation / text accuracy": "5",
                "Suitability for ongoing conversation": "3",
            }
            for label in ("A", "B"):
                for criterion, value in scores.items():
                    page.get_by_label(f"Clip {label}: {criterion}").select_option(value)
            page.get_by_role("button", name="Submit reviewed comparison").click()
            reveal = page.locator("[aria-label='Revealed clip identities']")
            reveal.wait_for(state="visible")
            mapping_text = reveal.inner_text()
            assert "voice-a" in mapping_text and "voice-b" in mapping_text
            assert "Private name A" in mapping_text and "Private name B" in mapping_text
            report["checks"]["mapping_revealed_after_submit"] = True

            with page.expect_download() as pending_download:
                page.get_by_role("button", name="Export reviewed comparisons").click()
            download = pending_download.value
            exported = json.loads(Path(download.path()).read_text(encoding="utf-8"))
            assert exported["format"] == "voicechat.blind-auditions"
            assert exported["version"] == 1
            assert len(exported["comparisons"]) == 1
            comparison = exported["comparisons"][0]
            assert comparison["provenance"] == "Fixture listener, pinned local generation run"
            assert comparison["ratings"]["A"]["naturalness"] == 4
            assert comparison["ratings"]["B"]["conversation_suitability"] == 3
            for asset in comparison["assignment"].values():
                assert asset["item_id"] in {"voice-a", "voice-b"}
                assert asset["checksum"] == hashlib.sha256(audio[asset["item_id"]]).hexdigest()
            assert {asset["name"] for asset in comparison["assignment"].values()} == {
                "Private name A", "Private name B"
            }
            report["checks"]["private_export_shape_and_checksums"] = True
            page.get_by_role("button", name="Start new blind comparison").click()
            page.get_by_role("button", name="Prepare blind clips").click()
            page.wait_for_function(
                "() => [...document.querySelectorAll('audio')].every(audio => !audio.hidden)",
                timeout=8000,
            )
            for index in (0, 1):
                page.locator("audio").nth(index).evaluate("audio => audio.play()")
                page.wait_for_function(f"() => document.querySelectorAll('audio')[{index}].ended",
                                       timeout=5000)
            page.get_by_text("Both clips played.", exact=False).wait_for()
            page.get_by_label("Human-supplied provenance").fill("Fixture listener; ratings intentionally omitted")
            page.get_by_label("I listened to both clips and entered any ratings myself.").check()
            page.get_by_label("Include participant ratings").uncheck()
            page.get_by_label("Optional notes").fill("No participant scores recorded.")
            page.get_by_role("button", name="Submit reviewed comparison").click()
            with page.expect_download() as pending_download:
                page.get_by_role("button", name="Export reviewed comparisons").click()
            exported = json.loads(Path(pending_download.value.path()).read_text(encoding="utf-8"))
            assert len(exported["comparisons"]) == 2
            assert exported["comparisons"][1]["ratings"] is None
            report["checks"]["optional_ratings_exported_as_null"] = True

            slow_catalog = [entry("voice-c", "Private name C", audio["voice-c"]),
                            entry("voice-d", "Private name D", audio["voice-d"])]
            page.evaluate("catalog => blindAuditions.updateCatalog(catalog)", slow_catalog)
            page.evaluate("() => { window.holdFetch = true; window.abortObserved = false; }")
            page.get_by_role("button", name="Start new blind comparison").click()
            page.get_by_role("button", name="Prepare blind clips").click()
            page.wait_for_function("() => window.holdFetch", timeout=1000)
            page.get_by_role("button", name="Stop auditions").click()
            page.wait_for_function("() => window.abortObserved", timeout=3000)
            assert page.locator("audio").count() == 0
            assert page.get_by_text("Auditions stopped.", exact=False).is_visible()
            report["checks"]["stop_aborts_fetch_and_releases_audio"] = True
            assert page.evaluate("Object.keys(localStorage).length === 0 && Object.keys(sessionStorage).length === 0")
            assert not report["network_writes"]
            report["checks"]["no_browser_storage"] = True
            browser.close()
            browser = None
    except Exception as error:
        report["status"] = "failed"
        report["error"] = repr(error)
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
        (diagnostics_dir / "blind-auditions-browser.json").write_text(
            json.dumps(report, indent=2), encoding="utf-8"
        )
        raise
    finally:
        server.shutdown()
        server.server_close()

    report["elapsed_seconds"] = round(time.monotonic() - started, 3)
    report["status"] = "passed"
    (diagnostics_dir / "blind-auditions-browser.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--diagnostics-dir", type=Path,
                        default=Path(tempfile.mkdtemp(prefix="blind-auditions-", dir="/dev/shm")))
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.diagnostics_dir), indent=2))
    except Exception as error:
        report_path = args.diagnostics_dir / "blind-auditions-browser.json"
        report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
        report.update({"status": "failed", "error": repr(error)})
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise


if __name__ == "__main__":
    main()
