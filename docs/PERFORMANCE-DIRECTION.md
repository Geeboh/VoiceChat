# Automatic performance direction

## The answer to the style-list problem

Use natural-language delivery instructions rather than a catalogue of every possible
emotion. A short capability description tells the conversational LLM what the active
voice engine can attempt. The LLM then writes the answer and describes how it should
be performed. Application code validates the structure and translates it for that
specific runtime. This translation is normally deterministic and does not need another
LLM inference call.

The foundation currently uses a fixed director prompt, a configured capability flag
and strict field validation. Dynamic capability-conditioned prompts, neutral fallbacks
and bounded repair are M3 design work. Invalid or unsupported delivery currently
produces a visible error. The foundation response contract is deliberately small:

```json
{
  "spoken_text": "I wasn't expecting that. Come in, take a seat, and tell me what happened.",
  "delivery": "Start with a brief surprised lift, then settle into warm curiosity. Moderate pace, a gentle pause after the first sentence, and a soft downward finish."
}
```

Only `spoken_text` goes into the synthesizer's text input. For the pinned qwentts
CustomVoice adapter, `delivery` goes into the `instructions` field. Those are separate
fields all the way to the backend. Do not append directions in square brackets to
spoken prose and hope they will remain unspoken.

## What the system prompt does

The prompt supplies the stable conversational policy, voice character, context,
current user preference and the active adapter's capabilities. It asks for a plausible
performance based on meaning and conversational intent. It also constrains verbosity:
a simple acknowledgement should not become an elaborate acting exercise.

Use `prompts/PERFORMANCE-DIRECTOR.md` as the implementation template. A user's explicit
requested delivery overrides inferred style for that response within supported
capabilities. Otherwise infer from the content and established conversational context.
Do not infer a medical diagnosis, concealed emotion or personality trait from a voice.
An optional future acoustic component can contribute an uncertain observation, such
as “quiet speech; low confidence”, not a claim about the person's mental state.

Examples of freeform direction include:

| Intent | Example performance brief |
| --- | --- |
| Playful / laughing | “A genuine amused smile; one brief chuckle at the beginning, then clearly spoken words. Avoid laughter between every phrase.” |
| Serious | “Steady, direct and measured. Clear articulation, small pauses around the important points, no theatrical weight.” |
| Commanding | “Firm and assured, with decisive sentence endings and strong emphasis on the next action. Do not shout.” |
| Sad | “Subdued and tender, slightly slower, with restrained energy and natural breath. Keep the words intelligible.” |
| Intimate / seductive | “Warm, intimate and unhurried, with a softer voice and close conversational cadence. Preserve the same speaker identity.” |
| Focus / guided attention | “Even, calm pacing with gentle downward intonation. Leave deliberate pauses between steps and avoid sudden loudness changes.” |
| Brash | “Confident and lively, a little rough-edged, with quick emphatic starts and clean endings. Maintain intelligibility.” |

These are examples, not enum members and not guarantees that every TTS model can
produce them. Non-verbal laughter, whispering and very slow cadence need listening
tests on each selected model/voice. A model may ignore, exaggerate or literally read
some requested effects; the capability panel must reflect that uncertainty.

## Next-version segment protocol

For progressive conversation, evolve to independently valid segment events:

```json
{
  "schema_version": 1,
  "generation_id": "turn-0042",
  "segment_id": 0,
  "spoken_text": "That sounds difficult.",
  "delivery": {
    "instruction": "Warm and serious. Slow slightly on the last word, then leave room for the reply.",
    "intensity": 0.35,
    "pace_hint": "unhurried",
    "pause_after_ms": 250
  }
}
```

The application, not the model, assigns authoritative generation/segment identities.
The model can propose bounded optional values; the validator clamps or rejects them
according to the negotiated capability contract. The initial schema is in
`schemas/performance-segment.schema.json` and is explicitly planned beyond the
foundation's two-field response.

Avoid redundant controls. If a backend accepts a natural-language instruction but
ignores a numeric `speed` field, do not display that field as an exact speed control.
The pinned qwentts endpoint parses `speed` without applying it. A natural-language
pace request is best effort; a post-processing time-stretch slider is a separate audio
editing operation with its own quality cost.

Deterministic pauses inserted between segments can be exact in the playback timeline,
but are part of the same cancellation generation. Loudness normalization, limiting and
crossfades also belong to the audio pipeline, not an emotion guesser. Always preserve
the original synthesis and transformation metadata for a saved master.

## Target failure and continuity policy

This is the M3 policy. The foundation implements strict structural rejection and
separate fields; it does not yet implement repair/neutral fallback or semantic
channel-separation checks for reasoning/stage directions inside otherwise valid `spoken_text`.
That last boundary also needs prompt compliance and listening tests.

All directors and repair/fallback models follow the [uncensored model policy](UNCENSORED-MODELS.md).
Channel separation checks output roles and protocol; it is not topic moderation.
Formatting repair preserves dialogue meaning and wording while repairing structure
or escaping. Neutral delivery fallback preserves spoken words and reports the
unsupported performance. Neither path may silently sanitize content.

1. Validate the entire foundation JSON object before synthesizing it. Malformed JSON,
   huge directions, hidden reasoning, extra executable fields or missing speech are
   protocol errors, not material to read aloud.
2. Retry structured formatting at most once if the endpoint supports a bounded repair
   path. Otherwise surface a clear error and allow retry. Never run an unbounded
   “director fixes director” loop.
3. If speech is valid but a direction is unsupported, use the configured neutral
   baseline and expose the fallback in diagnostics. Do not claim the requested effect
   was performed.
4. Keep voice identity, language and reference fixed unless the user intentionally
   changes them. Reuse a small style-continuity state across adjacent segments.
5. Keep assistant reasoning/private planning out of transcript and speech. Only the
   user-visible answer plus permitted delivery fields enter the synthesis contract.

## When a second model is justified

A separate director may help when the chosen chat model cannot produce structured
directions reliably, when existing text from another application needs performance
annotation, or when the same text is being rendered several ways in Generation Studio.
It adds latency, memory and another failure path. Treat it as an optional adapter with
a measured benefit, not a required layer for ordinary conversation.

The quality gate combines text accuracy, speaker identity, direction adherence,
naturalness and response latency. Automatically producing a direction string is only
one part of that gate.
