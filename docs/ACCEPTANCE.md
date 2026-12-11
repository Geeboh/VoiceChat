# Acceptance and release gates

This document defines what must be demonstrated. It is not a list of tests already
passed. Actual evidence belongs in `VALIDATION.md` and dated local acceptance reports.

## A. Isolated VM lifecycle and deployment

Run builds, native compilation, installation, integration tests, and destructive
lifecycle tests in an isolated Ubuntu 24.04 test VM. Keep source checkout separate from
the installed app. Use snapshots/restores to recover repeatable clean states.

| Gate | VM evidence | Separate production evidence |
| --- | --- | --- |
| Install and readiness | Fresh VM install, systemd/D-Bus readiness, bounded APT/network handling | Actual Proxmox LXC guest readiness |
| Service identity and storage | Account/GID fixture behavior and app-owned paths | Real service-user access to managed render node and models-array bind |
| Idempotence and recovery | Repeat setup, safely interrupt a stage, resume same revision/plan without losing data | Actual Proxmox guest state remains unchanged outside owned scope |
| Unknown-state refusal | Unrelated unit, listener, path, or malformed marker remains unchanged | Unrelated LXC, volume, storage grant, and host ownership remain unchanged |
| Update and rollback | Candidate validation, health switch, failed-candidate rollback, config/data preservation | Actual production LXC update behavior |
| Uninstall | Owned app/services removed; models, audio, config, certificates preserved | No implicit LXC destruction; actual Proxmox scope verified |
| HTTPS | Local VM HTTPS, exact origin/authentication, certificate restoration | Trusted Windows/Firefox LAN certificate and secure context |

Fixture tests and simulated nested-Proxmox results do not satisfy actual Proxmox
acceptance. CT 581 is not an active or required deployment.

## B. Inference and GPU matrix

- Configure real local inference services where practical. Record exact endpoint,
  model, runtime, and whether each request used CPU or verified hardware acceleration.
- CPU inference and hardware-independent tests remain valid when VM GPU passthrough is
  unavailable. A requested GPU test must fail explicitly without verified GPU
  acceleration. Software Vulkan or CPU fallback is not GPU success.
- For a GPU profile, prove the selected physical Radeon device, not llvmpipe or another
  software device. Record runtime/model identity, output validity, and failures.
- Record PCIe/VFIO or SR-IOV passthrough separately from Venus paravirtualized Vulkan.
  A Venus workload is not bare-metal passthrough evidence.
- Test CPU and GPU profiles across cold, warm, idle, voice change, concurrency,
  cancellation, and mixed workloads before drawing optimizer conclusions.
- Warm-up emits valid PCM silently; failure prevents a false ready state.
- Observe GPU memory as shared-device state, never as locked or reserved based on one
  idle snapshot. Historical RX 5700 XT timings in `VERIFIED-BASELINE.md` are not fresh
  VM or optimizer results.

## C. Browser and conversation

Use an automated browser in the VM with simulated microphone input for repeatable
integration coverage. Cover HTTPS, secure-context behavior, local transcription,
editable submission, response playback path, Stop, audio-library save/export/Trash/
restore, and diagnostic self-analysis for completeness and missing evidence.

Separately use the actual Windows desktop, Firefox, microphone, and output device for
physical acceptance. Record browser version, connection type, device choice, and
whether headphones or speakers are used.

1. Trusted HTTPS, correct origin/authentication and `window.isSecureContext` true.
2. Microphone permission grant/denial/revocation and device absence have clear UX.
3. Record, locally transcribe, correct, submit, receive text and hear intended voice.
4. Spoken text excludes directions, JSON keys, reasoning and special control metadata.
5. Stop silences playback, closes old request and prevents late replay. For M2, prove
   cancellation of LLM, queued segments, active synthesis and scheduled pauses.
6. Ten ordinary turns plus technical text and long answer; no queue growth or dropout.
7. Backend timeout/restart, temporary network loss, tab backgrounding and reconnect
   produce recovery without automatically resuming an old microphone.
8. For hands-free acceptance, pauses, interrupted speech, double-talk and speaker echo
   do not trigger unbounded false conversations.

For streamed turns, `POST /api/chat/segments` must emit only complete validated
`spoken_text` and `delivery` records. Firefox must request the first `/api/speak`
while the LLM response remains open, then consume later records in order. Stop must
cancel the stream and active segment speech without dispatching later segments. Test
the non-streaming-backend fallback through the explicit-turn adapter. Fixture passes
do not establish local-model quality or audible cancellation.

Simulated microphone coverage does not establish physical Windows/Firefox permission,
capture, playback, or listening quality. Record end-of-turn-to-first-audible timing,
each server stage, audio-buffer depth, and cancellation timings on the physical target.
Server first PCM is not a substitute for audible-onset measurement.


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
