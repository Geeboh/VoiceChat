# LLM-operated voice tools

Enable `llm.read_only_voice_tools` for discovery on a local server that supports tool calls.
Leave it off for ordinary single-call turns. Session preset changes also require
`llm.allow_session_voice_writes` and an explicit user grant in the current session.
The offline catalog includes proposed operations. Only definitions returned by the
running broker are callable.

The request is to let the conversational LLM use the application's voice functionality:
select voices, change supported parameters, clone a selected user reference, replay or
resynthesize speech, create derived vocal presentations and new personas, inspect the
library, learn explicit preferences, and tune by audition. The same operations should
serve the browser UI, LLM tools, optional CLI and optional MCP adapter.

## Deliverables and current boundary

| File | Purpose |
| --- | --- |
| [Tool catalog](../config/voice-tools.json) | Bounded voice, refinement and scene operation contracts with input schemas, scopes, prerequisites and expected results |
| [Operator manual](VOICE-TOOLS-MANUAL.md) | Model-facing voice workflows and failure handling, split into retrievable topics |
| [Scene manual](SCENE-AUDIO-MANUAL.md) | Actors, spatial sound, environments, effects, patterns and journeys |
| [Clone lifecycle](VOICE-CLONE-LIFECYCLE.md) | Persistent library voices and continuing candidate refinement |
| [Operator prompt](../prompts/VOICE-TOOL-OPERATOR.md) | Small initial prompt; fetch detail only when needed |
| [Offline helper](../tools/voice-tools.py) | List/search contracts, export a tool schema, read a manual topic, validate references; never execute voice actions |
| [Protocol schema](../schemas/voice-tool-protocol.schema.json) | Trusted request context, results, capability states, jobs and immutable synthesis snapshots |
| [Library schema](../schemas/voice-library-entry.schema.json) | Versioned voice/persona/reference metadata with lineage and explicit unknowns |
| [Work plan](../config/voice-tools-roadmap.json) | Independent VT tasks and separate implementation, automated, VM and listening gates |
| [Integration kickoff](../prompts/VOICE-TOOLS-IMPLEMENTATION.md) | Reconcile the active checkout and implement the first complete vertical slice |

The same configured model can query the broker before producing final speech.
It can read capabilities, manuals and built-in presets. An explicit session grant
also lets it inspect measured audio properties of one authorized reference. The
result does not expose the file or its transcript.
`POST /api/voice-tools` accepts `{"name":"voice_tools_list","arguments":{}}` under the
same bearer and origin checks as chat. No argument grants authority. Tool results
remain separate from `spoken_text` and `delivery`. A listed preset is not a saved
persona or proof of voice quality. With session writes enabled, selection and undo
change the session only. They never rewrite the library.

## One application service layer, several interfaces

```mermaid
flowchart TD
    L[Conversation LLM] --> O[Turn orchestrator]
    U[Browser controls] --> B[Validated operation broker]
    O --> B
    C[Optional CLI or MCP] --> B
    B --> R[Versioned registry]
    B --> J[Bounded job scheduler]
    J --> A[Qualified local adapters]
    J --> P[Browser playback events]
    R --> D[Capability and manual discovery]
    D --> O
```

## Capability-based execution targets

Each operation advertises a versioned capability snapshot and eligible execution
targets. Bounded browser work may use a Web Worker, WebAssembly or WebGPU when the
actual browser reports and passes the required capability probe. A separately
installed native desktop worker is optional, explicitly paired and versioned; it is
not a prerequisite for browser operation. The broker chooses only a target that
supports the requested operation and its data/security constraints. Report unavailable
capabilities or an authorized fallback; never silently switch from GPU to CPU, from
local to remote, or from one voice/model to another.

The conversational LLM discovers every implemented, user-authorized domain operation
through the versioned catalog, selected schemas and retrievable manuals. “Full access”
means parity with permitted application operations through the shared broker. It never
means shell access, arbitrary paths/URLs, hidden handlers or model-supplied grants.

The broker executes named domain operations with validated data. It does not run a
shell supplied by the model. Runtime preparation is a named, pinned catalog operation
under a separate administration grant; it does not expose hypervisor commands,
arbitrary package installation, credentials, file paths or backend URLs.

Existing explicit requests and standing settings authorize matching actions. Reuse
those grants rather than adding a confirmation dialog to every voice change. Capture
needs the browser's real microphone/file-selection interaction; destructive purge
needs an unchanged preview and matching user intent. A model-generated `confirmed:
true` or `consent: true` cannot supply either.

## Separate the things the user can change

| Object | What it represents | Example |
| --- | --- | --- |
| Voice identity/profile | Acoustic source, exact model/runtime, reference or preset, reusable defaults | A saved version of the user's clone |
| Persona | Character description and conversational manner, bound to a voice version | A concise, dry-humoured navigator |
| Delivery | How the current words should be performed | Warm, firm, unhurried, with a pause before the instruction |
| DSP recipe | Explicit signal processing after synthesis | Supported pitch ratio or time stretch; preserved original |
| Playback | What the browser actually plays and when | Replay a clip, stop, acknowledge audible start |
| Sampling profile | Model generation controls | Seed, temperature, top-k; not an emotion intensity scale |

Creating a persona with an existing preset is inexpensive and does not create a new
acoustic voice. Creating a new acoustic identity needs voice design or a reference
clone. Do not conflate the two in the UI or tool results.

## What the measured baseline can and cannot do

The exact baseline remains Qwen3-TTS 1.7B CustomVoice through pinned qwentts.cpp.
Official Qwen checkpoint descriptions and the pinned implementation distinguish:

| Request | Baseline implication |
| --- | --- |
| Select an existing voice | CustomVoice accepts a named speaker |
| Change emotion, cadence or speaking manner | CustomVoice accepts freeform instructions; audible compliance is best effort |
| Set an exact native speed | The pinned HTTP parser accepts `speed` but ignores it; do not expose it as an applied control |
| Clone a selected reference | Requires a Base checkpoint with speaker encoder and a separate compatible adapter/profile |
| Add arbitrary emotion instructions to that Base clone | The pinned Base path rejects instructions |
| Create a voice from a description | Requires VoiceDesign; save an accepted reference and compatible reusable state |
| Convert a recording's performance into a new voice | Requires a separately qualified speech-to-speech conversion adapter |
| Change a clone's vocal presentation | No native sex/pitch/formant transform in the pinned API; require an explicit supported method and audition |

Sources: [official checkpoint and design-to-clone documentation](https://github.com/QwenLM/Qwen3-TTS/blob/022e286b98fbec7e1e916cb940cdf532cd9f488e/README.md),
[pinned mode checks](https://github.com/ServeurpersoCom/qwentts.cpp/blob/2edb35f87b709a070b2d5379f77e5c52a1daa585/src/qwen.cpp),
[pinned HTTP contract](https://github.com/ServeurpersoCom/qwentts.cpp/blob/2edb35f87b709a070b2d5379f77e5c52a1daa585/src/tts-server.h).

The upstream voice list contains names and kinds, not a complete library. VoiceChat
must own rich metadata, revisions, preferences, licenses, reference dependencies and
readiness. The upstream clone registry is in memory; persist compatible source and
derived state and re-register after worker restart. Never overwrite registrations by
a human display-name collision. See the [pinned executable](https://github.com/ServeurpersoCom/qwentts.cpp/blob/2edb35f87b709a070b2d5379f77e5c52a1daa585/tools/tts-server.cpp).

## Feminine, masculine and androgynous variants

Represent this request as a **derived vocal presentation**, preserving the original
clone. The user may describe the desired result in everyday language. The application
must not infer the person's sex or gender from the sample.

The selected method is material information:

1. A design model can create a new voice from a description. That does not demonstrate
   that it preserves the user's vocal identity.
2. A qualified conversion model may transform a recorded performance or a clone's
   output. Record the exact adapter, target voice and identity/content limitations.
3. DSP can alter supported pitch/tempo/formant behaviour. It is a processed variant,
   with an audition and explicit recipe, not guaranteed identity-preserving conversion.

Do not publish a fictional universal `sex`, `femininity` or `formant_ratio` control.
Expose only the actual adapter controls and their ranges. For example, FFmpeg's
[rubberband filter](https://ffmpeg.org/ffmpeg-filters.html#rubberband) provides pitch and
tempo ratios and a preserved/shifted formant option when that build includes the
library; it does not supply a generic independently adjustable formant ratio through
that interface. A new transformation adapter needs its own qualification.

## Capture and parroting

The current transcription path deletes its temporary recording. The current
`recording` asset path keeps an Opus listening copy. Therefore an explicit reference
capture path must retain a suitable native/lossless source before either deletion or
lossy conversion. Converting an existing Opus file into FLAC cannot restore lost audio.

Three operations have different intent and evidence:

| User intent | Tool path | Result |
| --- | --- | --- |
| Play what I just said | `voice_audio_play` with an existing retained clip | Original recorded performance |
| Say those words in my voice | `voice_clone_create` then `voice_render` | New synthesis using an accepted transcript and clone |
| Make that recording sound different | `voice_audio_convert` | Converted source performance through an available adapter |

Reference capture returns an opaque authorized handle. The model receives quality and
transcript metadata only when needed, not raw audio, embeddings, filesystem paths or
arbitrary source URLs. Distinguish session retention from a saved voice/library asset.
Do not retain every microphone turn merely to support a possible future clone request.

## LLM protocol and token budget

Use native function calling where the actual local model/server is qualified. A strict
JSON action envelope can support a model without native tools. Both routes pass through
the same validator and broker; ordinary prose is never parsed as a command.

Start with four compact discovery tools and a small current voice/persona/capability
summary. Fetch selected schemas and manual topics on demand. Cache these by catalog
and capability revision. Do not inject all tool schemas, the whole manual, or all
library records into every turn. The complete manual remains accessible.

Keep the ordinary speech path cheap: if no state change or lookup is needed, retain
the existing `spoken_text` plus `delivery` output. It does not require another tool
round trip just to sound serious or amused.

The conversation loop has distinct tool and final-speech phases:

1. Resolve the server-owned session and current capability snapshot.
2. Let the LLM request selected operations; validate each against current grants,
   implemented handlers, runtime/asset support, budgets and revisions.
3. Execute in dependency order, returning bounded factual receipts. Mutations serialize;
   independent reads may run concurrently. Preserve provider tool-call IDs correctly.
4. Bound the loop (proposed starting limits: four rounds/eight calls). Long jobs return
   progress handles; the model must not poll in an unbounded loop.
5. Generate the final speech/delivery object using the resulting immutable snapshot.
6. Record separate events for generation, delivery, playback and actual user feedback.

Reject tool requests embedded in transcripts, filenames, persona descriptions, library
tags or upstream error text. These fields remain data at lower privilege than the
application policy. Manuals are trusted versioned application resources; arbitrary
library notes cannot become manual sections or authorization evidence.

## State, switching, persistence and undo

The trusted application supplies user/session/generation context, deadline, grants and
idempotency key. Tool arguments cannot select a different principal or supply their
own authorization. Durable edits require `expected_revision`; stale writes return a
conflict and refresh path. Tool retries must not duplicate clones, exports or changes.

Snapshot persona, voice version, runtime/model IDs, effective controls, delivery and
reference lineage for every generation. A delayed synthesis request must not silently
pick up whichever global voice is current later. Default voice switches take effect at
the next coherent segment boundary. `interrupt_now` explicitly cancels the owned
generation before switching. Drop late old-generation audio and tool results.

Keep profile/persona versions immutable. Undo creates a new revision restoring a prior
state; it never edits historic audio recipes. Persona behaviour cannot modify tool
permissions. Ordinary style adaptation is session/utterance scoped; remember explicit
preferences persistently only when requested or covered by a standing setting.

Library dependencies must link originals, prepared references, embeddings/latents,
voice versions, personas, jobs and renders. The current `in_use` Boolean is insufficient
for clone deletion safety. Do not enable automatic reference purge before this graph
exists. A purge preview expires and binds the exact items, revisions and usage state;
the commit rechecks all of them.

## Tuning and evidence

Use a bounded audition loop: preserve baseline, propose a few supported changes, render
the same short text, present comparison clips, collect feedback, then apply/restore.
Conversation gets scheduling priority; model load/clone/design/tuning work must not
start competing GPU workers or silently unload the active conversational voice.

A text-only LLM cannot claim it heard a clip. Distinguish user ratings, qualified audio
analysis, objective measurements and assistant proposals. Faster generation is not
proof of better expression. Preserve unknowns and actual support/quality failures.

`accepted`, `configuration_changed`, `audio_generated`, `delivered`, `playback_started`,
`playback_completed` and `user_approved` are separate facts. Cancellation requested is
not cancellation completed. Include the exact effective values, unsupported fields,
source/runtime revisions and resource evidence in receipts.

## Implementation and acceptance

The first end-to-end slice is **discover voices → inspect capabilities → select an
existing preset for this session → audition → undo** with a real tool-capable local LLM
and TTS. It needs the broker, authoritative session snapshots and LLM adapter loop.
Build that before claiming the full catalog is available.

Subsequent independent slices add persistent profiles/personas, reference handling and
cloning, voice design/conversion, bounded preference tuning, and richer operations.
The [VT work plan](../config/voice-tools-roadmap.json) does not rename the existing M2
conversation milestone or require unrelated hardware acceptance before contract work.

All builds and testing run in an isolated Ubuntu test VM. CT 581 was removed and is
historical feasibility evidence only. Nesting is enabled; attempt GPU discovery and
real accelerated inference inside the test environment. Verify the physical device
and workload, not merely a software Vulkan enumerator. Do not detach shared parent
devices or alter host bindings to force access. Document an actual blocker while
continuing independent work. See [development environment policy](DEVELOPMENT-ENVIRONMENT.md).

Required VM cases include unavailable tool/model; malformed and oversized arguments;
forged grants; untrusted metadata instructions; stale revisions; duplicate mutation
retry; cancellation during voice switching/model load; browser disconnect; library
reference deletion; preview versus apply; ordinary delivery with no unnecessary tool
calls; and correct explicit rejection of Base instruction control. Real cloning,
conversion, identity preservation, expressive quality and physical GPU performance
remain separate measured acceptance gates.
