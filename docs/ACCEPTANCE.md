# Acceptance and release gates

This document defines what must be demonstrated. It is not a list of tests already
passed. Actual evidence belongs in `VALIDATION.md` and dated local acceptance reports.

## A. Clean deployment and preservation

| Gate | Evidence required |
| --- | --- |
| New unprivileged CT | Proxmox config shows nesting/keyctl, correct managed render attachment and GID1000 map |
| Guest readiness | systemd/D-Bus available, bounded APT/network readiness, existing cache works |
| Service identity | Actual voice account/GIDs; render open and array create/read/rename/delete as voice |
| Idempotence/resume | Repeat completed setup; interrupt a safe stage; resume same revision/plan without losing data |
| Unknown state refusal | Existing unrelated CT, volume, unit, listener or malformed marker remains unchanged |
| Update | Verified candidate stages, self-checks, switches and becomes healthy; source revision recorded |
| Rollback | Failed candidate restores prior code/unit and data/config remains intact |
| Uninstall | Owned services/code removed; models, reference assets, config, certificates and other guests unchanged |

Use a disposable guest for destructive lifecycle verification. A source-level test
that mocks `systemctl` is useful regression coverage but not this gate.

## B. Native runtimes and GPU baseline

- Source, submodule, model sizes/SHA256s and build flags match the recorded profile.
- qwentts actually selects the physical RADV Radeon, not llvmpipe/software fallback.
- Service starts in an accessible directory and does not compete with an old worker.
- Warm-up emits valid PCM silently; failure prevents a false ready state.
- TTS produces expected text, preset identity and distinct requested delivery on the
  target hardware. Record failures/added or missing words, not only successful clips.
- CPU STT transcribes representative Australian English, names, numbers, quiet speech
  and background sound; compare base.en/small.en only where useful.
- Run an idle and restart test with varied text/voice. GPU memory is observed as shared
  device state, never reported as locked/reserved based on one idle snapshot.

## C. Browser and complete conversation

Use the actual Windows desktop, Firefox, microphone and output device. Record browser
version, connection type, device choice and whether headphones or speakers are used.

1. Trusted HTTPS, correct origin/authentication and `window.isSecureContext` true.
2. Microphone permission grant/denial/revocation and device absence each have clear UX.
3. Record, locally transcribe, correct, submit, receive text and hear the intended voice.
4. Spoken text excludes directions, JSON keys, reasoning and special control metadata.
5. Stop silences playback, closes the old request and prevents late replay. For M2,
   prove cancellation of LLM, queued segments, active synthesis and scheduled pauses.
6. Ten ordinary turns plus technical text and a long answer; no queue growth or dropout.
7. Backend timeout/restart, temporary network loss, tab backgrounding and reconnect
   produce understandable recovery without automatically resuming an old microphone.
8. For hands-free acceptance: thinking pauses, interrupted speech, double-talk and
   speaker echo do not trigger unbounded false conversations.

Record end-of-turn→first-audible timing, each server stage, audio-buffer depth and
cancellation timings. Server first PCM is not an adequate substitute.

## D. Expressiveness and cloning

Use the Voice Laboratory protocol and exact saved recipes. At minimum, listen for
natural, serious, amused, authoritative, subdued, intimate and calm/focus deliveries,
plus one unseen mixed direction. Rate naturalness, adherence, identity, intelligibility
and word accuracy separately. Repeat close comparisons with additional seeds.

For cloning, use authorized references with held-out text. Verify reference transcript,
input normalization, runtime registry restoration and model-specific control limits.
The CustomVoice preset test cannot satisfy the Base/clone gate. Do not claim arbitrary
emotional control when the active model rejects instruction input.

## E. Data safety and formats

Verify actual decoded audio from FLAC/Opus/WAV exports, integer lossless conversion
equality, native retention for lossy/floating sources and provenance completeness.
Test malformed files, excessive duration/size, duplicate names, traversal, links,
archive bombs, unknown assets and stale cleanup plans.

Pin a reference, attach it to a voice/job once that feature exists, and ensure cleanup
cannot remove it silently. Trash/restore must preserve media and metadata. Purge must
remove only the exact reviewed scope. Restore a backup into a separate location and
reconstruct the application registry. Array bind mounts need their own backup evidence.

## F. Privacy and diagnostics

Complete a session after blocking internet egress for already installed components.
No cloud service or remote browser asset may be needed. Inspect diagnostics for tokens,
environment values, reference audio and unintended transcripts. Include content only
when explicitly selected. An incomplete diagnostic bundle must list missing categories
and must not declare end-to-end PASS.

## G. Release decision

For each release, list the exact supported host/guest/browser/runtime/model profile,
changed requirements, passed gates, pending gates, known failures and rollback limits.
No claim of “best”, “lifelike”, “real-time”, “full duplex”, “cloning supported” or
“production ready” is justified solely by a passing mocked test suite.
