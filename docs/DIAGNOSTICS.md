# Diagnostics and measurement

## Evidence levels

Every status must distinguish configuration present, implementation present, static
tests passed, fixture integration passed, real backend passed, browser passed and
human listening passed. “Healthy” must be scoped. A live application `/health` response
with `backends: not_probed` is not end-to-end readiness.

The tools in [DIAGNOSTIC-TOOLS.md](DIAGNOSTIC-TOOLS.md) collect a redacted report and
analyze the legacy preflight results. Selected original probes remain under
`tools/preflight`; their defaults and help still identify the preflight state paths.
Pass an explicit output directory when collecting a new project's results.

## Timing vocabulary

| Measurement | Start and end | Do not confuse it with |
| --- | --- | --- |
| Endpoint delay | Last intended user speech → detected turn completion | STT computation alone |
| STT completion | Final recognition input → accepted transcript | Browser record duration |
| LLM first answer | LLM request → first nonblank user-visible answer content | Headers, reasoning tokens or keepalive bytes |
| First speakable segment | Answer stream → first validated coherent speech segment | Full answer completion |
| TTS first PCM | TTS request → first nonempty valid PCM chunk | First internal audio token or audible onset |
| TTS RTF | Request wall time ÷ generated audio duration | Quality, interruption speed or jitter immunity |
| Audible onset | End of user turn → first actual playback | Server first byte |
| Playback stop | User interruption → last played old-generation sample | Client socket close alone |
| Compute stop | Cancellation request → backend stop acknowledgement/observed stop | Playback flush |

Record chunk sizes, intervals, largest gap, queued audio depth, underruns and cancelled
samples in addition to averages. One low RTF can coexist with a long initial stall.
Keep warm/cold/model-load results separate. Never include FLAC/Opus encoding time in
synthesis timing without labeling it as part of the measured operation.

## Structured events

Proposed production events carry `schema_version`, UTC timestamp, monotonic elapsed
time, session/request/generation IDs, stage, adapter identity, model revision, status,
duration and error class. Text/audio content is absent by default. See
`schemas/diagnostic-event.schema.json`.

Use the same generation ID across STT acceptance, LLM request, segment planning, TTS,
transport and playback acknowledgements. Error traces must retain enough cause
information to distinguish bad configuration, unavailable endpoint, unsupported model
capability, malformed output, resource pressure, timeout and deliberate cancellation.

## Completeness manifest

A support bundle lists each expected category as `present`, `missing`, `not_run`,
`permission_denied`, `redacted` or `not_applicable`. Examples include application
revision, config summary, runtime/model provenance, device access, service health,
model probe, STT result, LLM stream result, browser measurements and listening ratings.

A file named `summary.json` is not proof that the run completed. Check completion
flags and errors; count cancelled/failed trials separately. If only creation/storage
logs exist, report that no synthesis/browser evidence was found. This corrects the
early preflight ZIP ambiguity encountered in this project.

Default exports contain metadata and bounded diagnostics, not model weights, user
references, conversation recordings or environment variables. Optional logs/audio
require a visible user choice. Every exported member has a SHA256 and bounded size.
Analysis should read untrusted ZIP members without blindly extracting them.

## Target performance goals

The measured warm TTS path is already fast enough to justify building the complete
loop. Initial design goals, not established results, are:

- sustained synthesis RTF below1, with roughly0.6 or lower as a useful headroom target;
- no audible playback underruns in a representative single-session test;
- warm short TTS first PCM within250ms for the approved baseline corpus;
- typical end-of-turn to audible response around1–1.5seconds where the actual LLM
  and recognition model permit it; measure and explain slower cases;
- browser Stop silences old-generation playback within150ms as an initial target,
  with backend compute cancellation measured separately;
- no spontaneous resumption of stale speech after cancellation or reconnect.

Report sample count, distribution and scenario. Do not publish a statistically useful
p95 based on one idle sequence or turn a chosen target into a hardware guarantee.

## Investigation order

Measure the end-to-end path first. If a turn is slow, identify whether time was spent
waiting for speech end, recognition, LLM first answer, segment assembly, TTS prompt
build/prefill, synthesis, transport or playback scheduling. Change the responsible
component. Do not begin by swapping GGML runtimes merely because another project has
an optimization claim for a different GPU/model workload.
