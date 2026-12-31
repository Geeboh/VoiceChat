# Implementation roadmap

The bootstrap implements a useful foundation and records the full target. Work proceeds
through observable end-to-end milestones. Infrastructure tuning must not indefinitely
delay a conversation the owner can actually use.

## Parallel voice-tools and audio-scene track

`config/voice-tools-roadmap.json` adds VT1–VT5 and SA1–SA5 without renaming existing
M milestones. It covers LLM-operated voice/profile/persona tools, reusable user clones,
reference-bank refinement, spatial audio, environments, actors/scenarios, effects,
patterns and journeys. It also tracks capability-based browser CPU/GPU and optional
native-worker targets, plus typed voice-specific nonverbal events. See [the voice design](VOICE-TOOLS.md) and
[scene design](SCENE-AUDIO.md).

The first browser offload operation measures a clip's peak and RMS. CPU worker
execution has Firefox VM coverage; physical WebGPU and desktop-worker
acceptance remain separate.

Implementation dependencies and acceptance evidence are separate. All builds/tests
run in the isolated VM; CT 581 is removed. A missing physical/listening gate blocks
the corresponding claim or release, not independent registry/protocol/UI work.
Earlier CT adoption examples are historical. Reconcile the active OMP checkout before
merging this track; do not replace its task history with an older published snapshot.

## M0 — Reproducible foundation and lifecycle

**Current state:** the pristine Ubuntu VM installed `85a2377` directly from GitHub
and updated to `cb077a4`. A candidate-only service failure restored the previous
healthy release. Explicit rollback, uninstall and reinstall preserved config,
state and model sentinels. This did not exercise GPU teardown or a production
array. See the [exact revisions and failure boundary](VALIDATION.md).

Deliverables: GitHub bootstrap, immutable source/manifest, application/systemd install,
production Proxmox LXC provisioning without a fixed ID, account/GID/mount guards,
pinned runtime installers, local HTTPS, code rollback and data-preserving uninstall.
CT581 is historical and not an active or required deployment.

VM gate: keep source checkout separate from installed application; install, repeat,
exercise safe interrupted-stage recovery and reject unrelated listeners/units; update,
rollback and uninstall with preservation hashes; take and restore clean snapshots. Test
HTTPS and independent application paths in the VM. Fixture or simulated nested-Proxmox
evidence must be labeled as such. Actual Proxmox device, mount, GID and guest acceptance
remains a separate target gate.

## M1 — Real microphone-to-answer vertical slice

**Current state:** the current source checkout passed a one-turn Qwen3:4b CPU
integration and a Playwright Chromium browser smoke test over trusted test HTTPS.
The browser showed the model's spoken text and separate delivery note. Synthetic
MediaRecorder WebM reached a fixture STT endpoint. Fixture TTS PCM played in the
browser. The browser also saved generated audio, exported WAV, moved it to Trash,
and restored it. These checks do not verify real STT/TTS inference, physical
microphone use, audio quality, or the installed release. Qwen3:4b does not by itself
qualify the production model and serving configuration under C11. M1 remains incomplete.

On 2026-12-10, authenticated CT582 testing verified native RADV TTS on the RX 5700 XT
and known-speech CPU whisper.cpp, including concurrent STT/TTS. LAN HTTPS subsequently
passed CA-verified health, authentication and origin checks. These runtime tests did
not use a qualified production LLM. The cold and warm timings are single
runs and are not a controlled comparison with the historical baseline. M1 remains
incomplete.

A temporary VM application has also completed the combined API path with real CT582
STT/TTS and the VM's Qwen3:4b. The model returned a valid reply with JSON-object
output and `reasoning_effort: "none"`. This does not establish physical playback or
qualify that model for production. See [the stage measurements](VALIDATION.md).


The installed Ubuntu VM service selects local Ollama `qwen3:4b`, but its serving
identity and qualification evidence are missing. Do not count it toward C11.
Configure a real local LLM where available and exercise its structured answer protocol.
Test TTS/STT inference on CPU when VM GPU passthrough is unavailable. Requested GPU
tests must fail explicitly if the VM has no usable physical GPU; never count software
Vulkan or CPU fallback as GPU success. Use an automated browser with simulated
microphone input for repeatable VM coverage. Cover HTTPS, audio-library save/export/
Trash/restore, and diagnostic self-analysis, including incomplete-evidence reporting.

VM gate: add ten ordinary turns, a technical/numerical turn, a long answer, Stop,
backend failure and recovery, diagnostic self-analysis, and explicit missing-evidence
reporting. Firefox completed one known-speech turn on `2440b76` using real CPU STT,
local Qwen3:4b, native Radeon TTS and virtual audio input/output. Keep Windows/Firefox
trust, physical microphone, output devices, and listening acceptance as separate
target gates. No raw directions spoken, no cloud calls, no stale playback. Keep M1
open while continuing M2 work that does not depend on missing deployment configuration.

## M2 — Continuous conversation and complete cancellation

**Current state:** hands-free capture, bounded pending segments and generation
cancellation exist. Strict framed output can release a validated segment before
the full answer arrives. Strict single-answer mode waits for full validation.
Physical double-talk and upstream compute-stop latency remain open.
Ubuntu VM Firefox passed 9 continuous-app tests against fixture backends on
2026-12-12. They cover segmented playback, Stop, immediate reuse, hands-free
rearming and synthetic input. A simulated sink verified scheduling, not audible
output. The tests do not establish physical speaker or microphone behavior.

Implement VAD/turn completion, push-to-talk fallback, incremental answer parsing,
coherent segment planning, bounded LLM/TTS/audio queues, generation-wide cancellation
and browser playback acknowledgements. Select ASGI/WebSocket/local WebRTC/AudioWorklet
based on actual transport tests. Add speaker echo/double-talk and reconnect behavior.

Gate: pauses do not prematurely steal the turn; speaking or Stop cancels old audio and
upstream work; no stale events after reconnect; no accumulating latency during longer
sessions. Reject EOF without `[DONE]` as failure, even after a segment. Measure audible
onset and compute cancellation separately.


## M3 — Expressive coherence, profiles and persistent conversations

Saved personas bind to a specific preset profile revision. Activation applies
character preferences to subsequent replies in that session; it does not grant
model tools. A private pronunciation dictionary changes speech input without
changing the visible transcript. Neither feature establishes voice identity or
intelligibility without listening evidence.
Users can save, name, search, export and delete local text snapshots. Search
returns metadata, not transcript snippets. System status lists the models
reported by the configured endpoint without changing the selected model.

Implement capability-conditioned performance direction, continuous style/identity,
pronunciation normalization, bounded pause/volume behavior, user overrides and
conversation/profile settings inheritance. Add persistent history with delivered versus
interrupted content semantics. Validate keyboard/accessibility and device controls.

Gate: blind listening matrix for the requested styles, mixed transitions and unseen
directions. Accuracy and identity must remain acceptable. “Direction produced” is not
the same as “direction audibly followed”.

## M4 — Voice Studio and honest cloning

The Library can measure one selected reference locally. Letting a model inspect it
requires a session grant for that specific reference. The measurements do not
evaluate speaker identity, align transcripts, or qualify a cloning checkpoint.
The separate Base studio accepts a consented reference and its transcript.
It registers a voice, auditions new text without delivery instructions and
removes the registration. Firefox exercised this workflow with a Base protocol
fixture. CT582 also registered synthetic speech and generated a new utterance
on the real Base worker. Speaker identity and restart acceptance remain open.

Implement reference recording/upload/trim/transcript alignment, provenance, voice
registry persistence and restart reconstruction. Add a separately capability-tested
cloning backend/model. Show the actual limitation when an engine cannot combine clone
identity and freeform instruction control. Do not silently downgrade the main voice.

Gate: held-out clone audition, repeatable identity, protected references, deletion
dependency handling and complete export/import metadata. Evaluate alternative cloning
engines only against this concrete need and hardware budget.

## M5 — Generation, durable assets and operations

Generation Studio can now save a bounded job, stop, resume and assemble a
library asset. An Ubuntu VM browser test exported its result as FLAC. A preset
can be restored as a new revision and used in the current session. Job and
profile portability and native long-form listening remain open. Retention previews
old, verified Studio outputs and rechecks their contents and holds before moving
them to Trash. It does not schedule expiry or purge files.

Implement long-form segmented jobs, partial/resumable generation, metadata migrations,
portable pack import, richer library filtering, usage graph, retention preview/policies,
diagnostics completeness and backup/restore UX. Preserve native/floating originals and
verify lossless conversions. Add cancellation/error recovery for export jobs.

Gate: generation resumes without losing verified work; packs round-trip; corrupted or
foreign files are not purged; restore works from a separate backup; upgrade/migration
rollback policy is explicit.

## M6 — Voice Laboratory, optimization and additional engines

Implement comparison sessions, human ratings, capability probes, finite experiment
budgets, resource dashboards and reviewed runtime presets. Compare priority/queue
options, STT profiles and selected alternative TTS engines. Establish a CPU/GPU test
matrix across cold, warm, idle, voice change, concurrency, cancellation, and mixed
workloads before optimizer conclusions. GPU-requested tests require verified hardware
acceleration and must report failure when it is unavailable, not substitute CPU or
software Vulkan. Test GPU sharing deliberately.
CT582 ran the short/long, voice-change, 60-second idle, cancellation and CPU STT
workloads against the baseline, memory-priority and graphics-queue profiles.
Neither option justified changing defaults. See the [native measurements](VALIDATION.md).
Longer contention, per-process residency and listening remain separate gates.
Bare-metal PCIe/SR-IOV passthrough and Venus paravirtualized Vulkan are separate
profiles; Venus does not satisfy PCIe passthrough acceptance.
Optional acoustic affect is a separately evaluated extension, not inferred certainty.

Gate: reproducible evidence, no false automatic quality winner, safe cancellation,
known-good profile restoration and license-aware model selection. Changes to CPU/GPU
allocation require a measured bottleneck and an explicit deployment decision. A GPU
matrix plan or CPU-only coverage does not establish GPU results or complete M6.

## M7 — Release hardening

Complete long-session, restart, storage-pressure, permission, malformed-input,
certificate-renewal and upgrade tests. Package a tagged release with exact provenance,
documented support matrix, install/update/uninstall/restore evidence and user-facing
limitations. Add independent signing only when a maintained key/release process exists.

Gate: all release requirements have evidence or an explicitly scoped exclusion. No
placeholder can be silently presented as a working endpoint.

## Work breakdown and coordination

`config/roadmap.json` contains machine-readable milestone dependencies and exit gates.
Each implementation task should name its requirement IDs, owned files, predecessor,
test evidence and product-visible result. Parallel agents can own UI, orchestration,
adapters and operations when the interfaces are agreed first. Avoid concurrent edits
to the same configuration schema or lifecycle scripts.

Every completed task updates `PROJECT_STATE.md`, the relevant requirement states and
`VALIDATION.md`. An unfinished hardware/browser gate remains visible across agent
handoffs. Do not repeatedly recreate the guest or re-download unchanged model files
as a substitute for diagnosing a failing stage.

## M2 regression checkpoint, 2026-12-16

The standalone continuous-turn suite exposed an over-limit utterance being
sent as a partial turn. The controller now discards the segment until the
configured end-of-silence interval completes. All 3 continuous-turn Firefox
tests passed on the integrated revision. Physical pauses, long utterances,
double-talk and upstream compute-stop latency remain open.

## Native Windows backend qualification

Source candidate available; see [Windows](WINDOWS.md). Qualify real Windows
MSVC builds, NTFS ACLs and recovery, Qwen Vulkan and CPU cloning, speech
recognition and browser turn-taking before production admission. Preserve Linux
evidence and do not treat fixture results as Windows deployment acceptance.
