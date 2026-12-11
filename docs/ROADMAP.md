# Implementation roadmap

The bootstrap implements a useful foundation and records the full target. Work proceeds
through observable end-to-end milestones. Infrastructure tuning must not indefinitely
delay a conversation the owner can actually use.

## M0 — Reproducible foundation and lifecycle

**Current state:** implementation delivered; one install from a local source archive
succeeded in the isolated Ubuntu 24.04 VM. Fresh GitHub install, update/rollback,
uninstall, and snapshot/restore acceptance remain pending.

Deliverables: GitHub bootstrap, immutable source/manifest, application/systemd install,
production Proxmox LXC provisioning without a fixed ID, account/GID/mount guards,
pinned runtime installers, local HTTPS, code rollback and data-preserving uninstall.
CT 581 is not an active or required deployment.

VM gate: keep source checkout separate from installed application; install, repeat,
exercise safe interrupted-stage recovery, update/rollback, and preservation-checked
uninstall. Snapshot and restore clean states. Test HTTPS and independent application
paths in the VM. Fixture or simulated nested-Proxmox evidence must be labeled as such.
Actual Proxmox device, mount, GID, and guest acceptance remains a separate target gate.

## M1 — Real microphone-to-answer vertical slice

**Current state:** the current source checkout passed a one-turn Qwen3:4b CPU
integration and Playwright Chromium smoke over trusted test HTTPS. The browser showed
spoken text and a separate delivery note. Simulated MediaRecorder WebM reached fixture
STT; fixture TTS PCM played, and browser save/export/Trash/restore passed. CT582
completed real RX 5700 XT synthesis and CPU whisper.cpp transcription of generated
speech. Its recorded native matrix covered warm requests, three delivery directions,
a long utterance, client disconnect, and worker restart. CPU STT and GPU TTS also
completed concurrently in one probe. The STT transcript differed in several words.
CT582 has no configured local LLM. M1 remains incomplete; the full real pipeline,
physical audio, and remaining acceptance gates are not verified.

Configure a real uncensored local LLM and exercise its structured answer protocol.
Test TTS/STT inference on CPU when VM GPU passthrough is unavailable. Requested GPU
tests must fail explicitly if the VM has no usable physical GPU; never count software
Vulkan or CPU fallback as GPU success. Use an automated browser with simulated
microphone input for repeatable VM coverage. Cover HTTPS, audio-library save/export/
Trash/restore, and diagnostic self-analysis, including incomplete-evidence reporting.


VM gate: add ten ordinary turns, a technical/numerical turn, a long answer, Stop,
backend failure and recovery, diagnostic self-analysis, and explicit missing-evidence
reporting. Exercise real local STT/TTS inference where practical. Current browser
evidence covers one chat turn and fixture-backed media only. Keep Windows/Firefox
trust, physical microphone, output devices, and listening acceptance as separate
target gates. No raw directions spoken, no cloud calls, no stale playback. Finish
the remaining M1 gates before adding TTS engines.

## M2 — Continuous conversation and complete cancellation

**Current state:** partial. The source has a bounded incremental LLM-to-TTS path with
generation-wide cancellation across active requests. The VM passed 43 focused app
tests, all 9 Firefox browser tests, a targeted astral Unicode regression, and 2
separate continuous-turn Firefox tests for interruption, stop cleanup, restart, and
callback handoff. The full VAD state machine, echo handling, reconnection, and
long-session latency gates remain open.

Continue with VAD/turn completion, push-to-talk fallback, coherent segment planning,
browser playback acknowledgements, and speaker echo/double-talk behavior. The current
transport uses POST fetch with NDJSON. Change transport only if measured tests require it.

Gate: pauses do not prematurely steal the turn; speaking/Stop cancels old audio and
upstream work; no stale events after reconnect; no accumulating latency over a longer
session. Measure audible onset and compute cancellation separately.


## M3 — Expressive coherence, profiles and persistent conversations

Implement capability-conditioned performance direction, continuous style/identity,
pronunciation normalization, bounded pause/volume behavior, user overrides and
conversation/profile settings inheritance. Add persistent history with delivered versus
interrupted content semantics. Validate keyboard/accessibility and device controls.

Gate: blind listening matrix for the requested styles, mixed transitions and unseen
directions. Accuracy and identity must remain acceptable. “Direction produced” is not
the same as “direction audibly followed”.

## M4 — Voice Studio and honest cloning

Implement reference recording/upload/trim/transcript alignment, provenance, voice
registry persistence and restart reconstruction. Add a separately capability-tested
cloning backend/model. Show the actual limitation when an engine cannot combine clone
identity and freeform instruction control. Do not silently downgrade the main voice.

Gate: held-out clone audition, repeatable identity, protected references, deletion
dependency handling and complete export/import metadata. Evaluate alternative cloning
engines only against this concrete need and hardware budget.

## M5 — Generation, durable assets and operations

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
