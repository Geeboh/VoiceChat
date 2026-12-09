# Implementation roadmap

The bootstrap implements a useful foundation and records the full target. Work proceeds
through observable end-to-end milestones. Infrastructure tuning must not indefinitely
delay a conversation the owner can actually use.

## Parallel voice-tools and audio-scene track

`config/voice-tools-roadmap.json` adds VT1–VT5 and SA1–SA5 without renaming existing
M milestones. It covers LLM-operated voice/profile/persona tools, reusable user clones,
reference-bank refinement, spatial audio, environments, actors/scenarios, effects,
patterns and journeys. See [the voice design](VOICE-TOOLS.md) and
[scene design](SCENE-AUDIO.md).

Implementation dependencies and acceptance evidence are separate. All builds/tests
run in the isolated VM; CT 581 is removed. A missing physical/listening gate blocks
the corresponding claim or release, not independent registry/protocol/UI work.
Earlier CT adoption examples are historical. Reconcile the active OMP checkout before
merging this track; do not replace its task history with an older published snapshot.

## M0 — Reproducible foundation and lifecycle

**Current state:** implementation delivered; local/fixture validation recorded; fresh
target-machine installation and rollback acceptance pending.

Deliverables: GitHub bootstrap, immutable source/manifest, application/systemd install,
new-LXC provisioning, account/GID/mount guards, pinned runtime installers, local HTTPS,
code rollback and data-preserving uninstall. CT581 adoption is historical; use the
isolated test VM for builds and acceptance work.

Gate: install in a disposable Ubuntu VM, repeat safely, simulate an interrupted
operation, reject unrelated listeners/units, update/rollback, and uninstall while
hashes of preserved data remain unchanged. Check the optional Proxmox device/mount
and ID mapping separately in an isolated nested-Proxmox acceptance environment.

## M1 — Real microphone-to-answer vertical slice

**Current state:** foundation paths implemented. A separate OMP checkpoint reports
trusted-HTTPS Chromium with a real local LLM, synthetic microphone and fixture
STT/TTS. Source reconciliation and native/physical acceptance remain pending; see
`prompts/RECONCILE-M1-VM.md` and `docs/VALIDATION.md`.

Configure the actual local LLM, test its structured answer protocol, and verify the
pinned TTS and optional CPU STT on the target guest. From Windows/Firefox, record,
inspect/correct transcript, send, hear the answer, interrupt with Stop, and save/export
a clip. Add useful stage timing and error states. Collect a real listening report.

Gate: ten ordinary turns, a technical/numerical turn, a long answer, an interruption,
backend failure/recovery, and audio save/Trash/restore over trusted LAN HTTPS. No raw
directions spoken, no cloud calls, no stale playback. This is the first milestone to
finish before adding additional TTS engines.

## M2 — Continuous conversation and complete cancellation

**Current state:** planned beyond the foundation's explicit turns.

Implement VAD/turn completion, push-to-talk fallback, incremental answer parsing,
coherent segment planning, bounded LLM/TTS/audio queues, generation-wide cancellation
and browser playback acknowledgements. Select ASGI/WebSocket/local WebRTC/AudioWorklet
based on actual transport tests. Add speaker echo/double-talk and reconnect behavior.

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
options, STT profiles and selected alternative TTS engines. Test GPU sharing deliberately.
Optional acoustic affect is a separately evaluated extension, not inferred certainty.

Gate: reproducible evidence, no false automatic quality winner, safe cancellation,
known-good profile restoration and license-aware model selection. Changes to CPU/GPU
allocation require a measured bottleneck and an explicit deployment decision.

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
