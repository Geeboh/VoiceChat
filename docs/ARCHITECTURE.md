# Architecture

## Product boundary and deployment

VoiceChat owns the browser experience, conversational orchestration, performance
directions, audio assets, diagnostics and lifecycle tooling. It calls separately
supervised local inference services through adapters. The existing local LLM server
can remain in another guest; no assumption about its model or port is built in.

## Test and deployment environments

General development builds, source/package checks and destructive lifecycle tests
run in an isolated Ubuntu 24.04 test VM. The owner's authorized GPU test LXC is the
limited exception for native preparation, necessary compilation and GPU/integration
tests; see [the target instructions](GPU-TEST-LXC.md). Keep the VM's source checkout
separate from the installed application, and use VM snapshots/restores for repeatable
clean states. This VM is a test boundary, not the production deployment.

Production remains a Proxmox-managed LXC with the existing account/GID, managed render
device, and models-array mount. Provisioning does not depend on a fixed container ID.
The removed preflight deployment is not active or required. A new guest selected
through the launcher's next-free-ID prompt receives a fresh identity, including when
an old number is legitimately reused. A simulated nested-Proxmox result is not
evidence of actual Proxmox behavior.

When physical GPU passthrough into the VM is unavailable, CPU inference and
hardware-independent coverage continue. A requested GPU test must fail explicitly
unless hardware acceleration is verified; software Vulkan and CPU fallback are not
GPU results. Physical Radeon performance and Windows/Firefox microphone, speaker, and
listening acceptance remain separate target gates.

Earlier workspace and VM observations are recorded in [project state](../PROJECT_STATE.md)
and [validation](VALIDATION.md); inspect current access before running native tests.
The owner has reported the new CT582 ready for OMP with physical render/Vulkan access,
while native GPU inference remains pending. Historical RX 5700 XT measurements remain
in `VERIFIED-BASELINE.md` and are not results from the current VM or new GPU guest.

```mermaid
flowchart TD
    B[Windows browser] --> H[Local HTTPS proxy]
    H --> A[VoiceChat application]
    A --> O[Turn orchestrator]
    O --> S[Local speech recognition]
    O --> L[Local conversation LLM]
    L --> D[Delivery adapter]
    D --> T[Resident local TTS]
    T --> O
    O --> A
    A --> R[Audio and conversation storage]
    A --> E[Diagnostics and experiment records]
```

The initial application uses Python's standard-library HTTP server and static browser
assets to provide a small installable path without a dependency resolver. That is a
foundation choice, not a permanent restriction. M2 should evaluate an ASGI/WebSocket
or local WebRTC transport against real cancellation and backpressure requirements.
Do not rewrite the UI or model contracts merely to change transport.

## Processes and ownership

| Process | Principal | Listener | Storage and responsibility |
| --- | --- | --- | --- |
| `voicechat.service` | Existing `voice` account | `127.0.0.1:8765` | Orchestration, API, UI; mutable state under `/var/lib/voicechat` |
| `voicechat-tts.service` | `voice` | `127.0.0.1:8080` | Pinned qwentts/Vulkan; one worker, model and binary provenance |
| `voicechat-stt.service` | `voice` | `127.0.0.1:8081` | Optional CPU whisper.cpp; browser recordings are normalized before upload |
| `voicechat-https.service` | `voicechat-proxy` | LAN HTTPS `8443` | Local Caddy CA or supplied cert; forwards only the application |
| Local LLM server | Existing deployment | Explicit configured local URL | Text generation; independent resource budget and lifecycle |

Executable release directories are root-owned. Runtime binaries are promoted from an
unprivileged build into a separate root-owned runtime cache. Inference services do
not run as root. Model and audio directories use the already authorized shared group,
without changing ownership of the whole array.

For production, the Proxmox host retains `amdgpu`; the LXC receives only its managed
render node for Vulkan. This path does not require `/dev/kfd`, privileged LXC, raw
device-major rules, or a ROCm installation. Another future backend may have different
requirements, which must be separately justified and probed. This production path does
not establish GPU passthrough to the isolated test VM.

Bare-metal PCIe or SR-IOV passthrough to the test VM is separate from render-node
sharing and Venus paravirtualized Vulkan. It requires host `vfio-pci` binding and
explicit VFIO device access through the outer LXC. The observed Navi 10 remains bound
to `amdgpu`; no VFIO path is established here. Do not change host binding or LXC device
access without explicit approval. Venus results must be labeled paravirtualized and
cannot satisfy bare-metal passthrough acceptance.

## Model adapter contract

An adapter has identity, revision, health, capabilities, request validation,
synthesis/transcription, cancellation and diagnostics methods. The capability record
must describe **the specific runtime build plus checkpoint**, not just a model family.

Essential TTS fields are:

- accepted input style: complete text, progressive text, or both;
- returned framing: raw PCM/encoded audio, sample rate, sample width, channel count;
- natural-language instruction support and limits;
- preset voice selection, cloning, voice design, reference format and persistence;
- rate/pitch/gain/pause/non-verbal controls and whether they are exact or best effort;
- concurrency, maximum request/context limits, cancellation acknowledgement;
- model/runtime license references, language coverage and verified benchmark profiles.

The measured qwentts endpoint streams output for a request whose text is already
complete. This does **not** establish true streaming text input. The orchestrator
must initially submit coherent text segments as separate requests. Use the same
voice and a continuity-aware delivery brief; do not make an independent random voice
decision for every sentence.

The foundation API is documented in `APP-FOUNDATION.md`. The schemas under `schemas/`
define the next version's segment and capability contracts; migration is explicit.

## Planned M2 conversation state machine

The foundation currently uses UUID generation guards and explicit recording/Send/Stop.
The state machine and monotonic generation sequencing below are the M2 design target.

```mermaid
stateDiagram-v2
    [*] --> Ready
    Ready --> Listening: microphone enabled
    Listening --> Finalizing: turn end or push to talk release
    Finalizing --> Responding: transcript accepted
    Responding --> Speaking: first playable audio
    Speaking --> Ready: all output acknowledged
    Responding --> Cancelling: Stop or user speech
    Speaking --> Cancelling: Stop or user speech
    Cancelling --> Listening: stale generation invalidated
    Finalizing --> Ready: empty or rejected transcript
    Responding --> Recovering: backend failure
    Speaking --> Recovering: transport failure
    Recovering --> Ready: clear error and retry available
```

Each session has a monotonically increasing generation ID. Every LLM delta, planned
segment, TTS chunk, pause/event and browser playback acknowledgement carries it.
Starting a new generation immediately invalidates the previous one. Cancellation
is a state transition, not only an HTTP disconnect.

The implementation must independently:

1. Abort the LLM request and stop emitting its remaining content.
2. Remove queued segments and cancel active TTS using the adapter's real mechanism.
3. Drop late audio/events even if a backend cannot acknowledge cancellation quickly.
4. Stop browser audio nodes, empty buffers and cancel scheduled pauses/animations.
5. Record cancellation request, backend stop/timeout and playback stop timings.

Never claim that stopping the speaker immediately proves the GPU has stopped
computing. Server logs/acknowledgement and resource observations are separate evidence.

## Streaming and backpressure

For the first continuous version, start with one active TTS synthesis and at most two
pending coherent segments. Prefer sentence/clause boundaries and a small first segment,
while allowing sufficient context for cadence. Bound both queued characters and queued
audio duration. If the browser falls behind, stop expanding work; do not generate
minutes of audio that will later be discarded.

PCM format negotiation is mandatory. The verified qwentts `/v1/audio/speech` PCM is
signed 16-bit little-endian, 24 kHz, mono. A different endpoint may return float PCM
or a different rate. An HTTP read boundary is not necessarily an audio-frame boundary;
retain partial sample bytes. Playback uses browser AudioContext resampling; actual
device-rate and browser acceptance checks remain pending. Do not assume every output
device runs at 24 kHz.

The foundation uses bounded WebAudio scheduling. M2 should measure an AudioWorklet
ring buffer and transport jitter under CPU load, tab suspension and network loss.
Keep server and browser monotonic clocks separate unless an explicit synchronization
method is used. Export per-stage durations rather than subtracting unrelated clocks.

## LLM response and performance direction

Every runtime LLM role and fallback follows the [uncensored model policy](UNCENSORED-MODELS.md).
Do not add a content moderator or silently rewrite user/model content. Qualify the
actual checkpoint, prompt/template, middleware and execution target; protocol/tool
validation remains distinct from content policy.

The same LLM generates speech and a compact delivery brief. Prompting controls the
intent; application validation controls the protocol. It must not be possible for
the model to turn an instruction field into a filesystem operation or a backend URL.
Constrained output is used only when the real endpoint supports it. Partial structured
output must be incrementally parsed before M2 streaming; do not wait for a whole large
JSON document and then call the result low-latency text streaming.

See `PERFORMANCE-DIRECTION.md` for schema evolution, fallbacks and examples.

## Data architecture

Keep four domains distinct:

| Domain | Storage | Policy |
| --- | --- | --- |
| Code and native runtimes | `/opt/voicechat/releases`, `/opt/voicechat-runtimes` | Immutable/versioned, replaceable, no user recordings |
| Model cache | `/opt/models/voice-chat/{tts,stt}` | Pinned revision/hash, shared, explicit model deletion only |
| User audio assets | `/opt/models/voice-chat/voicechat-assets` | UUID identity, metadata, provenance, Trash/restore, backed up separately |
| Mutable application state | `/var/lib/voicechat` | Sessions/settings/diagnostics; production persistent store planned |

The old preflight `/opt/models/voice-chat/audio` and `/exports` layouts are preserved.
An explicit importer must map their manifests into the new asset registry. Do not
treat every directory under a shared model mount as a VoiceChat asset.

For the mature application, use SQLite with migrations and transactions for metadata,
and immutable media files for large blobs. Store reference usage edges, pin state,
generation/job status, export recipes, hashes and retention state. An update must
declare migration compatibility before allowing a code rollback. Initial code rollback
does not imply future databases are automatically backward compatible.

## Resource scheduling

The historical RX 5700 XT is shared, with no VRAM partition. Start with CPU STT and
one resident TTS worker. Do not place the conversation LLM on that GPU merely because
idle VRAM is available. An 8 GiB budget includes model weights, KV cache, compute
buffers, other processes and driver allocations. GTT capacity is not extra dedicated
VRAM or memory reserved for a particular LXC.

The EPYC host exposes many logical CPUs; the removed preflight CT581 had four cores.
Those are historical values. Record the test VM's actual CPU, memory, affinity/cgroup
limits, and GPU access before selecting threads or build jobs. If recognition becomes a
bottleneck, compare guest allocations and models under representative load. Physical GPU
tests require verified Radeon acceleration; software or CPU fallback is not GPU coverage.
Do not change CPU pinning, host power settings, parent GPU bindings, or Jellyfin
configuration automatically.
