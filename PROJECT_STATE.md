# Project state

Last consolidated: 2026-12-09. Package version: `0.1.0-bootstrap`.

## Current development policy and extension

CT 581 was removed after the preflight work. All builds/tests belong in an isolated
test VM; earlier instructions to adopt a running CT 581 are superseded. Nesting is
enabled, and GPU tests must be attempted using actual discovered access. See
`docs/DEVELOPMENT-ENVIRONMENT.md`.

The voice-tools and audio-scene extension adds machine-readable contracts, two
model-facing manuals, an offline discovery helper, schemas, a preset catalog and a
parallel VT/SA implementation plan. **It does not connect live tool calls or implement
cloning/refinement, scene rendering or effects.** See `docs/VOICE-TOOLS.md`,
`docs/SCENE-AUDIO.md` and `config/voice-tools-roadmap.json`.

The owner reported OMP commit `fe3af5dc81` and subsequent browser checkpoint commits
`90484be`, `7d84de9` and `aca8127` in a separate active checkout. At this handoff check,
GitHub did not resolve `aca8127` in Geeboh/VoiceChat. Reconcile that work with the
published feature branch rather than resetting it to this bootstrap. Keep existing
M IDs; VT/SA tracks do not rename M2 or erase its conversation requirements.

## Owner-reported browser checkpoint

The 2026-12-09 continuation report states that Chromium used trusted HTTPS, synthetic
microphone input, actual local Qwen3:4b chat and fixture STT/TTS; audio save/export,
Trash and restore were exercised. It reports 133 passing tests and a 92-file manifest
in the test VM. These results have not been independently reviewed in this published
source tree. The separate published feature revision `13ccba2` passed 144 tests with
no skips in CI and had 108 manifest entries; the counts describe different snapshots.

T6 is reported complete within that browser-test scope. **M1 remains open.** Real
CPU STT and actual installed application lifecycle checks can proceed in the VM;
physical GPU, Windows/Firefox LAN and listening gates retain their distinct evidence
requirements. Qwen3:4b protocol success does not establish C11 model qualification.

Use [the M1 VM continuation prompt](prompts/RECONCILE-M1-VM.md). Publication to
Geeboh/VoiceChat was already authorized. Preserve the running QEMU test VM if still
healthy, inspect its actual state, and publish reviewed integration work without
treating unavailable hardware as a global implementation blocker.

## Intent and priority

All runtime LLMs must meet the owner's [uncensored model policy](docs/UNCENSORED-MODELS.md),
including directors, personas, summarizers, browser/native workers and fallback models.
VoiceChat adds no content moderation or silent sanitization. Actual checkpoint/service
qualification is pending; a universal zero-refusal guarantee is not established.

The owner wants the most expressive and lifelike local conversation practical on the
existing hardware. Voice cloning and standalone generation are secondary. The browser
must work from Windows over the LAN. A pleasant, interruptible conversation matters
more than a small isolated kernel-speed gain.

## Established facts

- The former unprivileged CT581 ran Ubuntu 24.04 and could open the shared AMD render
  device as `voice`. RADV identifies an RX 5700 XT with roughly 8 GiB dedicated VRAM.
- GID1000 passthrough and `/opt/models` array access were verified with real write tests.
- The pinned qwentts.cpp/CustomVoice Q8 combination generated real audio on Vulkan.
  Warm short first-PCM results are roughly 54–57 ms; long-response RTF is roughly 0.21.
- The earlier service is historical evidence; no running endpoint in removed CT581 is
  available. A future worker still needs exclusive ownership of its configured port.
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
browser microphone behavior or perceived voice quality. Run the applicable gates in
the isolated VM and the remaining physical/LAN gates on their actual target profiles.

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
8. Prefer a modular native installation in the Ubuntu guest. Development uses the VM;
   optional production LXC provisioning is a separate path and acceptance profile.

## Unresolved inputs

- The separate VM report identifies a working local Qwen3:4b endpoint. Recover its
  actual configuration and evidence from that checkout before asking for deployment
  inputs again. The published source has no live endpoint, credentials or qualified
  production model configuration embedded in it.
- The guest LAN address/DNS name and Windows trust policy need site-specific setup.
- Human voice/style ratings and preferred assistant/reference voice are not recorded.
- Cloning quality, CPU STT quality/latency, sustained browser playback, long idle tests,
  double-talk behavior and complete cancellation remain to be measured.

## Next implementation step

Reconcile the reported OMP browser work with the published feature branch, publish
the integrated source and run actual lifecycle and CPU STT checks in the test VM.
Inspect physical GPU exposure before attempting the pinned native TTS preparation.
Continue independent implementation while target-only gates remain pending. The first
voice-tool slice is discovery, supported session voice selection, audition and undo;
then persistent personas/clones and the bounded scene layer. Complete M1/M2 conversation
evidence without treating missing external LXC access as a global development blocker.
Do not claim live tools or a completed product merely from schemas or documentation.
