# Documentation index

| Document | Purpose |
| --- | --- |
| [Project state](../PROJECT_STATE.md) | Actual state, decisions, missing deployment inputs |
| [Install](INSTALL.md) | Ubuntu VM installation, optional production Proxmox path, runtimes and LAN HTTPS |
| [Windows](WINDOWS.md) | Native Windows shared backend, model workers, cloning and qualification gates |
| [GPU test LXC](GPU-TEST-LXC.md) | Next-free-ID prompt, authorized Radeon target, automatic OMP keys, guarded recovery and handoff |
| [VM testing](VM-TESTING.md) | QEMU setup, snapshots, GPU limits, and VM evidence boundaries |
| [Lifecycle](LIFECYCLE.md) | Install/update/rollback/uninstall implementation and scope |
| [Requirements](REQUIREMENTS.md) | Product requirements with milestone ownership and acceptance |
| [Architecture](ARCHITECTURE.md) | Services, contracts, data paths and cancellation design |
| [Performance direction](PERFORMANCE-DIRECTION.md) | Automatic tone/cadence without a style enum |
| [Voice tools](VOICE-TOOLS.md) | LLM-operated voice, library, persona and application contracts |
| [Voice operator manual](VOICE-TOOLS-MANUAL.md) | On-demand model-facing workflows and tool reference |
| [Clone lifecycle](VOICE-CLONE-LIFECYCLE.md) | Reusable user clones, reference banks, candidate refinement and rollback |
| [Audio scenes](SCENE-AUDIO.md) | Multi-persona scenarios, spatial rendering, rooms, atmospheres, effects and timelines |
| [Scene operator manual](SCENE-AUDIO-MANUAL.md) | LLM scene, actor, spatial, mixing and journey operations |
| [Scene presets](SCENE-AUDIO-PRESETS.md) | 128 composable specification-only environments, atmospheres, effects and special experiences |
| [Development environment](DEVELOPMENT-ENVIRONMENT.md) | VM-only builds/tests and historical CT581 status |
| [Application foundation](APP-FOUNDATION.md) | Implemented API/UI and deliberate limits |
| [Verified baseline](VERIFIED-BASELINE.md) | User measurements, provenance and unresolved observations |
| [Model/runtime audit](MODEL-RUNTIME-AUDIT.md) | Verified capabilities, licenses and comparison recommendations |
| [Uncensored model policy](UNCENSORED-MODELS.md) | All runtime roles, content fidelity, model qualification and fallback requirements |
| [STT](STT.md) | Optional pinned CPU recognition service |
| [Audio data](AUDIO-DATA.md) | Uploads, compression, packs, archive and retention contracts |
| [Security and privacy](SECURITY-PRIVACY.md) | Authentication, local processing and data boundaries |
| [Diagnostics](DIAGNOSTICS.md) | Timings, evidence completeness and support exports |
| [Diagnostic tools](DIAGNOSTIC-TOOLS.md) | Bounded support bundles and benchmark analysis commands |
| [Voice Laboratory](VOICE-LABORATORY.md) | Listening tests and bounded optimization experiments |
| [UX](UX.md) | Conversation, Voice Studio, Generation Studio and Laboratory |
| [Roadmap](ROADMAP.md) | Dependency-ordered implementation plan |
| [Acceptance](ACCEPTANCE.md) | Measurable product and deployment gates |
| [Validation](VALIDATION.md) | Tests actually performed for this snapshot |
| [Operations](OPERATIONS.md) | Health, backups, upgrades, recovery and common faults |
| [Source references](SOURCES.md) | Primary upstream documentation |
| [Decisions](adr/0001-baseline-and-boundaries.md) | Why the baseline and boundaries were chosen |
| [Third parties](../THIRD_PARTY.md) | Code/model license distinctions |
| [Change log](../CHANGELOG.md) | Bootstrap release contents and known completion gates |
| [Kickoff](../prompts/OMP-KICKOFF.md) | Agent implementation orchestration prompt |
| [Continue](../prompts/CONTINUE.md) | Resume prompt |
| [M1 VM continuation](../prompts/RECONCILE-M1-VM.md) | Reconcile the reported browser checkpoint, publish integration and finish runnable VM gates |
| [GPU LXC OMP continuation](../prompts/GPU-LXC-OMP.md) | Verify the new SSH/GPU target and run native inference acceptance |
| [Review](../prompts/REVIEW.md) | Evidence-driven milestone review prompt |
| [Release](../prompts/RELEASE.md) | Release-readiness and rollback prompt |
| [Voice-tools implementation](../prompts/VOICE-TOOLS-IMPLEMENTATION.md) | Reconcile active OMP work and implement the first actual tool slice |

Schemas describe contracts, including planned ones. A JSON Schema in this repository
does not mean every adapter or browser path implements that contract yet.
