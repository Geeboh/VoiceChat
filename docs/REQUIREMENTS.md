# Product requirements and traceability

The intended product is a private, lifelike conversation system. The foundation is
an implementation starting point. **F** means a foundation path exists and still
needs acceptance; **P** means planned; **E** means supported by supplied preflight
evidence. Milestones are defined in `ROADMAP.md`.

## Conversation and voice

| ID | Requirement | Initial state | Milestone / acceptance |
| --- | --- | --- | --- |
| C01 | All inference, audio processing and conversation data stay on configured local services | F | M1: complete a session with internet access blocked after installation |
| C02 | Windows browser UI over LAN HTTPS, including Firefox microphone permission and audio output | F | M1: actual browser secure-context and microphone/playback test |
| C03 | Configurable local LLM URL/model, authenticated when needed; no assumption about Agentic580's API | F | M1: real endpoint probe, first-answer timing and error recovery |
| C04 | Typed and explicitly recorded input with editable transcription | F | M1: record, inspect transcript, submit, hear answer |
| C05 | Hands-free VAD, turn completion, configurable pause tolerance and push-to-talk fallback | P | M2: false starts, thinking pauses, silence and long utterances |
| C06 | Incremental LLM answers segmented for TTS with bounded queues and coherent prosody | F/P | M2: prove early browser playback, validated records, explicit fallback and bounded cancellation; model quality and longer sessions remain pending |
| C07 | Stop/interrupt flushes browser playback and propagates to every upstream stage | F/P | M2: no stale audio/events from an older generation; compute-stop timing measured |
| C08 | Echo cancellation and speaker/headset handling; self-audio must not become a new user turn | P | M2: headset and speakers, double-talk, device change and reconnect |
| C09 | Conversation persistence, titles, search, export, deletion and context limits | P | M3: restart/reconnect preserve intentional state and explain truncation |
| C10 | Local LLM capability discovery and adapter-specific streaming/structured-output behavior | F/P | M3: OpenAI-compatible baseline plus native Ollama contract tests |
| V01 | Automatic tone/emotion/cadence from context without selecting a style each turn | F | M1/M3: same conversational LLM produces speech plus delivery metadata |
| V02 | Open-ended expressive language, mixed emotions and transitions; no exhaustive style enum | F | M3: unseen directions work as input and unsupported controls remain explicit |
| V03 | Direction text is never accidentally spoken or confused with assistant dialogue | F/P | M1/M3: strict field separation exists; semantic stage-direction leakage still needs prompt/listening tests |
| V04 | Stable voice identity across segments/styles and long exchanges | F/P | M3: preset selection exists; human identity consistency over a conversation corpus remains unverified |
| V05 | Serious, brash, amused/laughing, authoritative, sad, intimate, and calm/focus deliveries | P | M3: listening matrix; these are examples, not the entire vocabulary |
| V06 | Rate, pauses, emphasis, intensity and volume have explicit capability and limit semantics | P | M3: no silently ignored precision controls; avoid clipping/unnatural time stretch |
| V07 | Graceful neutral delivery if the LLM's direction is invalid or the backend cannot realize it | P | M3: foundation currently rejects malformed or unsupported directions with a visible error |
| V08 | Pronunciation normalization for numbers, units, dates, acronyms and technical names | P | M3: preserve original text, reversible spoken form, pronunciation regression set |
| V09 | User can override or constrain automatic delivery per voice/conversation | F/P | M3: automatic/manual/inherited settings with reset and preview |
| V10 | Optional acoustic affect input expresses uncertainty and never claims to know a user's feelings | P | M6: consent, confidence, evaluation and disable control before activation |

## Cloning, generation, assets and the laboratory

| ID | Requirement | Initial state | Milestone / acceptance |
| --- | --- | --- | --- |
| S01 | Upload or record reference audio, listen, trim, align reference transcript and record provenance | F/P | M4: multiple browser audio formats, silent/clipped/too-short references |
| S02 | Clone registration, persistence, model-specific readiness and identity audition | P | M4: restart reconstructs runtime registry; held-out voice similarity test |
| S03 | Separate cloning capability from instruction-controlled CustomVoice; no silent quality substitution | F/design | M4: Base rejects instructions; UI honestly shows allowed controls |
| S04 | Standalone long-form generation, segmented jobs, progress, cancellation and resumable outputs | F/P | M5: partial jobs, restart, concatenation and boundary quality |
| S05 | Voice comparison and saved presets remember engine/model/revision/voice/reference provenance | P | M4/M5: portable export/import and unavailable-model recovery |
| A01 | Browser upload/download, bounded formats/sizes/duration, safe generated asset IDs | F | M1: traversal, MIME mismatch, malformed audio and concurrent upload tests |
| A02 | Lossless integer PCM references/masters stored as FLAC; lossy/floating originals retain provenance | F/P | M4: decoded sample equality where lossless conversion is promised |
| A03 | Opus listening/conversation exports and optional WAV compatibility; no giant WAV default archive | F | M1/M5: decode/play exported media and retain codec metadata |
| A04 | ZIP audio packs include media, transcript/settings/provenance and SHA256 checksums | F/P | M5: round-trip pack verification without archive traversal or duplicate IDs |
| A05 | Inventory, storage totals, pinning, cleanup preview, Trash, restore and explicit purge | F/P | M5: selected scope only; active references and pinned assets protected |
| A06 | Unknown/corrupt assets, symlinks and foreign files remain untouched by cleanup | F/design | M5: adversarial inventory fixtures, race tests and recovery report |
| A07 | Retention is opt-in; reference voices and models are never silently expired | Design | M5: preview counts/bytes and audit event before a destructive operation |
| A08 | Exports, live audio buffers, references, generated masters and model cache have distinct lifecycles | Design | M5: backup/retention rules tested for each category |
| B01 | Audition arbitrary text and direction with captured exact settings | F/P | M1/M3: text/direction/voice are saved; seed, sampling and exact runtime/model provenance still need complete recipe capture |
| B02 | Subjective quality ratings and blind comparisons accompany timing metrics | P | M3: ratings are required for quality claims, not inferred from file length/RMS |
| B03 | Hardware/runtime optimizer tests a finite declared candidate set and can roll back | P | M6: one change at a time initially; no overclocking or forced unknown flags; first establish CPU/GPU × cold/warm/idle/voice-change/concurrency/cancellation baseline |
| B04 | Tests distinguish cold, warm, idle, voice change, concurrency and cancellation behavior | E/P | M6: randomized repeated scenarios with enough samples for stated statistics; include CPU and requested-GPU profiles |
| B05 | Multiple TTS/STT/LLM adapters are selectable only after a capability and license check | Design | M6: probe results, versions and limitations displayed before activation |

## Deployment, operation, privacy and quality

| ID | Requirement | Initial state | Milestone / acceptance |
| --- | --- | --- | --- |
| D01 | GitHub-launchable install, update and uninstall; exact source commit recorded | F | M0: immutable archive/manifest verification, interrupted operation and idempotence in isolated Ubuntu 24.04 VM |
| D02 | Production Proxmox LXC provisioning with managed GPU attachment, nesting/keyctl, and no host driver changes; no fixed container ID | F | M0: isolated simulation where practical, then actual Proxmox guest/device/mount/identity acceptance |
| D03 | Preserve host-data GID1000 passthrough and models array bind with real service-user access tests | E/F | M0: read/write/traverse/create/rename/delete as voice; VM fixture tests do not establish production mount access |
| D04 | Reuse existing voice group/user and preserve unrelated LXC guests, storage grants and ownership | F | M0: known GID22/GID1000 regression fixtures plus actual Proxmox evidence |
| D05 | APT cache support, bounded network readiness/retry, private stage logs, resume after failure | F | M0: unavailable DHCP/proxy then successful retry without destruction in the isolated VM |
| D06 | Atomic app update, rollback, persistent config/state, owned service checks and port conflict refusal | F | M0: failed candidate and unrelated listener tests in the isolated VM |
| D07 | One supervised resident TTS worker with accessible working directory and silent warm-up | F | M1: real local inference where available; CPU inference is valid coverage, requested GPU mode must fail rather than fall back |
| D08 | Explicit CPU/GPU budgeting, GPU-wide memory telemetry and coexistence with Jellyfin | E/design | M6: CPU/GPU matrix and contention evidence; no claim of VRAM isolation or pinning |
| D09 | Models, application code, mutable state and audio use separate storage/backup policies | F/design | M5: restore drill including array data outside vzdump |
| D10 | Uninstall preserves models, audio, config and certificate state; no implicit LXC destruction | F | M0: byte-for-byte preservation fixtures and disposable-VM verification |
| D11 | All application builds, native compilation, installation, integration and destructive lifecycle tests run in an isolated Ubuntu 24.04 VM with separate source checkout and installed app; snapshots/restores provide clean states | F | M0: record VM identity, checkout/install separation, snapshot restore and results; VM evidence does not certify physical hardware or actual Proxmox |
| P01 | Local HTTPS, explicit authentication and exact-origin controls; internal model APIs stay loopback | F | M1: automated VM HTTPS/browser test with simulated microphone, then separate Windows/Firefox trust and physical microphone/playback test |
| P02 | Secrets never appear in URLs, browser source, normal logs or exported diagnostic bundles | F/design | M1/M5: token/key redaction and archive content inspection |
| P03 | No automatic conversation recording/upload or sharing; user understands saved audio scope | F/design | M1/M5: automated browser coverage plus physical Windows acceptance for actual device behavior |
| P04 | Model/reference licenses and permitted provenance are attached to exports and model entries | Design | M4/M6: code license does not override checkpoint license |
| Q01 | Structured logs, correlation/generation IDs, stage timings, diagnostics enabled by default | F/P | M1/M2: request trace through every stage without raw private content by default; diagnostic self-analysis checks completeness and omissions |
| Q02 | Support export has a completeness manifest and reports missing tests as missing | F/P | M5: incomplete preflight cannot pass as complete end-to-end evidence |
| Q03 | Tests distinguish measured, inferred, implemented, planned and unverified claims | Design | Every milestone: evidence and documentation review |
| Q04 | Keyboard navigation, readable focus/status, accessible playback controls and clear errors | F/P | M3: actual browser/accessibility review |
| Q05 | Architecture permits replacing the foundation server/transport without replacing model/data contracts | Design | M2: stable versioned DTO/adapter tests and compatibility notes |

## Scope discipline

The first release targets a trusted household LAN and one active conversation worker.
Multi-user tenancy, internet exposure, telephone integration, arbitrary remote agent
execution and GPU partitioning are not implicit requirements. They need separate
authentication, scheduling and threat-model work before being added.

Features may move between milestones when dependencies warrant it, but they may not
silently disappear. Update this table and the acceptance evidence when scope changes.
