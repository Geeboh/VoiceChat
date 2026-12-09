# Documentation index

| Document | Purpose |
| --- | --- |
| [Project state](../PROJECT_STATE.md) | Actual state, decisions, missing deployment inputs |
| [Install](INSTALL.md) | Isolated Ubuntu 24.04 test VM, production Proxmox LXC, runtimes, LAN HTTPS, and first use |
| [VM testing](VM-TESTING.md) | QEMU setup, snapshots, GPU limits, and VM evidence boundaries |
| [Lifecycle](LIFECYCLE.md) | Install/update/rollback/uninstall implementation and scope |
| [Requirements](REQUIREMENTS.md) | Product requirements with milestone ownership and acceptance |
| [Architecture](ARCHITECTURE.md) | Services, contracts, data paths and cancellation design |
| [Performance direction](PERFORMANCE-DIRECTION.md) | Automatic tone/cadence without a style enum |
| [Application foundation](APP-FOUNDATION.md) | Implemented API/UI and deliberate limits |
| [Verified baseline](VERIFIED-BASELINE.md) | User measurements, provenance and unresolved observations |
| [Model/runtime audit](MODEL-RUNTIME-AUDIT.md) | Verified capabilities, licenses and comparison recommendations |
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
| [Review](../prompts/REVIEW.md) | Evidence-driven milestone review prompt |
| [Release](../prompts/RELEASE.md) | Release-readiness and rollback prompt |

Schemas describe contracts, including planned ones. A JSON Schema in this repository
does not mean every adapter or browser path implements that contract yet.
