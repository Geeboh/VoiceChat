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
| C03 | Configurable local LLM URL/model, authenticated when needed; no assumption about Agentic580's API | F / one real API turn with VM `qwen3:4b` | M1: [measured protocol result](VALIDATION.md); production checkpoint qualification and browser acceptance remain separate |
| C04 | Typed and explicitly recorded input with editable transcription | F / Ubuntu Firefox completed one known-speech turn with real STT, local LLM, Radeon TTS and virtual playback | M1: physical Windows microphone and output remain separate |
| C05 | Hands-free VAD, turn completion, configurable pause tolerance and push-to-talk fallback | F | M2: Firefox exercised continuous capture, barge-in and deliberate restart after Stop with synthetic input. An oversized utterance is now discarded through end-of-silence. Physical pauses, false starts and long utterances remain open. |
| C06 | Incremental LLM answers segmented for TTS with bounded queues and coherent prosody | F/P | M2: opt-in framed strict output releases complete validated segments early; real-model quality and sustained queue latency remain open |
| C07 | Stop/interrupt flushes browser playback and propagates to every upstream stage | F/P | M2: no stale audio/events from an older generation; compute-stop timing measured |
| C08 | Echo cancellation and speaker/headset handling; self-audio must not become a new user turn | F/P | M2: device choice and safe reconnect during pending capture; physical headset, speakers and double-talk still need testing |
| C09 | Conversation persistence, titles, search, export, deletion and context limits | F/P | M3: explicit local snapshots, bounded metadata-only search, JSON download, restore and deletion tested in the VM. Snapshots do not extend the model context. |
| C10 | Local LLM capability discovery and adapter-specific streaming/structured-output behavior | F/P | M3: model listing uses the configured endpoint only; tested with a fixture and the VM's local Qwen endpoint. Listing a model does not qualify it. |
| C11 | All runtime LLM roles and execution/fallback targets use qualified uncensored models; no added content moderation or silent sanitization | Required / P | M1/M3/M6 and VT/SA: exact model/prompt/middleware evidence under [the model policy](UNCENSORED-MODELS.md); no universal zero-refusal claim |
| V01 | Automatic tone/emotion/cadence from context without selecting a style each turn | F | M1/M3: same conversational LLM produces speech plus delivery metadata |
| V02 | Open-ended expressive language, mixed emotions and transitions; no exhaustive style enum | F | M3: unseen directions work as input and unsupported controls remain explicit |
| V03 | Direction text is never accidentally spoken or confused with assistant dialogue | F/P | M1/M3: strict field separation exists; semantic stage-direction leakage still needs prompt/listening tests |
| V04 | Stable voice identity across segments/styles and long exchanges | F/P | M3: preset selection exists; human identity consistency over a conversation corpus remains unverified |
| V05 | Serious, brash, amused/laughing, authoritative, sad, intimate, and calm/focus deliveries | P | M3: listening matrix; these are examples, not the entire vocabulary |
| V06 | Rate, pauses, emphasis, intensity and volume have explicit capability and limit semantics | P | M3: no silently ignored precision controls; avoid clipping/unnatural time stretch |
| V07 | Graceful neutral delivery if the LLM's direction is invalid or the backend cannot realize it | P | M3: foundation currently rejects malformed or unsupported directions with a visible error |
| V08 | Pronunciation normalization for numbers, units, dates, acronyms and technical names | F/P | M3: opt-in English renderer preserves original text; intelligibility and identity still need listening evidence |
| V09 | User can override or constrain automatic delivery per voice/conversation | F/P | M3: automatic/manual/inherited settings with reset and preview |
| V10 | Optional acoustic affect input expresses uncertainty and never claims to know a user's feelings | P | M6: consent, confidence, evaluation and disable control before activation |

## Cloning, generation, assets and the laboratory

| ID | Requirement | Initial state | Milestone / acceptance |
| --- | --- | --- | --- |
| S01 | Upload or record reference audio, listen, trim, align reference transcript and record provenance | F/P | M4: Firefox created a consented, sample-checked trim and preserved the original. Transcript alignment and listening remain open. |
| S02 | Clone registration, persistence, model-specific readiness and identity audition | F/P | M4: CT582 reconstructed a registered synthetic reference after restarting the Base worker and synthesized new text. Held-out speaker similarity remains open. |
| S03 | Separate cloning capability from instruction-controlled CustomVoice; no silent quality substitution | F | M4: Base studio does not accept delivery instructions or replace the CustomVoice backend. Native listening remains open. |
| S04 | Standalone long-form generation, segmented jobs, progress, cancellation and resumable outputs | F/P | M5: Firefox stopped and resumed a job and exported the assembled FLAC. Native long-form quality and boundary listening remain open. |
| S05 | Voice comparison and saved presets remember engine/model/revision/voice/reference provenance | F/P | Saved preset revisions bind declared runtime/model and a listed voice. Cross-deployment profile import and qualified clone comparison remain open. |
| A01 | Browser upload/download, bounded formats/sizes/duration, safe generated asset IDs | F | M1: traversal, MIME mismatch, malformed audio and concurrent upload tests |
| A02 | Lossless integer PCM references/masters stored as FLAC; lossy/floating originals retain provenance | F/P | M4: decoded sample equality where lossless conversion is promised |
| A03 | Opus listening/conversation exports and optional WAV compatibility; no giant WAV default archive | F | M1/M5: decode/play exported media and retain codec metadata |
| A04 | ZIP audio packs include media, transcript/settings/provenance and SHA256 checksums | F | M5: bounded import checks hashes, media, metadata and collisions; Firefox exported a clip and imported it into a separate library |
| A05 | Inventory, storage totals, pinning, cleanup preview, Trash, restore and explicit purge | F/P | M5: selected scope only; active references and pinned assets protected |
| A06 | Unknown/corrupt assets, symlinks and foreign files remain untouched by cleanup | F/design | M5: adversarial inventory fixtures, race tests and recovery report |
| A07 | Retention is opt-in; reference voices and models are never silently expired | F/P | The Library previews verified Studio outputs by age and size. An exact confirmation moves only unchanged candidates to recoverable Trash. No background expiry or model deletion. |
| A08 | Exports, live audio buffers, references, generated masters and model cache have distinct lifecycles | Design | M5: backup/retention rules tested for each category |
| B01 | Audition arbitrary text and direction with captured exact settings | F/P | M1/M3: text/direction/voice are saved; seed, sampling and exact runtime/model provenance still need complete recipe capture |
| B02 | Subjective quality ratings and blind comparisons accompany timing metrics | F/P | The browser verifies clip checksums, hides identities until submission and exports listener-entered provenance and optional ratings. Automated playback is not a listening judgment. |
| B03 | Hardware/runtime optimizer tests a finite declared candidate set and can roll back | F/P | M6: disposable pinned workers measured baseline, memory-priority and graphics-queue settings on CT582 without changing the installed services. No winner was selected. |
| B04 | Tests distinguish cold, warm, idle, voice change, concurrency and cancellation behavior | E/F | M6: the native run covered first requests on loaded workers, short/long warm requests, 60 s idle, voice change, concurrent CPU STT and cancel/next. Longer idle, CPU TTS and per-process accounting remain separate. |
| B05 | Multiple TTS/STT/LLM adapters are selectable only after a capability and license check | Design | M6: probe results, versions and limitations displayed before activation |

## Deployment, operation, privacy and quality

| ID | Requirement | Initial state | Milestone / acceptance |
| --- | --- | --- | --- |
| D01 | GitHub-launchable install, update and uninstall; exact source commit recorded | F | M0: immutable archive/manifest verification, interrupted operation and idempotence in isolated Ubuntu 24.04 VM |
| D02 | Optional production Proxmox LXC provisioning with managed GPU attachment, nesting/keyctl, no host driver changes, and no fixed container ID | F | M0: test separately in isolated nested Proxmox where practical, then actual Proxmox guest/device/mount/identity acceptance; CT581 is not a development dependency |
| D03 | Preserve host-data GID1000 passthrough and models array bind with real service-user access tests | E/F | M0: read/write/traverse/create/rename/delete as `voice`; VM fixtures do not establish production mount access |
| D04 | Reuse existing voice group/user and preserve unrelated LXC guests, storage grants and ownership | F | M0: known GID22/GID1000 regression fixtures plus actual Proxmox evidence |
| D05 | APT cache support, bounded network readiness/retry, private stage logs, resume after failure | F | M0: unavailable DHCP/proxy then successful retry without destruction in the isolated VM |
| D06 | Atomic app update, rollback, persistent config/state, owned service checks and port conflict refusal | F / VM update, injected candidate startup failure and rollback passed | M0: [lifecycle evidence](VALIDATION.md); distinguish service startup failure from HTTP readiness timeout |
| D07 | One supervised resident TTS worker with accessible working directory and silent warm-up | F | M1: real local inference where available; exercise restart, slow warm-up, occupied port and invalid model; requested GPU mode must fail rather than fall back |
| D08 | Explicit CPU/GPU budgeting, GPU-wide memory telemetry and coexistence with Jellyfin | E/design | M6: CPU/GPU contention matrix; no claim of VRAM isolation or pinning |
| D09 | Models, application code, mutable state and audio use separate storage/backup policies | F/design | M5: restore drill including array data outside vzdump |
| D10 | Uninstall preserves models, audio, config and certificate state; no implicit LXC destruction | F / disposable VM uninstall and reinstall passed | M0: hashes matched for test config, state, audio, certificate and private key; no production model removal tested |
| D11 | General source/package, installation and destructive lifecycle checks run in an isolated Ubuntu 24.04 VM with separate source checkout and installed app; D12 is the explicitly authorized native GPU-target exception | F | M0: record VM identity, checkout/install separation, snapshot restore and results; VM evidence does not certify physical hardware or actual Proxmox |
| D12 | A new unprivileged GPU test LXC can be provisioned from Proxmox with an interactive next-free-ID default, shared managed Radeon access, GID1000/model mount, automatic dedicated OMP client-key preparation, key-only guest SSH, guest sudo and a diagnostic handoff | F / CT582 authenticated access, Radeon inference, and CPU STT verified | M0/M1: fresh corrected-source provisioning remains untested; preserve the existing guest and host GPU binding; keep native application integration and physical-client acceptance separate |
| P01 | Local HTTPS, explicit authentication and exact-origin controls; internal model APIs stay loopback | F / CT582 LAN client verified public health (200), missing bearer (401), and rejected origin (403) with the public CA | M1: Windows/Firefox trust and physical microphone/playback remain separate |
| P02 | Secrets never appear in URLs, browser source, normal logs or exported diagnostic bundles | F/design | M1/M5: token/key redaction and archive content inspection |
| P03 | No automatic conversation recording/upload or sharing; user understands saved audio scope | F/design | M1/M5: automated browser coverage plus physical Windows acceptance for actual device behavior |
| P04 | Model/reference licenses and permitted provenance are attached to exports and model entries | Design | M4/M6: code license does not override checkpoint license |
| Q01 | Structured logs, correlation/generation IDs, stage timings, diagnostics enabled by default | F/P | M1/M2: request trace through every stage without raw private content by default; diagnostic self-analysis checks completeness and omissions |
| Q02 | Support export has a completeness manifest and reports missing tests as missing | F / CT582 diagnostic ZIP analyzed offline | M5: unknown backend configuration and a skipped or unsuccessful Vulkan probe are not positive evidence |
| Q03 | Tests distinguish measured, inferred, implemented, planned and unverified claims | Design | Every milestone: evidence and documentation review |
| Q04 | Keyboard navigation, readable focus/status, accessible playback controls and clear errors | F/P | M3: actual browser/accessibility review |
| Q05 | Architecture permits replacing the foundation server/transport without replacing model/data contracts | Design | M2: stable versioned DTO/adapter tests and compatibility notes |

## Voice tools, reusable identities and scenes

The broker exposes discovery and session voice operations. Session model writes require an administrator setting and a user grant. Other catalog entries are not automatically executable.
The [VT/SA work plan](../config/voice-tools-roadmap.json) supplements the M milestones.

| ID | Requirement | State / acceptance |
| --- | --- | --- |
| T01 | Conversational LLM discovers all implemented, user-authorized domain operations, retrieves exact schemas/manual topics and uses the same services as the UI | F/P / VT1: discovery, session voice selection and undo use the broker; full real-model selection, audition and undo remain an acceptance gate |
| T02 | Saved user clone can be the assistant's voice, a persona voice, a scene actor or standalone speaker for arbitrary new dialogue | P / VT2–VT3: persistent registry, restart reconstruction, authorized reuse |
| T03 | Curated references can refine a clone through immutable candidates, held-out evaluation, promotion and restore | P / VT3: genuine-source filtering, fixed baseline, actual evaluation lineage |
| T04 | Reference improvement, multi-reference conditioning and weight fine-tuning are distinct qualified capabilities | P / VT3: no implicit online learning or unsupported fusion |
| T05 | Younger/older and masculine/feminine/androgynous vocal variants preserve source lineage and declare transformation method | P / VT4: native/DSP/conversion distinctions and identity listening gate |
| T06 | Persona/profile/preferences have scoped versioned updates and undo; ordinary delivery remains freeform | F/P / VT2–VT5: saved persona and profile revisions, session activation/deactivation and speech-only dictionary overrides implemented. Feedback provenance and audible identity remain open. |
| T07 | Multiple actors interact in bounded scenarios with separate roles, knowledge, voices and user agency | P / SA4: actual turn/overlap scheduling, no fabricated real-user actions |
| T08 | Listener/source positions, directions, motion, distance and output modes have explicit coordinate and renderer semantics | F/P / SA2: bounded browser playback supports stereo pan, distance attenuation and generic HRTF on supported devices. Calibrated spatial listening remains open. |
| T09 | Measured IRs, synthetic rooms and physical solvers are separate; imported assets retain license/layout/hash/provenance | P / SA2: channel/gain/import and attribution evidence |
| T10 | Weather, ambience, voice effects and scene buses are independently adjustable and composable | P / SA3: bounded graphs, smooth changes, headroom/latency and dry source preservation |
| T11 | Inner narration, ear-separated binaural beats, monaural patterns and pulses have distinct routes; preset labels do not claim measured brain states | F/P / SA3: Firefox measured separated carriers, summed stereo carriers and pulse sidebands. Inner narration and physical headphone listening remain open. |
| T12 | States, interactive journeys, loops and bookmarks use one audio clock, bounded resources and reliable cancellation | P / SA4: seek/restart/loop/late-event tests |
| T13 | Scene exports include optional dry stems, mix and reproducible recipe/attribution pack | P / SA5: render/export and reconstruction evidence |
| T14 | Actor Stop, scene Stop and emergency all-audio Stop have explicit scopes and actual acknowledgements | P / SA1–SA5: no orphaned loops/tails/jobs or stale restart |
| T15 | General builds/tests run in a VM; the explicitly authorized D12 GPU test LXC permits its native preparation and inference tests; removed preflight CT581 is not a dependency | Policy / every VT/SA task: recorded environment and separate GPU/browser/listening gates |
| T16 | Capability-based target selection and browser CPU/GPU offload; optional versioned native desktop worker; no silent target/fallback changes | F/P / VT1: Firefox verified CPU clip analysis, cancellation and refusal of unavailable WebGPU. Physical WebGPU execution and a native desktop worker remain open. |
| T17 | Typed nonverbal vocal events remain distinct from dialogue and delivery metadata | P / SA3: event validation, scheduling, cancellation and Stop behavior |
| T18 | Voice-specific vocal palettes support qualified generative or cached coughs, sighs, laughter, sneezes, groans, yells and other events with provenance | F/P / VT2/SA3: cached event playback requires a matching preset revision, authorized asset and explicit rights. Generative event synthesis and listening remain open. |

## Scope discipline

The first release targets a trusted household LAN and one active conversation worker.
Multi-user tenancy, internet exposure, telephone integration, arbitrary remote agent
execution and GPU partitioning are not implicit requirements. They need separate
authentication, scheduling and threat-model work before being added.

Features may move between milestones when dependencies warrant it, but they may not
silently disappear. Update this table and the acceptance evidence when scope changes.
