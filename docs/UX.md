# User experience

## Product workspaces

The mature product has four primary workspaces. The foundation combines some of them
into a smaller Conversation / Voice Laboratory / Audio Library / System interface;
do not confuse that starting navigation with the final product inventory.

| Workspace | Main task | Primary actions |
| --- | --- | --- |
| Conversation | Talk naturally with a local assistant | Start/pause microphone, speak/type, interrupt, choose voice/profile, save/export a turn |
| Voice Studio | Create and maintain voice identities | Upload/record reference, trim, correct transcript, clone, audition, document provenance |
| Generation Studio | Produce deliberate saved audio | Text/segments, delivery direction, previews, job progress, regenerate selection, export pack |
| Voice Laboratory | Find and verify the best practical delivery | Blind comparisons, arbitrary directions, ratings, timing/resource metrics, bounded experiments |

Audio Library and Settings are shared destinations. A model manager belongs in
settings/administration, not in the ordinary act of answering a conversation.

## Conversation flow

The first screen should make it obvious whether the system is ready, listening,
transcribing, thinking, speaking, paused or recovering. A persistent Stop/interrupt
control remains available while any generation is active. Microphone capture has an
unambiguous visual state. Device permission failure offers typed input and a concise
fix, not a blank page.

The default is automatic delivery. A user can choose a stable assistant voice and a
lightweight preference such as more relaxed, more direct or less theatrical. These are
optional examples; the direction field accepts arbitrary plain language. The UI should
not require traversing hundreds of emotion presets before starting a conversation.

Show the answer as text with a compact “delivery” inspection option. Avoid exposing
raw model JSON, GPU flags or protocol frames in ordinary conversation controls. Put
those details in the lab/diagnostics when they help an informed comparison.

If speech is interrupted, retain the full intended answer as appropriate but visibly
mark what was interrupted. Future context should distinguish text that was generated
from text actually delivered. Do not silently present an unsaid paragraph as something
the user heard, and do not erase useful text simply because audio stopped.

## Voice and generation flows

Voice Studio first checks that the selected backend supports the operation. The
CustomVoice baseline offers preset voice plus delivery instruction; the Base path is
cloning-oriented and does not offer equivalent instructions in the pinned runtime.
Show that difference before a user invests time in reference editing.

Preview short clips before long jobs. Long generation has segment status, cancellation,
partial-result labeling and resume/retry without recomputing verified completed work.
Let the user audition a changed segment in context so boundaries and emotion transitions
are evaluated together. Store the generation recipe with the result.

## Library and cleanup

Display title, kind, duration, format, size, voice/model provenance, pin/reference use,
and storage state. Offer native/FLAC/Opus/WAV downloads and multi-selection packs.
Explain lossless versus listening formats in task terms. Do not make WAV the default
merely because it is easy for a backend to emit.

Cleanup starts with an inventory and preview. Pinned/used assets explain why they
cannot be selected. Trash is discoverable and restore is obvious. Permanent purge
shows exact scope and expires if files changed. A scheduled retention feature starts
disabled and never silently removes a reference voice or model cache.

## Settings hierarchy

The future settings model uses global defaults → selected assistant/voice profile →
conversation/job override. Each effective value shows whether it is inherited and
offers reset. Changes that require model reload explain that effect and preserve the
current working selection until the new one is ready.

Essential settings include local endpoints/model IDs, default voice/language,
automatic-direction preference, microphone/output device, turn timing, archive scope,
format defaults, storage limits, privacy/diagnostic level and appearance/accessibility.
Advanced backend flags remain in a separately labeled experimental section.

## Accessibility and resilience

Keyboard operation, visible focus, readable status, text alternatives and proper
button labels are required. Errors need an action: fix endpoint, retry a turn, choose
typed input, trust the local certificate, free storage or inspect a failed runtime.
Reconnect must not unexpectedly reopen the microphone or replay an old response.
Background-tab throttling and output-device changes need real-browser tests.
