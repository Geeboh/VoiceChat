# Project state

Last consolidated: 2026-12-11. Package version: `0.1.0-bootstrap`.

## Intent and priority

The owner wants the most expressive and lifelike local conversation practical on the
existing hardware. Voice cloning and standalone generation are secondary. The browser
must work from Windows over the LAN. A pleasant, interruptible conversation matters
more than a small isolated kernel-speed gain.

## Established facts

- CT 581 is removed from active deployment and must not be recreated or treated as a
  development prerequisite. Production Proxmox LXC provisioning remains supported
  without a fixed container ID.
- The production LXC path retains managed render-device attachment, the verified
  GID1000 mapping, the models-array bind mount, and reuse of the existing service
  account. Actual Proxmox acceptance remains a separate target gate.
- Historical owner-supplied RX 5700 XT measurements remain in
  `docs/VERIFIED-BASELINE.md` and `config/verified-baseline.json`. They include
  successful Vulkan synthesis, warm short first-PCM around 54–57 ms, and long-response
  RTF around 0.21. They are historical hardware evidence, not measurements from this
  workspace or a test VM.
- The test host is an LXC with QEMU 8.2.2, `qemu-img`, `cloud-localds`, and `/dev/kvm`.
  It has 16 effective CPUs and no observed cgroup memory or PID cap.
- The Navi 10 GPU remains bound to host `amdgpu`; QEMU has no `/dev/dri` device. No
  bare-metal VFIO passthrough was established. Do not rebind it or change LXC access.
- An isolated Ubuntu 24.04 VM booted with 8 vCPUs and 16 GiB RAM. Its cloud image
  matched Ubuntu's published SHA-256 `04e8f2461a16a44e78a370284471f29616cdd9baf1893df25807b71f985b6c94`.
  The `pristine-cloudinit` qcow2 snapshot exists.
The isolated VM has Ollama 0.40.21 and Qwen3:4b on CPU. Playwright Chromium sent a
browser turn over trusted test HTTPS to the current source checkout. `/api/chat` returned
HTTP 200 with separate `spoken_text` and `delivery`. The test config used Ollama's
`/v1` endpoint, JSON response format, `reasoning_effort=none`, and a 256-token limit.
The browser displayed the spoken text and separate delivery note.

Browser MediaRecorder capture also reached `/api/transcribe`, but a loopback fixture
returned the fixed transcript for a synthetic tone. Fixture TTS returned 24 kHz s16le
PCM, and Chromium reached `Ready to listen`. The browser saved generated audio, exported
a mono 24 kHz 24-bit PCM WAV, moved the asset to Trash, and restored it. These results
do not establish real STT/TTS, physical microphone use, or audio quality.

The installed immutable release was not updated. Its config has no STT endpoint. Its
TTS endpoint at `127.0.0.1:8080` has no service or listener. Real STT/TTS inference,
GPU inference, and complete M1 acceptance remain open.

## Delivered in this bootstrap

An executable application foundation, lifecycle tools, optional host and native runtime
provisioning, local HTTPS setup, selected legacy diagnostic helpers, and the complete
design/build handoff. The foundation supports explicit complete turns and bounded
incremental LLM segments with serial browser TTS. See `docs/APP-FOUNDATION.md` for
endpoint-level scope and remaining continuous-conversation work.

`docs/VALIDATION.md` records checks actually performed and separates them from VM
acceptance and production target gates. Unit/fixture checks do not certify a fresh VM,
real local inference, physical Radeon performance, Windows/Firefox audio, or actual
Proxmox provisioning.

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

## Active milestones

M0 implementation exists. A single install from this local source archive succeeded in
the isolated Ubuntu 24.04 VM. Fresh GitHub install, update/rollback, restore, uninstall,
and repeatable lifecycle acceptance remain pending. Production Proxmox acceptance is
separate.

M1 remains open. Playwright Chromium exercised the current source checkout over
trusted test HTTPS with local Qwen3:4b CPU inference and loopback STT/TTS fixtures.
CT582 completed real RX 5700 XT synthesis and CPU whisper.cpp transcription of
generated speech. The transcript differed in several words. A native GPU matrix
covered repeated warm requests, three delivery instructions, a long utterance,
client disconnect, and worker restart. CPU STT and GPU TTS also overlapped in one
measured probe. This did not verify server-side cancellation, cold start, or the full
pipeline. CT582 has no configured local LLM endpoint or model, so the uncensored
local-LLM gate remains blocked. Physical audio, installed-release integration,
diagnostic self-analysis, and other M1 gates remain pending.

M2 is in progress. The source parses complete JSONL performance records from local
LLM SSE and sends bounded NDJSON segments to the browser. The browser speaks segments
in order, and one generation ID owns all active LLM and TTS request tokens. VM fixture
coverage includes 43 focused app tests, all 9 Firefox browser tests (291.507 seconds),
and 2 separate continuous-turn tests. Firefox verifies ordered segment playback,
aggregate audio, Clone Studio status, Stop/cancellation, and astral Unicode limits.
The full VAD state machine, echo handling, reconnect behavior, and long-session
acceptance remain open. Native GPU evidence is recorded separately from fixtures.

## Unresolved inputs

- The production local LLM base URL, exact uncensored model ID, authentication method,
  structured-output ability, and response speed have not been supplied. CT582 has no
  configured local LLM endpoint or model. Do not embed an invented endpoint in the
  package.
- Physical Windows/Firefox trust, microphone and playback, audio quality, and complete
  Proxmox acceptance remain unverified target gates.
- The native GPU sample proves one inference on the RX 5700 XT, not the full GPU
  lifecycle, cancellation, memory cleanup, contention, or benchmark matrix.
- Human voice/style ratings and preferred assistant/reference voice are not recorded.
- Cloning quality, CPU STT quality/latency, sustained browser playback, long idle tests,
  double-talk behavior, and complete cancellation remain to be measured.

Continue M2 with the continuous VAD and turn-completion state machine. Preserve
push-to-talk as the explicit fallback. Then test pauses, interruptions, echo,
reconnection and long-session behavior. Keep real model, hardware and listening gates
separate from fixture evidence.
