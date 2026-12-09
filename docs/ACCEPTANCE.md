# Acceptance and release gates

This document defines what must be demonstrated. It is not a list of tests already
passed. Actual evidence belongs in `VALIDATION.md` and dated local acceptance reports.

All new builds, application execution, automated tests and lifecycle mutations run in
an isolated test VM. Use Ubuntu 24.04 for the native application/runtime gates. CT581
was removed after preflight and is historical evidence only. Read
[the development policy](DEVELOPMENT-ENVIRONMENT.md) before choosing a target.

Every result names its source revision, VM/browser profile, real versus fixture
backends, synthetic versus physical input, and measured versus unobserved output.
An unavailable physical gate blocks its acceptance claim, not unrelated implementation
or runnable CPU/protocol/lifecycle work.

## A. Clean deployment and preservation

### A1. Native application lifecycle in the Ubuntu VM

| Gate | Evidence required |
| --- | --- |
| Isolated VM readiness | Actual virtualization identity; Ubuntu 24.04; systemd/D-Bus; bounded APT/network readiness; configured cache works where applicable |
| Test data store | Deliberate mount at `/opt/models`, its source recorded, isolated test namespace and GID1000 access; do not infer a mount from installer success |
| Service identity | Actual unprivileged voice account/GIDs; create/read/rename/delete test assets as voice in the intended namespace |
| Fresh install | Published pinned source downloads through the GitHub bootstrap, manifest verifies, real owned service starts and becomes healthy |
| Idempotence/resume | Repeat completed setup; interrupt a safe stage; resume same revision/plan without losing data |
| Unknown state refusal | Existing unrelated unit, listener, file or malformed marker remains unchanged |
| Update | Verified candidate stages, self-checks, switches and becomes healthy; source revision recorded |
| Rollback | Failed candidate restores prior code/unit and data/config remains intact |
| Uninstall/reinstall | Owned services/code removed, preserved test assets/config/certificates retain their hashes, and reinstall uses retained state correctly |

Use VM snapshots and a VM-owned volume or isolated dataset for destructive lifecycle
verification. The native runtime preparers require an actual `/opt/models` mount; the
foundation installer checks only the directory and service-account access. A test that
mocks `systemctl` is useful regression coverage but does not satisfy real service
lifecycle acceptance. These application gates do not require the Radeon.

### A2. Optional Proxmox production-path qualification

The production LXC provisioner has a separate acceptance profile. Exercise it in an
isolated nested Proxmox environment inside the test VM, with its own test storage and
an explicitly selected free CTID. Do not create an external LXC or recreate CT581 to
complete development testing. Do not rebind the production parent's shared GPU.

Record nesting/keyctl, managed device attachment where the physical test device is
actually exposed, subordinate GID1000 mapping, mount provenance, readiness and resume.
Verify refusal to touch occupied cluster IDs, existing allocations, unrelated guests
and ambiguous runtime scaffolds. A nested fixture device or VM data volume does not
establish production Radeon access, array backup or exact parent-host mapping. Keep
those qualifications separate and pending where their required environment is absent.

## B. Native runtimes and GPU baseline

Run native compilation and inference inside the Ubuntu test VM. CPU STT can be
qualified without a GPU. For accelerated TTS, first inspect actual device exposure
and service-account access; nesting by itself is not evidence of passthrough. The
pinned TTS preparer is RADV/Navi10-specific and has no CPU qualification mode. If the
required Radeon is absent, record the observed limitation and continue independent
gates rather than substituting software Vulkan or changing parent-host bindings.

- Source, submodule, model sizes/SHA256s and build flags match the recorded profile.
- qwentts actually selects the physical RADV Radeon, not llvmpipe/software fallback.
- Service starts in an accessible directory and does not compete with an old worker.
- Warm-up emits valid PCM silently; failure prevents a false ready state.
- TTS produces expected text, preset identity and distinct requested delivery on the
  target hardware. Record failures/added or missing words, not only successful clips.
- CPU STT transcribes representative Australian English, names, numbers, quiet speech
  and background sound from known recordings; retain expected and actual transcripts.
  Compare base.en/small.en only where useful. A silent readiness probe or prepared
  fixture transcript does not establish recognition quality.
- Run an idle and restart test with varied text/voice. GPU memory is observed as shared
  device state, never reported as locked/reserved based on one idle snapshot.

## C. Browser and complete conversation

Run automated browser/integration tests in the test VM. Record browser version,
connection type, input/output devices and exact backends. Use these evidence scopes:

| Profile | What a successful run can establish |
| --- | --- |
| VM Chromium, synthetic microphone, fixture STT/TTS | Chromium UI, HTTPS/auth, capture/transport/playback protocol, cancellation and recovery under those fixtures |
| VM Firefox with the same declared fixtures | Firefox-specific automated behaviour under those conditions |
| VM browser with actual local STT/LLM/TTS | Native service integration for that VM/browser/input profile; record which outputs are rendered or physically heard |
| Windows/Firefox with physical microphone/output | The intended client/device experience, actual permission handling, acoustic interaction and audible behaviour when exercised under the agreed test arrangement |

An actual LLM with fixture STT/TTS is mixed evidence, not an all-native conversation.
Synthetic input is not a physical microphone test, and Chromium is not Firefox.
For the final client gate, use the actual Windows/Firefox/device profile and record
whether headphones or speakers are used. Keep that gate pending until the profile can
be exercised; do not replace it with a fixture result or an external LXC deployment.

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
