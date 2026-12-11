# Interactive audio scenes and complete creative control

Status: **design and tool contracts**. Scene rendering, effects, scenario orchestration,
and tone generators are not implemented by the current browser foundation. The tool
catalog and manuals describe the target; only qualified implemented operations may be
advertised as executable.

The user wants the conversational LLM to operate voices, characters, positions, rooms,
weather, effects and timed experiences as one coherent system. VoiceChat therefore
needs an audio-scene layer alongside its voice registry and conversation orchestrator.

Read the [scene operator manual](SCENE-AUDIO-MANUAL.md),
[composable preset catalog](SCENE-AUDIO-PRESETS.md),
[tool contracts](../config/voice-tools.json), and
[scene schema](../schemas/audio-scene.schema.json).

## Reusable user voices and vocal presentation

A saved user clone is a first-class library voice. It can be the assistant's usual
voice, a voice used by a new persona, one or more scene actors, or a source for arbitrary
standalone dialogue. It is not restricted to repeating the user's words. Store allowed
uses and contextual selection preferences so already authorized reuse needs no new
permission prompt for each line.

Keep the source clone intact. Younger-/older-sounding, feminine/masculine/androgynous,
robotic, creature-like and other presentations are versioned derivatives or effects
over a selected voice. Requested vocal age is a sound-design target, not an estimate
of the person's actual age. Do not present pitch alone as a reliable age or identity
transformation. Native TTS conditioning, voice conversion and DSP remain distinct.

## Typed nonverbal vocal events

Nonverbal performance is a typed event, not spoken dialogue or a growing delivery-style
enum. The event identifies a bounded category such as cough, sigh, laughter, sneeze,
groan or yell, plus the selected voice version, context, delivery intent and exact
rendering capability. A voice-specific vocal palette declares which event types it
supports and whether each uses generative synthesis or a licensed, cached asset.
Receipts preserve source/model/runtime or asset provenance, cache status and playback
acknowledgements. Unsupported events stay unavailable; ordinary speech is never
silently substituted. Events use the same generation cancellation, queue limits,
headroom, privacy and Stop rules as other audio.
The [clone lifecycle](VOICE-CLONE-LIFECYCLE.md) covers reference banks, ongoing
refinement, candidate evaluation and rollback.

## Multi-persona conversations and scenarios

A scene contains actors. Each actor has:

- a stable ID, display name, role and persona revision;
- an immutable voice/profile version and permitted reference lineage;
- delivery defaults and a separate effect chain;
- a position, orientation, directivity and routing mode;
- a knowledge scope, dialogue lane and allowed audience;
- generation/queue state, priority and timing evidence.

Support interactive scenarios, bounded autonomous actor conversations, and scripted
productions. A director maintains the world state and turn rules. Actor generation
uses the same local LLM when suitable; separate model instances are optional. Give
each actor only its permitted world/interaction context. Do not accidentally turn
private character knowledge into a public line or give character text tool authority.

The real user retains agency. Do not invent their replies or decisions unless the
user explicitly asks for a simulated participant. Label the transcript by conversational
role even when an actor uses the user's acoustic clone. The assistant does not become
the user merely because it sounds like them.

Each autonomous run has a turn, duration and compute budget. It yields when exhausted,
when the user interrupts, or when the scenario reaches an interaction point. Several
background conversations can occupy separate lanes with explicit overlap and mixing
rules; they must not become an unbounded multi-agent token loop.

## Generation and rendering are separate

```mermaid
flowchart TD
    D[Scenario director] --> A[Actor dialogue jobs]
    A --> T[Scheduled local TTS]
    T --> S[Dry speech sources]
    S --> F[Per-actor effects]
    F --> P[Spatial direct paths]
    F --> R[Environment sends]
    W[Weather and Foley] --> P
    P --> M[Scene mixer]
    R --> M
    B[Ear-separated tone bus] --> M
    M --> O[Bounded output and metering]
```

One resident TTS worker can synthesize actors sequentially ahead of playback. Already
generated lines may overlap in the renderer without concurrent model inference.
Interactive overlapping dialogue still needs a measured look-ahead budget and an
underrun policy. Do not promise live ensemble performance from one short TTS benchmark.

Ordinary conversation has priority over clone extraction, model loading, refinement,
design experiments and long renders. Loading a different checkpoint must be scheduled
without competing port owners or silently discarding the active conversational voice.

Keep TTS output dry and retain its exact sample rate/format. Resample into the scene
rate deliberately, then align effects and stems using measured processing latency.
Offline production can use a larger latency/resource budget than live conversation.

## Spatial positioning and output modes

The complete interface covers position, orientation, source directionality, listener
pose, motion paths, distance models, dry/reverberant balance, occlusion, openings
between zones, and output routing. A renderer must declare which parts it supports.

Canonical coordinates are metres: **+X right, +Y up, +Z back, forward -Z**. A source
can be world-fixed or listener-relative. A friendly polar input uses 0° in front,
positive azimuth to the right, positive elevation upward and distance in metres.
The listener's own position is world-relative. Quaternions must be normalized.

| Feature | First practical path | Qualification boundary |
| --- | --- | --- |
| Headphone spatial positioning | Web Audio HRTF panning | Generic HRTF; listening varies across people/headphones |
| Ordinary stereo placement | Equal-power pan | Clearly identify it as panning rather than HRTF |
| Head-relative inner narration | Dry, close, centred or deliberately ear-specific route | Perceived in-head location is not guaranteed |
| World-fixed source with moving head | Actual listener pose updates from an available tracker | Do not label scripted orientation as sensor measurements |
| Custom HRTF/BRIR | Qualified custom worklet/WASM/native renderer and dataset | Browser PannerNode does not expose arbitrary HRTF replacement |
| Multichannel speakers/ambisonics | Separately qualified renderer/output profile | No silent stereo substitution while claiming multichannel |
| Distance and directivity | Declared attenuation and cone models, optional filtering | Gain attenuation alone is not a complete acoustic simulation |
| Doppler | Explicit supported pitch/resampling/delay model | Current PannerNode has no native Doppler control |
| Walls, doors and shelter | Declared filter/gain/zone-send approximation or real solver | Do not claim geometry-aware physics from a panner and IR |

See the [W3C Web Audio specification](https://www.w3.org/TR/webaudio/) and
[PannerNode documentation](https://developer.mozilla.org/en-US/docs/Web/API/PannerNode).

Use mono dry speech for an ordinary point source. Stereo ambience, true-stereo IRs,
ambisonic material and already-binaural recordings need layout-aware handling. Do not
automatically HRTF-process a binaural recording for a second time. A centimetre-scale
coordinate does not establish accurate near-field rendering with a far-field HRTF.

Spatial tools author trajectories and automation once; the audio engine executes them
against its clock. Do not drive motion through repeated LLM calls for every frame.

## Rooms, acoustic materials and online libraries

Measured impulse responses can reproduce aspects of a recorded space's reverberation.
Synthetic reverbs provide adjustable artistic spaces. A geometry-aware solver is a
third capability and must be implemented/qualified separately.

Required environment controls include supported dry/wet level, predelay, early/late
balance, decay/damping, width, source send, source/listener routing and crossfade time.
An imported IR's physical capture is fixed: changing a generic room-size knob is not
automatically a new physically measured response. Identify the transformation method.

Store asset origin, exact hash, sample rate, channel convention, normalization, capture
geometry where known, license, attribution and redistribution status. The LLM selects
catalog IDs; an approved import service resolves the actual bytes. Do not expose
arbitrary download URLs, executable plugins, archives without validation or shell
filters as model arguments.

Candidate sources:

- [OpenAIR at the University of York](https://www.york.ac.uk/physics-engineering-technology/research/communication-technologies/projects/open-acoustic-impulse-response-library/): measured spaces; inspect each dataset's license and channels.
- [Freesound](https://freesound.org/help/faq/): ambience and Foley; per-asset CC0, attribution or non-commercial restrictions differ.
- [SOFA datasets](https://www.sofacoustics.org/mediawiki/index.php/Files): spatial-response data; parse the actual convention and license before use.
- [EchoThief](https://www.echothief.com/): distinctive space recordings; qualify the selected asset's terms rather than assuming free redistribution.
- Procedural local generators: useful offline sources for wind/noise/tone/rain textures, labeled as synthetic approximations with deterministic seeds.

Crossfade environment nodes rather than abruptly replacing an IR. Include temporary
double-convolver cost in the resource budget. Calibrate gain to prevent an imported
response causing a large unexpected level jump. Preserve fading tails unless the user
requests immediate Stop. See [ConvolverNode](https://developer.mozilla.org/en-US/docs/Web/API/ConvolverNode).

## Atmosphere and effect recipes

Atmosphere is layered and independently adjustable. Wind can have intensity, gusts,
direction, spectral texture and shelter exposure. Rain can vary in density, drop size,
surface, direction and interior/exterior mix. Thunder has distance, density, intensity,
spatial placement and bounded timing. These controls are recipe parameters, not claims
of a validated meteorological simulation.

Examples combine multiple modules:

- **Blanket fort:** close/dry dialogue, damped high frequencies, low room reflection,
  reduced outside sound and optional cloth movement. Do not merely lower every bus.
- **Outside a club:** dialogue stays intelligible while low-frequency music passes
  through a closed portal; opening the door changes filtering, level and room sends.
- **Underwater:** supported spectral/resonant processing, a wet environment and optional
  bubbles or hydrophone texture. Artistic and physically modelled paths are distinct.
- **Robot/AI:** optional vocoder/ring modulation, formant-preserving pitch treatment,
  restricted prosody or processed doubles. Preserve a dry reference for comparison.
- **Alien/monster:** bounded layers, resonance, modulation, pitch and size cues, using
  qualified modules. A preset is not permission for uncontrolled feedback or clipping.

The [preset catalog](SCENE-AUDIO-PRESETS.md) adds many room, weather, effect and special
experiences. It is a set of composable starting recipes, not an exhaustive style enum.
The LLM can make new combinations of supported modules and parameters.

## Inner narration, binaural patterns and experience labels

An inner-narration preset can use a dry listener-relative centre image, minimal room
send and restrained stereo treatment. An externalized voice uses an appropriate
spatial/environment route. Actual perception varies; tool receipts report rendering,
not an assertion that a voice was literally placed in someone's head.

Binaural beat generation is distinct from HRTF spatial rendering. For example, an
oscillator at 200 Hz in the left ear and 208 Hz in the right ear has an 8 Hz frequency
difference. Keep the intended ear-separated tone bus separate from ordinary HRTF,
crossfeed, room sends and stereo effects that would change that signal relationship.
Headphone routing must be explicit. Monaural beating and amplitude pulses are different
generator types with different channel semantics.

Alpha/theta/delta and names such as focus, calm, dream or journey are preset labels and
sound parameters. They are not observed brain states or guaranteed outcomes. The
[systematic review of binaural-beat entrainment evidence](https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0286023)
reports inconsistent findings. The application should show exact generated frequencies,
routing, duration and gain while leaving subjective experience to user feedback.

All pattern parameters ramp smoothly. Use bounded digital gain/headroom and metering,
but do not claim that a digital limiter measures physical ear-level sound pressure.
The user retains physical volume and immediate Stop. There is no need for an extra
approval prompt for every already authorized creative adjustment.

## States, journeys, loops and interaction

A **state** is a named scene configuration. A **journey** is a timeline of transitions,
dialogue, motion and events, optionally branching at user choices. A **loop** is a
repeatable interval with explicit ownership, repeat/stop policy, crossfade and budget.

Support bookmarks, restart, pause, resume and seek. A seek reconstructs scene/loop
state and invalidates stale audio/jobs; it does not replay every old action as a side
effect. Repeated ambience can use deterministic seeded variation to reduce obvious
repetition. Store one authoritative audio clock and align speech, Foley and trajectories.

Until-stopped loops are allowed only with the user's applicable standing/requested
scope and an enforced maximum runtime. Session closure, disconnection policy and
global Stop have defined behaviour. Prevent orphaned oscillators, tails and generation
jobs from continuing after the application says it stopped.

The LLM produces declarative events, not executable scripts. Limit graph nodes,
effects, actors, active convolvers, queued audio, event count, look-ahead and job time.
Validate the graph before atomically publishing a candidate; failed publication keeps
the previous known-good scene available.

## Mixing, interruption and exports

Keep dialogue, ambience, Foley/effects, environment returns and tone generators on
separate buses. Provide speech-priority ducking, explicit headroom, smooth gain changes,
metering and source/channel-layout validation. Never change OS/headphone hardware
volume through a conversational tool.

Stopping one actor need not stop rain. Stopping the scene cancels actor jobs, scheduled
sources, weather, tones, motion and loops. Emergency all-audio Stop also catches previews
outside the scene and discards late output. Record worker and browser acknowledgements
separately; a command receipt is not proof that the speaker or GPU stopped.

Save dry sources and editable recipes when requested. Export a final Opus listening
mix, FLAC master, optional WAV, and a pack containing selected stems, scene graph,
timeline, asset hashes, exact voice/renderer revisions and required attribution.
Baked stereo alone cannot reconstruct the positions and effects later.

## Implementation order and acceptance

Implement a limited real slice first: two existing preset voices, one environment,
one adjustable ambience layer, HRTF versus dry route, one motion path, ducking and
scene Stop. Then add actors/scenarios, effect modules, tone patterns, journeys and
offline stems. Keep unavailable modules out of live discovery.

All builds/tests run in the [test VM](DEVELOPMENT-ENVIRONMENT.md). Verify actual
accelerated inference if the Radeon is exposed; do not claim nesting alone proves it.
Separate source/fixture checks, real backend execution, browser timing and listening.

Tests include sample-rate/channel mismatches, mono compatibility, swapped channels,
reverb gain/tails, graph cycles, peak/headroom, timeline seeking, duplicate start,
loop stop, stale actor audio, voice changes during playback, licensed-asset import,
heavy-effect underruns, model contention, persistent clone reuse and scenario knowledge
boundaries. Perceptual externalization, vocal age/identity and atmosphere quality need
real listening evidence, not successful JSON generation.
