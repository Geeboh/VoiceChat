# Change log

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
