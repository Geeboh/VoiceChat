# Project state

Last consolidated: 2026-12-09. Package version: `0.1.0-bootstrap`.

## Intent and priority

The owner wants the most expressive and lifelike local conversation practical on the
existing hardware. Voice cloning and standalone generation are secondary. The browser
must work from Windows over the LAN. A pleasant, interruptible conversation matters
more than a small isolated kernel-speed gain.

## Established facts

- The existing unprivileged CT581 runs Ubuntu 24.04 and can open the shared AMD render
  device as `voice`. RADV identifies an RX 5700 XT with roughly 8 GiB dedicated VRAM.
- GID1000 passthrough and `/opt/models` array access were verified with real write tests.
- The pinned qwentts.cpp/CustomVoice Q8 combination generated real audio on Vulkan.
  Warm short first-PCM results are roughly 54–57 ms; long-response RTF is roughly 0.21.
- The same service can be used initially by this app. Its old foreground launcher and
  new owned systemd unit must never compete for port8080.
- Measured source/model hashes are in `config/verified-baseline.json`; raw recordings,
  host logs and private identifiers are not committed.

## Delivered in this bootstrap

An executable application foundation, lifecycle tools, optional host and native runtime
provisioning, local HTTPS setup, selected legacy diagnostic helpers, and the complete
design/build handoff. The foundation provides explicit turn submission and browser
TTS streaming. It is not the continuous conversational state machine specified for
the next milestone. See `docs/APP-FOUNDATION.md` for endpoint-level scope.

`docs/VALIDATION.md` records the checks actually performed. Source/unit checks and
fixture tests do not certify a fresh Proxmox installation, the latest native builds,
browser microphone behavior or perceived voice quality. Those gates stay open until
run on the owner's infrastructure.

## Decisions to preserve

1. Keep qwentts.cpp/Vulkan as the first expressive TTS adapter; do not replace it based
   on generic llama.cpp speed claims. Explore alternative engines only behind contracts.
2. Keep the response LLM and voice director in one generation initially. Delivery is
   free text. The foundation uses a fixed prompt and strict validation with visible
   errors. Capability-conditioned prompting and neutral fallbacks are M3 work.
3. Use one resident TTS worker, silent warm-up and explicit readiness. Memory priority
   is an optional eviction hint to benchmark, not a VRAM lock.
4. Start STT on the CPU so the TTS GPU path remains predictable. Compare recognition
   quality and total latency before moving STT onto the shared GPU.
5. Preserve immutable model caches, existing accounts/GIDs, and shared array ownership.
6. Retain separate CustomVoice and cloning capability paths. Do not promise expressive
   cloning from a checkpoint whose runtime rejects instructions.
7. Use FLAC/native originals for references and masters, Opus for listening archives,
   explicit WAV export, and reversible Trash before permanent deletion.
8. Prefer a modular native installation over adding a container engine inside the LXC.

## Active milestone: M1 acceptance

M1 covers C01-C04, V01, V03, A01, A03, B01, D07, P01-P03, and Q01. It depends on
the installed M0 foundation and the configured local inference services.

| Workstream | Owned files | Dependency | Acceptance evidence |
| --- | --- | --- | --- |
| Local adapter and API contracts | `src/voicechat/backends.py`, `src/voicechat/config.py`, `src/voicechat/server.py`; `tests/test_app.py`, `tests/test_app_safety.py`, `tests/test_stt.py` | Foundation and local LLM, STT, and TTS services | Current source and fixture validation; real backend requests and recovery |
| Browser conversation and audio library | `src/voicechat/static/`, `src/voicechat/assets.py`; `tests/capture-regression.cjs` | Deployed app, trusted LAN HTTPS, Windows Firefox, microphone and output devices | Ten ordinary turns, technical and long turns, Stop, save/export, Trash and restore |
| Deployment acceptance record | `PROJECT_STATE.md`, `docs/VALIDATION.md` | Existing guest, exact LLM endpoint/model and target browser access | Direct guest and browser evidence; pending gates remain explicit |

This workspace has no deployed `/etc/voicechat/config.json`, installed Firefox or
Chromium executable, or browser relay. Real service and browser acceptance cannot run
here. Keep M1 open until the actual guest and Windows/Firefox gates pass.


## Unresolved inputs

- The real local LLM base URL, exact model ID, authentication method, structured-output
  ability and response speed have not been supplied. Configure these locally; no
  invented endpoint is embedded in the package.
- The guest LAN address/DNS name and Windows trust policy need site-specific setup.
- Human voice/style ratings and preferred assistant/reference voice are not recorded.
- Cloning quality, CPU STT quality/latency, sustained browser playback, long idle tests,
  double-talk behavior and complete cancellation remain to be measured.

## Next implementation step

Run the foundation acceptance pass on the existing guest, connect the actual LLM,
and complete milestone M1: a real microphone-to-local-LLM-to-local-voice loop with
visible timings and explicit Stop. Then implement M2 streaming segmentation and
generation-wide interruption. Do not claim the product complete by only expanding
documentation or adding more model download buttons.
