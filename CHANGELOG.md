# Change log

## Unreleased — LLM voice tools and interactive audio scenes

- Preserve full-length Unicode transcripts and delivery notes across library
  restarts and audio-pack exports. Reject oversized manifests without replacing
  the last valid copy.
- Keep the playback indicator on the current turn until its last segment finishes.
- Report unavailable Vulkan enumeration and unknown backend configuration in
  diagnostic ZIP analysis instead of treating missing observations as evidence.
- Support LAN HTTPS clients that connect by IPv4 address without sending a TLS
  server name. Keep certificate, authentication and origin checks enabled.
- Add opt-in read-only LLM tools for runtime voice discovery and manual lookup.
  Keep tool exchanges separate from spoken output.
- Add hands-free input, generation-scoped Stop and bounded segment playback.
  Keep explicit turns available when the backend cannot return the strict schema.
- Prompt for the GPU test container number when `--ctid` is omitted. Enter accepts
  Proxmox's next free cluster VM/LXC ID; explicit IDs support automation. Resume
  requires the original explicit ID and never allocates a new target.
- Fix official template discovery for both two-column and architecture-suffixed
  Proxmox catalogue output, retaining checksum validation when reusing cached images.
- Normalize Proxmox's raw-comment and encoded description formats without relaxing
  exact ownership checks. Record successful `pct create` before validation and add
  guarded reconciliation for interrupted checkpoints and the known legacy failure.
- Add explicit early `--upgrade-provisioner` recovery with private backups and source
  history. Keep the resource/key plan frozen and refuse new source changes after
  foundation installation starts. Retrying an already-applied upgrade is a no-op,
  allowing the same command to resume later failures. Preserve the owner's now-working CT582.
- Record the owner-reported GPU guest handoff separately from CI, authenticated SSH,
  native inference and physical browser/listening acceptance.
- Remove the manual OMP key-copy prerequisite. The GPU launcher automatically
  creates/verifies a dedicated key in the selected running client CT, exports only
  the public half and records its identity path in the handoff. Preserve existing
  keys, validate pairs, recover an owned missing public half and retain the frozen
  key on resume. Preview remains free of client-key mutation.
- Add the explicitly requested Proxmox GPU test LXC launcher: managed shared Radeon,
  preserved GID1000 model mount, client-public-key SSH, separate operator
  account with guest sudo, private stage logs, live device/store checks and an OMP
  handoff. Resume keeps the original identity/source and refreshes actual readiness.
- Base GPU-target work on the published OMP/feature integration and record its limited
  exception to VM-only testing. Source/package checks remain inside an isolated VM.
- Add a continuation prompt for the owner-reported T6 browser checkpoint: preserve
  active OMP commits, integrate the published feature branch, and publish to the
  already authorized repository. Separate runnable CPU/lifecycle VM checks from
  physical GPU, Windows/Firefox and listening gates; correct stale CT581 examples.
- Require uncensored local runtime models across all LLM roles and execution/fallback
  targets; prohibit added content moderation and silent sanitization. Record actual
  model qualification separately from any universal zero-refusal claim.
- Specify 99 voice/application/scene operations with input schemas, capabilities,
  grants, bounded work, revisions, results and honest disconnected status.
- Add two topic-based operator manuals, compact voice/scene prompts and a working
  offline catalog/manual helper. Live LLM dispatch remains implementation work.
- Make saved user clones reusable assistant, persona and actor voices. Add reference
  banks and candidate/evaluate/promote/restore refinement; distinguish reference
  improvements from separate qualified model training.
- Specify vocal age/presentation variants, interactive multi-persona scenarios,
  spatial positioning, rooms/IRs, weather, effects, tone patterns, journeys and loops.
- Add 128 composable preset specifications, including 36 additional special scene
  workflows beyond the four core listening modes. No audio assets or modules are
  implied to be installed by these catalogs.
- Add voice/library/scene schemas and independent VT/SA work plans, preserving M IDs.
- Record the removal of preflight CT 581 and require VM-only builds/tests. CI checks
  its VM environment before executing source/fixture validation.
- Add 17 offline-helper regression tests for discovery, bounded manuals, schema
  export, trusted paths and explicitly non-executable contracts. VM results are
  recorded separately from actual backend/GPU/browser/listening acceptance.

## 0.1.0-bootstrap — 2026-12-09

Initial public build bootstrap and executable application foundation.

- Add direct GitHub install/update/uninstall, atomic application release switching,
  rollback, complete source manifests, and data-preserving lifecycle operations.
- Add a resumable new Proxmox guest path with Ubuntu 24.04, managed shared Radeon
  access, nesting/keyctl, GID 1000 passthrough, the array model mount, and an optional
  HTTP APT cache. Existing containers are refused rather than recreated.
- Add a browser conversation and audition interface, strict LLM-generated freeform
  delivery directions, streamed PCM playback, explicit microphone transcription,
  Stop controls, audio upload/export, and reversible Trash.
- Add pinned qwentts.cpp/Vulkan TTS preparation and a supervised warmed worker,
  optional pinned CPU whisper.cpp recognition, and a dedicated local HTTPS proxy.
- Add compressed audio handling, guarded purge previews, bounded diagnostics,
  benchmark analysis, and selected earlier preflight helpers.
- Consolidate 57 requirements, verified hardware evidence, upstream capability and
  license research, architecture, acceptance gates, roadmap, and implementation
  prompts. Record the difference between implemented and planned capabilities.
- Add 127 passing integrated tests plus source checks and a GitHub CI workflow.

### Completion gates

The application currently uses explicit recording/turn submission, completes the
LLM answer before synthesis, and uses named CustomVoice presets. Continuous VAD,
incremental LLM segmentation, complete barge-in, persistent conversations/profiles,
the cloning workflow, and richer generation/archive policy remain roadmap work.

Actual Proxmox lifecycle acceptance, the new native build profile, CPU recognition
quality, Windows browser trust/microphone/playback, and human listening comparisons
must be run on the target system. Earlier TTS measurements remain valid only for
their documented runtime, test, and hardware scope. This is a source bootstrap,
not a signed binary release or a completed hands-free product.
