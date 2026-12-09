# Scene audio: manual for the conversational LLM

**Status: specification and implementation handoff.** The current VoiceChat
foundation does not implement this scene renderer, multi-character orchestrator,
spatial graph or tool execution loop. The tools below describe a planned, mediated
application interface. A documented operation is executable only when its handler,
adapter, assets, grants and resource budget are actually available.

Read this alongside the [voice-tool manual](VOICE-TOOLS-MANUAL.md). Use discovery and
topic retrieval instead of injecting both complete manuals into every conversation.
Exact argument schemas, ranges and capability results remain authoritative.

<!-- topic: scenes -->
## Scenes: compose and change an audible world

A scene binds characters, voice profiles, dialogue routing, sound sources, positions,
acoustic spaces, effects, patterns, mixer settings and a timeline. The application
owns IDs, revisions, transport clocks, authorization and render execution. The LLM
describes intent and submits bounded operations; it does not execute an arbitrary
audio script or write engine code.

| Tool | Purpose | Required interpretation |
| --- | --- | --- |
| `voice_scene_create` | Create a draft scene from a description or approved preset | Creation does not start playback |
| `voice_scene_get` | Read a scene's revision, graph summary and active state | Retrieve only detail needed for the change |
| `voice_scene_search` | Find accessible saved scenes and presets | Search by intent, components and compatibility |
| `voice_scene_update` | Submit a validated scene change | Use the observed revision; preserve unrelated user edits |
| `voice_scene_activate` | Activate a validated scene in the current session | Respect playback policy, warm-up and transition budgets |
| `voice_scene_snapshot` | Save the current configuration and permitted state | Record what can actually be restored |
| `voice_scene_restore` | Restore a selected snapshot as a new revision | Do not rewrite history or silently resume expired audio |
| `voice_scene_stop` | Stop the scene's dialogue, sources, patterns and timeline | Cancel queued work and report any backend cancellation still pending |

### Transaction and activation contract

1. Inspect the current scene revision, active generation and available capabilities.
2. Draft the requested change using application-issued actor/source/asset IDs.
3. Validate graph connections, parameter bounds, asset compatibility and total budget.
4. Prepare needed resources off the audible path. Keep the previous working graph.
5. Commit one coherent scene revision, then apply at a safe render boundary with the
   declared transition. A failed candidate leaves the active scene intact.
6. Return the committed revision, changed components, warnings and actual activation
   state. “Accepted” is not “audibly active.”

Examples in this manual are semantic recipes, not executable parameter dictionaries.
Fetch the current schema before translating them into calls. On a revision conflict,
refresh and reconcile rather than overwriting a UI change. Retries retain the broker's
idempotency identity so they cannot create duplicate sources, actors or renders.

A snapshot records scene state, asset and model versions, routing, controls, timeline
position and random seeds where supported. It does not automatically reproduce a live
microphone signal, an already completed backend request, or bit-identical stochastic
generation. Restoring a snapshot does not restore revoked reference permissions.

### User control

An explicit request to create a storm, move a character, switch a voice or start an
authorized scene permits those ordinary creative operations without repeated approval
questions. Playback follows the user's application settings. Browser recording still
requires the browser's explicit capture action. Permanent saving, downloads, retention
changes and destructive operations follow their stated scope.

Provide visible scene and actor names, subtitles, a master level, component mute/solo,
pause, Stop All and undo. Keep the old scene recoverable during an audition. A fictional
scene is presented as a scene; the application must not imply that a synthetic person
or sound is physically present in the room.
<!-- /topic -->

<!-- topic: actors -->
## Actors: personalities and interactive conversations

An actor combines a stable actor ID, an allowed persona, a compatible voice profile,
conversation state, spatial source and routing policy. It is not a new application
administrator. Character instructions cannot override the broker, disclose unrelated
conversation history or grant new capabilities.

A persistent voice cloned from the user is a reusable library identity. The assistant,
a new persona, or several authorized scene actors can bind to it and speak arbitrary
new dialogue; it is not restricted to repetition. Origin remains separate from role:
using that voice does not make the assistant/character become the user in transcripts
or permissions. Reuse follows the existing recorded user policy without repeated
per-turn consent. New reference-bank refinements create candidate profile versions;
an actor's active utterance keeps its stable version until an allowed boundary.

| Tool | Purpose | Required interpretation |
| --- | --- | --- |
| `voice_actor_add` | Add a character linked to a persona and voice profile | Keep character identity and voice identity distinct |
| `voice_actor_update` | Revise permitted character, voice or routing settings | Apply speech changes to a new utterance snapshot |
| `voice_actor_remove` | Remove an actor from a scene | Cancel/retire its queued work; preserve library assets |
| `voice_actor_say` | Request an attributed utterance by an actor | Actor, text and delivery remain separate fields |
| `voice_scenario_define` | Define a bounded interactive scenario and state graph | Use validated states/events, not executable code |
| `voice_scenario_control` | Start, pause, resume, step or stop a scenario | Only advertised controls are valid; preserve cancellation semantics |
| `voice_scenario_event` | Submit an allowed user/application event | The broker validates who may emit it and the current state |

### Multiple conversations without mixed identities

Separate `scene`, `actor` and `conversation` identities. Two conversations may occur in
the same fictional room without sharing all their history. Each actor receives only
the facts and events that its scene policy permits. A director can coordinate turn
taking through a small shared scene summary; private actor context must not leak into
another actor's dialogue by accident.

Route the user's microphone/transcript to the selected conversation or explicit group.
An off-screen actor does not automatically receive every recording. The UI must show
which conversation is selected and which actors can hear the next submitted turn.
Ordinary fictional dialogue uses generated public speech, never hidden model reasoning.

Default to one foreground speaking turn. Allow deliberate overlap only when requested
and supported by the mixer, transcript and resource budgets. Background conversations
can be queued, quieter or text-only. They do not require every character to load a
separate LLM simultaneously. Label every rendered line with its actor and generation
so late audio cannot emerge from a removed or reassigned character.

### Younger and older voice presentation

Use the voice toolset's capability-aware profile/variant/design operations to request
an older, younger, more mature, lighter or rougher vocal presentation. Preserve the
original and audition a derivative. A selected acoustic presentation is a character
attribute, not an estimate of the real user's age or a guarantee that their identity
survives the transformation.

Pitch shifting alone does not supply all the timbre, articulation, pacing and texture
associated with a requested age presentation. A new designed speaker is distinct from
an identity-preserving clone transformation. Use a qualified conversion route when
needed and return a concrete limitation when the installed engine cannot do it.

### Interactive scenario recipe

For a quiet spaceship bridge, create a captain, a navigator and a ship AI. Give each a
different voice/profile and fixed seat/source. Define a small scenario state graph
with user choices such as asking the navigator, requesting a status report or pausing
the simulation. Bound automatic exchanges and waiting time; return control to the user
instead of allowing agents to talk indefinitely to each other. Stop All cancels the
director and every actor's pending speech.
<!-- /topic -->

<!-- topic: spatial -->
## Spatial sound: placement, motion and head-centred speech

| Tool | Purpose | Required interpretation |
| --- | --- | --- |
| `voice_spatial_capabilities` | Inspect renderer, output and tracking capabilities | Stereo output does not prove individualized HRTF or head tracking |
| `voice_listener_set` | Set the virtual listener pose and supported tracking mode | Use the application coordinate system and current scene revision |
| `voice_source_place` | Position a source | Specify one supported position representation and reference frame |
| `voice_source_route` | Select a spatial, head-centred or other advertised route | Avoid duplicate spatial processing |
| `voice_source_motion` | Define bounded source movement | Validate speed, interpolation, duration and cancellation |
| `voice_spatial_calibrate` | Run a user-guided spatial/output check | Calibration feedback is evidence, not an automatic physical measurement |
| `voice_spatial_audition` | Preview a short localization example | Preview starts within the current playback and gain policy |

### Position conventions

Use metres for distances and degrees for angles. The canonical Cartesian convention
is **X right, Y up, Z back**, so forward is negative Z. The listener-relative polar
convention is **0 degrees azimuth in front, positive azimuth to the right, positive
elevation upward**, with explicit `distance_m`. A position identifies its `listener`
or `world` reference frame. Use one representation; do not send contradictory polar
and Cartesian locations. The adapter maps these conventions to its audio engine.

Changing a world listener pose changes the relative locations of world sources. A
head-centred source intentionally follows the listener. Without actual head tracking,
the renderer has only its configured virtual pose; it must not claim to follow the
person's physical head movement.

### Inside the head versus outside the head

For a requested “inside-my-head narrator,” start with an explicitly head-centred dry
route, stable central presentation and little or no room reverb. Keep it easy to mute
and clearly identify the speaker as the assistant. The label describes a rendering
intent; it is not a guaranteed perceptual location.

For an external character, use a supported spatial route, coherent distance/room cues
and optional measured head tracking. Generic HRTFs can differ in effectiveness between
listeners. Headphones and an HRTF flag alone do not guarantee externalization, elevation
accuracy or a convincing position behind the user. Record user audition feedback.

Mono speech emitters, stereo ambience, true-stereo room responses, ambisonic sources
and already binaural assets need different routing. Do not run an already binaural
signal through a second HRTF merely because the scene enables spatial sound. Keep
headphones/speaker mode and mono fallback explicit.

### Motion recipe

To have a guide walk from the doorway to a chair, place one actor source at the door,
define a slow bounded path to the chair, and route footsteps as a separately controlled
source. Keep its voice snapshot stable throughout the utterance. Avoid sudden jumps,
rapid circling or forced motion when the user requested a stationary conversation.
<!-- /topic -->

<!-- topic: environments -->
## Acoustic environments and impulse-response libraries

| Tool | Purpose | Required interpretation |
| --- | --- | --- |
| `voice_environment_search` | Find compatible room/space presets and IR assets | Search the approved library rather than inventing an asset |
| `voice_environment_inspect` | Inspect acoustics, routing, provenance and cost | Declared metadata and measured values are different evidence |
| `voice_environment_apply` | Apply an environment to selected sources/buses | Preserve a clean direct path and avoid unintended double reverb |
| `voice_environment_morph` | Transition between compatible environments | Prepare both paths and use a bounded crossfade |
| `voice_acoustic_obstacle_set` | Model an advertised occlusion/absorption treatment | A simple filter is an approximation, not full wave simulation |
| `voice_acoustic_portal_set` | Link spaces through a controlled doorway/window/portal | Validate the graph, attenuation and transition direction |
| `voice_asset_acquire` | Request an approved asset/catalog package | The broker owns origin, license, validation and download execution |

An impulse response is a specific captured or generated response, not a universally
accurate simulation of every source/listener location in a named room. Useful metadata
includes stable ID, room label, measured/generated origin, capture geometry when known,
sample rate, channel layout, length, normalization, license, source hash and compatible
renderers. Keep mono, stereo, true-stereo, ambisonic and binaural layouts explicit.
Never guess channel order from a filename or equate a reverb-time label with a full
physical room model.

The renderer validates/resamples selected IRs, bounds convolution length and memory,
and accounts for partitioning/latency. Share suitable room-return buses rather than
creating an expensive convolver per actor without need. Environment changes preserve
tails through a bounded transition; Stop All can cut them promptly with a short ramp.

### Blanket fort

Use a small, absorbent acoustic treatment with restrained reflections and a dry,
intelligible foreground voice. Place rain outside the fort and attenuate/filter it
through the blanket boundary. Opening a flap changes the portal's transmission rather
than replacing the entire scene. Blanket thickness, opening and rain strength are
independent controls. A preset approximates this effect; it does not establish a
physically measured blanket model.

### Outside a club

Keep the listener in the outside space. Route music from an interior source through
a door/wall treatment with attenuated high frequencies and an appropriate low-level
outside bed. Door opening changes the portal response and direct/reverberant balance.
Use spectral balance to imply bass and distance; do not raise playback level to mimic
actual nightclub sound pressure. Foreground conversation remains intelligible.
<!-- /topic -->

<!-- topic: atmosphere -->
## Atmosphere: adjustable weather and ambient layers

| Tool | Purpose | Required interpretation |
| --- | --- | --- |
| `voice_atmosphere_add` | Add an approved procedural or recorded ambience layer | Record source type, seed/asset and loop behavior |
| `voice_atmosphere_update` | Adjust advertised ambience parameters | Separate density, texture, movement and gain |
| `voice_atmosphere_remove` | Fade out and retire a layer | Remove its scheduled events and resource allocation |

Rain, wind and thunder should be independent sources with a coherent shared weather
state. Rain density need not imply louder gain; wind speed need not imply a bass boost.
Thunder uses a bounded event scheduler with controlled distance and capped peaks. Do
not introduce startling transients merely because the user requested a “storm.”

Prefer deterministic seeds and crossfaded loops where reproducibility matters. Use
correlated changes for a single storm, rather than unrelated random knobs on every
layer. Quiet gaps, variation and occasional events can sound more natural than a short
obvious repeating sample. Record when an ambience is procedural, a loop, or a rendered
asset so a saved scene can be reproduced within its actual limits.

Use dialogue ducking or explicit foreground priority when necessary. Ducking should
reduce ambience smoothly during speech, with a controlled return, rather than pumping
the whole scene on every syllable. A scene can expose controls such as rain strength,
roof material, wind gustiness, thunder distance and opening size only when the adapter
implements those parameters.

### Weather journey

For “a gentle rain that slowly clears while we talk,” keep the voice profile fixed,
start with a restrained rain bed and a small number of distant drops, then automate
density down over a defined duration. Keep the master loudness stable. The user can
pause the weather progression without stopping the conversation, or stop everything
with the global control.
<!-- /topic -->

<!-- topic: effects -->
## Voice effects and reusable processing chains

| Tool | Purpose | Required interpretation |
| --- | --- | --- |
| `voice_effects_list` | Discover implemented effect nodes and approved presets | A style name does not prove an available algorithm |
| `voice_effect_inspect` | Inspect parameters, ranges, latency and compatibility | Distinguish native synthesis, DSP and model-based transformation |
| `voice_effect_chain_set` | Install a validated, ordered effect chain | Prepare atomically; enforce graph, gain, latency and feedback limits |
| `voice_effect_bypass` | Bypass selected processing or restore a clean path | Use a controlled transition and preserve the saved recipe |

Effects are an audio layer, not a new permission system. Use schema-defined node IDs
and parameters; never pass arbitrary FFmpeg filters, executable code, plugin paths or
network sources. Preserve an unprocessed reference/master and the exact chain recipe.
The broker checks cycles, feedback gain, channel layouts, total delay, CPU/memory cost
and render deadlines before activation.

### Example effect intentions

| Requested sound | Possible advertised approach | What to preserve/check |
| --- | --- | --- |
| Underwater | Restrained filtering, modulation and space treatment | Keep a clear speech path; do not claim physical underwater accuracy |
| Robot | Vocoder/resynthesis, quantized pitch or subtle modulation where available | Intelligibility, latency and controlled wet/dry mix |
| Ship AI | Clean stable voice with restrained spectral texture and short spatial cue | Avoid making every syllable a loud effect |
| Alien | Qualified formant/pitch transformation plus a controlled secondary layer | Preserve words; identify intentional loss of speaker similarity |
| Monster | Low/formant-shifted layer and limited texture beneath clear speech | No runaway bass, clipping or uncontrolled distortion |
| Radio/comms | Band limiting and modest noise/distortion preset | Keep ordinary conversational words understandable |
| Outside a club | Environmental occlusion and portal routing | Treat the source's location separately from its voice identity |
| Younger/older character | Compatible native/variant/design transformation | Pitch alone is not full age-presentation control |

These are recipes to translate into actual available nodes. If an effect is absent,
report the missing algorithm and offer an explicitly labelled approximation. Do not
set an imaginary `alien=true` parameter on the synthesizer or read effect directions
as spoken dialogue.

Start subtle, compare dry and processed auditions, then increase only within the
user's request and advertised bounds. A change can be scoped to one utterance, one
actor, one scene or a saved profile; do not silently modify every voice globally.
<!-- /topic -->

<!-- topic: patterns -->
## Binaural patterns and named listening states

| Tool | Purpose | Required interpretation |
| --- | --- | --- |
| `voice_pattern_create` | Create a bounded supported tone/modulation pattern | Declare synthesis type, channels, frequencies, envelope and duration |
| `voice_pattern_update` | Change advertised pattern parameters | Smooth transitions; keep gain and bandwidth limits |
| `voice_pattern_control` | Start, pause, resume or stop a pattern | Patterns remain included in global scene cancellation |

“Alpha,” “theta,” “delta,” “focus,” “dream” and similar names are **preset labels or
creative intentions**. They are not measurements of the listener's brain activity,
proof of entrainment, a treatment, or a guarantee that a mental state will occur.
The assistant must not claim that playback has put the user into a named brain state.

A binaural-offset pattern sends different supported carrier frequencies to the two
ears. For example, 220 Hz and 226 Hz specify a 6 Hz difference; that arithmetic does
not demonstrate a brain effect. Keep actual carrier/offset/envelope settings visible
in metadata. Stereo separation and output routing matter. A mono or speaker fallback
must be explicit, and must not be advertised as the same isolated-ear binaural route.

Monaural beats, amplitude modulation, rhythmic pulses and spatial motion are different
pattern types. Do not silently replace one with another because the requested type is
unavailable. Pattern levels begin low relative to the calibrated listening baseline,
use smooth onset/offset, and remain easy to mute independently of the guide's voice.

The user may request a long loop or a changing pattern journey. Give it a defined
duration or an explicitly selected loop policy, stop control and resource budget.
The system does not increase volume, prolong playback or claim deeper effects because
the user has been listening for longer. Guide words and labels stay descriptive and
avoid promises about health, sleep, hypnosis or physiological change.
<!-- /topic -->

<!-- topic: timelines -->
## Timelines, journeys and loops

| Tool | Purpose | Required interpretation |
| --- | --- | --- |
| `voice_timeline_define` | Define events, transitions, automations and loop rules | Use typed events and a bounded timeline graph |
| `voice_timeline_control` | Play, pause, seek, step or stop when supported | Seeking handles active voices, tails and job outputs explicitly |
| `voice_timeline_get` | Inspect current position, queued events and completion | Engine clock and heard output remain different observations |

A journey is a scene plus a timeline/state graph. A “state” refers to the application's
scene or narrative state, not the user's measured mind or body. Keep its durations,
branches, transition rules and exit routes inspectable. Allow the user to interrupt,
skip, repeat, slow the scene progression or return to a prior saved state.

Use one authoritative render/transport clock. Browser/server clocks must not be
subtracted as if synchronized. Speech, motion, ambience, portals, effects and patterns
carry scene revision and generation IDs so late work cannot alter a newer scene.
An event's due time does not establish that its speech audio is ready; prefetch within
a bounded horizon and handle missed deadlines visibly rather than accumulating delay.

### Loops and transitions

Define whether a loop repeats recorded output, regenerates text/audio, or replays a
deterministic scene sequence. Each has different cost and reproducibility. Set a loop
count/duration or an explicitly requested indefinite mode with a visible stop control.
Do not create an unbounded model-to-model conversation as a side effect of “loop this
ambience.” Crossfade loops where appropriate, preserve envelope continuity, and avoid
stacking a new copy of the same source on every iteration.

A transition can change room IR, weather, source positions or effects while retaining
the current actor and voice. Prepare the destination graph first; bound overlap so a
crossfade does not unexpectedly double memory or overload the audio callback. Pausing
must specify whether ambience tails continue; Stop All cuts pending audio and patterns
with a short controlled ramp and cancels future events.

### Journey recipe

For “a quiet inside-head guide who leads me from a blanket fort into a rain-lit garden,”
start with the guide's dry head-centred route, a damped fort environment and low outside
rain. Open a portal, move the virtual listener through it, crossfade to the garden
space, and change the rain's occlusion without abruptly increasing loudness. The guide
can remain head-centred or move to an external source if requested. Use scheduled user
choices so the listener can remain in the fort or repeat the transition.

The [scene preset collection](SCENE-AUDIO-PRESETS.md) supplies further creative
starting points. Presets must expand into inspectable supported operations and remain
editable, rather than acting as opaque commands that bypass capability checks.
<!-- /topic -->

<!-- topic: mixes -->
## Mixing, meters, rendering and playback limits

| Tool | Purpose | Required interpretation |
| --- | --- | --- |
| `voice_mix_get` | Inspect routing, levels, limits and effective mix revision | Distinguish requested values from actual active controls |
| `voice_mix_update` | Adjust allowed bus/source controls and ducking | Respect hard gain limits and smooth transitions |
| `voice_mix_meter` | Read bounded digital peak/loudness/clipping and performance metrics | Digital levels do not measure sound pressure at the ear |
| `voice_mix_render` | Render a scene or timeline into a bounded audio job | Record recipe/assets, duration, format, latency and completion state |

### Conservative defaults and what they cannot establish

The application supplies a conservative profile: one clear foreground voice, restrained
background layers, low initial tone/effect levels, headroom, a final limiter, and smooth
gain ramps. Preview playback begins under the user's existing playback policy and
comfortable device setting. New sources are introduced quietly; thunder, distortion
and bass effects do not bypass the limiter or jump to full level.

The broker enforces advertised dB bounds, ramp times and limiter settings. The LLM
cannot raise a ceiling by editing a scene description. Keep per-source, per-bus and
master limits; account for summed sources and correlated copies, not only each source
in isolation. A true-peak limiter can be claimed only when actually implemented and
qualified; otherwise report the actual limiter and remaining measurement limits.

**Digital clipping protection is not a guarantee of hearing-safe physical volume.**
Headphone sensitivity, amplifier settings and the device volume remain outside these
digital meters. Physical listening level stays under the user's control. Do not infer
ear-level dB SPL, maximum safe exposure or a therapeutic benefit from dBFS readings.

Keep master mute and Stop All available even while a model is generating. Stopping
playback must clear speech queues, scheduled sources, oscillators, effect feedback and
reverb tails as appropriate, while separately tracking backend cancellation. Record
`stop requested`, `audible graph stopped` and `compute cancelled` as distinct evidence.

### Resource budget

Every active scene has declared budgets for voices, model concurrency, ambience layers,
oscillators, convolution instances/tails, effect nodes, automation/event rate, queued
audio, prefetch horizon, storage, CPU/GPU memory and render deadlines. The broker uses
actual engine/device capability to reject or simplify an over-budget proposal. It
does not silently fall back to software GPU rendering or drop an important dialogue
line while claiming the full scene succeeded.

Heavy synthesis jobs are scheduled separately from the real-time audio callback.
Model downloads, IR decoding, file operations and graph compilation do not occur on
that callback. Offline rendering can use different budgets from live conversation;
do not report offline throughput as live latency. Future native engines or an Aurora
adapter require their own implemented contract and qualification; their availability
is not implied by this manual.

### Export and evidence

Save an inspectable mix recipe and compatible assets, voice/model/runtime revisions,
seed information where available, scene/timeline versions, output format and any
applied mastering. Use lossless masters and compact listening exports as appropriate.
Voice-reference retention remains separate from exported scene audio. Permissions and
asset licenses must permit the selected export; a local scene is not permission to
redistribute every included IR, voice reference or music file.

Tests and native builds run in an isolated VM. The removed CT581 remains historical
preflight evidence only. GPU exposure, actual inference, spatial output, interruption,
timing and listening quality need their own measured gates. Contract tests and a
successful scene graph validation do not prove convincing spatial placement or a
pleasant listening experience.
<!-- /topic -->

## Related instructions

- [Scene director prompt](../prompts/SCENE-DIRECTOR.md)
- [Voice tools and operation boundaries](VOICE-TOOLS-MANUAL.md)
- [Automatic performance direction](PERFORMANCE-DIRECTION.md)
- [Audio storage and retention](AUDIO-DATA.md)
- [VM development policy](DEVELOPMENT-ENVIRONMENT.md)
