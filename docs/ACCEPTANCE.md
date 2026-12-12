# Acceptance and release gates

This document defines what must be demonstrated. It is not a list of tests already
passed. Actual evidence belongs in `VALIDATION.md` and dated local acceptance reports.

## A. Clean deployment and preservation

Run source/package checks and destructive lifecycle tests in an isolated Ubuntu 24.04
test VM. The owner's 2026-12-10 request authorizes native runtime preparation, necessary
compilation and GPU inference/integration tests in the new target described by
[GPU-TEST-LXC.md](GPU-TEST-LXC.md). Keep the source checkout separate from the installed app.
Use VM snapshots and restore them for repeatable clean states. CT581 was removed after
preflight and remains historical evidence only. Read [the development policy](DEVELOPMENT-ENVIRONMENT.md).

Record the source revision, VM and browser profile, real or fixture backends, synthetic
or physical input, and measured or unobserved output for every result. An unavailable
physical gate blocks its acceptance claim, not unrelated implementation or runnable
CPU, protocol, and lifecycle work.

### A1. Native application lifecycle in the Ubuntu VM

| Gate | Isolated VM evidence | Separate production evidence |
| --- | --- | --- |
| VM readiness | Ubuntu 24.04, virtualization identity, systemd/D-Bus, bounded APT/network readiness | Actual Proxmox LXC guest readiness |
| Test data store | Deliberate `/opt/models` mount, source, isolated namespace, GID1000 access | Actual shared array mount and mapping |
| Service identity | Unprivileged account and GIDs; create/read/rename/delete test assets as the service user | Actual service-user access to managed render node and model array |
| Fresh install | Published full-SHA source via GitHub bootstrap, valid manifest, owned service starts healthy | Actual production provisioner and guest behavior |
| Idempotence and recovery | Repeat setup, safely interrupt a stage, resume the same revision and plan without data loss | Existing production guest remains unchanged outside owned scope |
| Unknown-state refusal | Unrelated unit, listener, path, or malformed marker remains unchanged | Unrelated LXC, volume, grant, and host ownership remain unchanged |
| Update and rollback | Verify candidate, switch after health check, recover failed candidate, preserve config and data | Actual production LXC update behavior |
| Uninstall and reinstall | Remove owned code/services; retain asset/config/certificate hashes and reinstall against retained state | No implicit LXC destruction; verify exact provisioner scope |
| HTTPS | Local VM HTTPS, exact origin/authentication, certificate restoration | Trusted Windows/Firefox LAN certificate and secure context |

Use a VM-owned volume or isolated test dataset for destructive tests. The native runtime
preparers require `/opt/models` to be an actual mount. The foundation installer checks
only the directory and service-account access. A mocked `systemctl` test does not satisfy
real service lifecycle acceptance. These application gates do not require the Radeon.

### A2. Optional Proxmox production-path qualification

Exercise destructive or simulated production-path tests in an isolated nested Proxmox
environment inside the test VM, with separate test storage and an explicitly selected
free CTID. The newly authorized GPU target may be provisioned on the owner's host with
the dedicated launcher. Keep that real creation, SSH login and inference evidence
distinct from fixtures. Do not recreate removed CT581 as an assumed dependency or
rebind the production parent's shared GPU.

Record nesting/keyctl, managed device attachment when the physical device is exposed,
subordinate GID1000 mapping, mount provenance, readiness, and resume. Verify refusal to
touch occupied IDs, existing allocations, unrelated guests, and ambiguous runtime
scaffolds. A nested fixture device or VM volume does not establish production Radeon
access, array backup, or exact parent-host mapping. Keep those claims pending until
evidence exists.

Exercise the GPU launcher's Enter/default and custom-ID paths, explicit noninteractive
ID, failed next-ID discovery and resume requiring the original ID. Test both known
template-list formats, exact raw-comment/encoded identity normalization, cached-image
verification, valid create-receipt recovery and refusal of ambiguous partial creates.
Source upgrade must keep all resources/key identities frozen and refuse any run where
guest foundation installation has started.

Fixture tests and simulated nested-Proxmox results do not satisfy actual Proxmox
acceptance. CT582 now has authenticated OMP access, verified Radeon TTS inference,
known-speech CPU STT, and concurrent STT/TTS evidence. This does not prove a fresh
run of the corrected provisioner or a complete VoiceChat application path. The guest
has no configured production LLM endpoint. The dedicated HTTPS proxy passed health,
authentication and origin checks from another LAN guest. Windows trust and physical
audio still need a client test. Preserve CT582 and the parent's GPU binding.

## B. Inference and GPU matrix

- Configure real local inference where practical. Record exact source and submodule
  revisions, endpoint, checkpoint, quantization, tokenizer/template, model and runtime
  revisions, backend, voice, delivery, output format, build flags, and whether each
  request used CPU or verified hardware acceleration.
- CPU inference and hardware-independent tests remain valid when the VM has no GPU access.
  A requested GPU test must fail explicitly without proof of actual acceleration. Do not
  substitute CPU inference or software Vulkan and report GPU success.
- For a GPU profile, prove the selected physical Radeon device, not llvmpipe or another
  software device. Record device identity, service-account access, output validity, and
  failures. Keep PCIe/VFIO or SR-IOV passthrough separate from Venus paravirtualized
  Vulkan. Venus is not bare-metal passthrough evidence.
- Inspect actual device exposure and permissions before native TTS preparation. The
  pinned preparer is RADV/Navi10-specific and has no CPU qualification mode. If Radeon
  access is absent, record the observed limitation and continue independent gates. Do
  not change parent-host bindings or access.
- Verify source/model hashes and build flags against the recorded profile. Confirm the
  worker starts in an accessible directory and does not compete with an old worker.
  Warm-up emits valid PCM silently; failure prevents a false ready state.
- Test TTS text accuracy, preset identity, distinct requested delivery, output PCM
  format, errors, idle behavior, and restart on the target hardware. Record added or
  missing words, not only successful clips.
- Test CPU STT against known recordings with representative Australian English, names,
  numbers, quiet speech, and background sound. Retain expected and actual transcripts.
  Compare base.en and small.en only where useful. A readiness probe or fixture transcript
  does not establish recognition quality.
- Test cold, warm, idle, voice change, concurrency, cancellation, and mixed workloads
  before optimizer conclusions. Observe GPU memory as shared-device state, never as
  locked or reserved based on one idle snapshot. Historical RX 5700 XT timings in
  `VERIFIED-BASELINE.md` are not fresh VM or optimizer results.

## C. Browser and conversation

Use automated browser and integration tests in the VM. Record source revision, browser
version, connection, input/output devices, actual backends, synthetic or physical input,
and rendered versus physically heard output. Cover HTTPS and secure-context behavior,
transcription, editable submission, response playback, Stop, save/export/Trash/restore,
and diagnostic self-analysis for completeness and missing evidence.

| Profile | What a successful run can establish |
| --- | --- |
| VM Chromium with synthetic microphone and fixture STT/TTS | Chromium UI, HTTPS/authentication, capture/transport/playback protocol, cancellation, and recovery under those fixtures |
| VM Firefox with the same declared fixtures | Firefox-specific automated behavior under those conditions |
| VM browser with actual local STT/LLM/TTS | Native service integration for that VM/browser/input profile; record which outputs were rendered or physically heard |
| Windows/Firefox with physical microphone/output | Intended client/device experience, permission handling, acoustic interaction, and audible behavior under the agreed test arrangement |

An actual LLM with fixture STT/TTS is mixed evidence, not an all-native conversation.
Synthetic input is not a physical microphone test, and Chromium is not Firefox. For final
client acceptance, use the actual Windows/Firefox/device profile and record whether
headphones or speakers are used. Keep that gate pending until exercised; never replace it
with a fixture result or external LXC deployment.

1. Trusted HTTPS, correct origin/authentication and `window.isSecureContext` true.
2. Microphone permission grant/denial/revocation and device absence have clear UX.
3. Record, locally transcribe, correct, submit, receive text and hear intended voice.
4. Spoken text excludes directions, JSON keys, reasoning and special control metadata.
5. Stop silences playback, closes old request and prevents late replay. For M2, prove
   cancellation of LLM, queued segments, active synthesis and scheduled pauses. An SSE
   stream that ends without `[DONE]` must fail, even if it already emitted a segment.
6. Ten ordinary turns plus technical text and long answer; no queue growth or dropout.
7. Backend timeout/restart, temporary network loss, tab backgrounding and reconnect
   produce recovery without automatically resuming an old microphone.
   The Ubuntu Firefox fixture covers network loss during a pending capture request.
   It does not cover recovery on a physical input or backend compute-stop latency.
   The continuous-app Firefox fixture suite passed 9 tests on 2026-12-12. It does
   not satisfy physical input, production model and serving qualification, or
   upstream compute-stop gates.
8. For hands-free acceptance, pauses, interrupted speech, double-talk and speaker echo
   do not trigger unbounded false conversations.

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

### D1. Execution targets and nonverbal vocal events

For each bounded operation, record the capability snapshot and selected target. Test
browser CPU and WebGPU paths only when their real capability probes pass; test the
optional native worker separately when installed. Unsupported targets must remain
unavailable or use an explicitly authorized fallback. No silent CPU/GPU, local/remote
or model/voice substitution is acceptable.

Exercise typed cough, sigh, laughter, sneeze, groan, yell and additional declared vocal
events separately from dialogue. Verify the selected voice palette, generated versus
cached path, exact runtime/asset provenance, queue limits, cancellation, playback
acknowledgement and Stop. Listening evidence is required for claims about audible
identity or event quality.

## E. Data safety and formats

Verify actual decoded audio from FLAC/Opus/WAV exports, integer lossless conversion
equality, native retention for lossy/floating sources and provenance completeness.
Test malformed files, excessive duration/size, duplicate names, traversal, links,
archive bombs, unknown assets and stale cleanup plans.

Pin a reference, attach it to a voice/job once that feature exists, and ensure cleanup
cannot remove it silently. Trash/restore must preserve media and metadata. Purge must
remove only the exact reviewed scope. Restore a backup into a separate location and
reconstruct the application registry. Array bind mounts need their own backup evidence.

For age-based retention, preview an old Studio output and verify its job receipt
and actual media checksum. Add a pin or reference after preview; the reviewed
move must refuse the entire stale plan. A fresh, confirmed move must remain
recoverable from Trash without changing the media checksum.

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
