# Project state

Last consolidated: 2026-12-15. Package version: `0.1.0-bootstrap`.

## Windows integrated backend candidate (2026-12-31)

2027-01-01: Windows launcher selects a single verified Python executable and skips Store aliases. Install acquires only missing native prerequisites through WinGet, with explicit preflight repair and a check-only opt-out. Actual desktop vendor-install/native GPU/listening qualification remains pending.

Based on published integration commit `3d1a6a3d9b694554843145250f7b09d0fa70405f`.
The shared backend now has Windows NTFS storage and lifecycle adapters and an
optional managed Base cloning worker. See [Windows](docs/WINDOWS.md) for
qualification boundaries. Native Windows hardware testing and unpublished OMP
changes remain outstanding; Linux deployment history below is unchanged.

## CT582 native inference evidence

Authenticated to the authorized CT582 guest as `omp`. The account has the `render`
and `host-data` groups. `/dev/dri/renderD128` was accessible as `root:render` mode
`0660`; PCI `1002:731f` was Navi10 RX 5700 XT on `amdgpu`. RADV Mesa 25.2.8 listed
the Radeon and llvmpipe. Native TTS explicitly selected the Radeon with
`MESA_VK_DEVICE_SELECT=1002:731f!`.

Pinned Qwen3-TTS CustomVoice and codec produced 24 kHz mono PCM. Cold first PCM was
3,677.32 ms. Warm first PCM was 55.82–71.63 ms, with RTF 0.2128–0.2187. A 40.8
second utterance had 100.161 ms first PCM and 0.213952 RTF. Cancellation closed the
stream and the next request completed. These are single-run results, not a controlled
comparison with the historical baseline. Seven audition files remain as lossless FLAC
in the private CT582 acceptance directory; no listening ratings exist.

Pinned CPU whisper.cpp transcribed known speech in 0.958 seconds. During concurrent
GPU TTS, STT completed in 1.016 seconds and TTS returned HTTP 200 with 1,578,240 PCM
bytes. Idle device-wide memory stayed stable over 15 seconds. Stopping and restarting
only `voicechat-tts` restored its health. Device-wide GTT fell from 2,889,908,224 to
13,930,496 bytes; VRAM remained 11,681,792 bytes. These are not per-process readings.

CT582 has no configured production LLM endpoint. The dedicated HTTPS proxy now
passes CA-verified health checks from another LAN guest. Its API rejected a missing
token and an untrusted origin. These checks do not establish browser audio playback.
A temporary VM app subsequently completed one API turn using real CT582 CPU STT,
the VM's local `qwen3:4b`, and CT582 Radeon TTS. It produced 8 seconds of mono PCM.
This was not a production configuration, a browser playback test or C11 qualification.
Offline analysis of a private CT582 diagnostic archive confirmed application liveness
and identified the missing LLM endpoint. On the Ubuntu VM, automated Firefox exercised
segmented playback, Stop, the next turn and explicit fallback with fixture audio.
Neither result establishes a production browser conversation.
A second native API replay used a local BF16 candidate, known speech and two
GPU-synthesized replies. Both lossless FLAC round-trips matched the PCM. The
short-text optimizer comparison found no reason to enable memory priority or the
graphics queue. See [measurements and limitations](docs/VALIDATION.md). Production
model qualification, wider contention tests, Windows/Firefox, physical audio and
listening remain open. Raw logs and audition files remain private.

## Authorized GPU test LXC

The owner explicitly requested a new unprivileged Proxmox LXC with shared Radeon
access and SSH for OMP. The new `create-voicechat-gpu-lxc.sh` entry point reuses the
identity-checked provisioner and adds key-only operator SSH, guest sudo, GPU/store
checks and an explicit handoff. See [GPU target setup](docs/GPU-TEST-LXC.md).

The owner's first attempt found no key at the old VM-workflow path. The launcher
now prepares a dedicated client key automatically on application inside root@CT580
(configurable), exports only the public half, and records the identity path for OMP.
Preview does not create keys. Existing managed pairs are verified and reused; the
frozen resume identity cannot be replaced silently.

The owner then supplied an actual `ready_for_omp` handoff for CT582 at source
`b6ee04a4cf2e4b84de67b45abeab62e5c178a38d`, after temporary compatibility recovery.
Its package/account/SSH-service, model-store and physical render/Vulkan access checks
passed. Later authenticated OMP access, native Radeon TTS, known-speech CPU STT, and
concurrent STT/TTS passed on 2026-12-10. Corrected-source provisioning, full app
integration, Windows/Firefox physical audio, and listening remain pending. No live
keys, private handoff, guest address, or host logs are published here.

Permanent remediation handles Proxmox's architecture column in `pveam available`,
raw-comment/encoded description serialization and guarded reconciliation after a
successful but incompletely checkpointed create. The GPU launcher now prompts with
Proxmox's next available cluster ID; `--ctid ID` remains the noninteractive and resume
path. Explicit source upgrade is limited to an unchanged early plan before guest
foundation installation starts. The existing working CT582 is preserved.

Corrected source `c3bfb29e9ffd729933cab46050c89082e3584373` passed
[isolated Ubuntu VM validation](https://github.com/Geeboh/VoiceChat/actions/runs/48454088154):
235 tests with no skips, a complete 120-entry manifest, catalog/manual checks and
source archive creation. These include 33 new regression methods; actual corrected
Proxmox creation and native GPU/browser acceptance remain separate.

This is the limited exception to the prior VM-only rule for native GPU preparation
and inference/integration testing. General source/package and destructive lifecycle
checks stay in the VM. The supplied handoff establishes its reported access scope;
it does not prove a fresh run of the corrected provisioner, authenticated client login,
native inference or complete M1 acceptance.

The published integration branch at `28c91368de2458e49bcdd14bb2422bbf09008b26` now
joins the earlier local work and feature branch. This GPU-target change is based on
that integrated tree. Older observations below about unpublished source describe
their original checkpoint; preserve the actual current history.

## Current development policy and extension

CT 581 was removed after the preflight work. Except for the newly authorized GPU
target above, builds/tests belong in an isolated
test VM; earlier instructions to adopt a running CT 581 are superseded. Nesting is
enabled, and GPU tests must be attempted using actual discovered access. See
`docs/DEVELOPMENT-ENVIRONMENT.md`.

The opt-in voice-tool broker supports discovery, manuals, preset lookup and
session voice state. Letting the model select or undo a voice requires administrator permission
and a user grant for that session. The offline catalog also describes future tools;
listing one does not make it callable. Persistent personas, clone refinement and
scene rendering are separate work. See `docs/VOICE-TOOLS.md` and `docs/SCENE-AUDIO.md`.

The owner reported OMP commit `fe3af5dc81` and subsequent browser checkpoint commits
`90484be`, `7d84de9` and `aca8127` in a separate active checkout. At this handoff check,
GitHub did not resolve `aca8127` in Geeboh/VoiceChat. Reconcile that work with the
published feature branch rather than resetting it to this bootstrap. Keep existing
M IDs; VT/SA tracks do not rename M2 or erase its conversation requirements.

## Owner-reported browser checkpoint

The 2026-12-09 continuation report states that Chromium used trusted HTTPS, synthetic
microphone input, actual local Qwen3:4b chat and fixture STT/TTS; audio save/export,
Trash and restore were exercised. It reports 133 passing tests and a 92-file manifest
in the test VM. These results have not been independently reviewed in this published
source tree. The separate published feature revision `13ccba2` passed 144 tests with
no skips in CI and had 108 manifest entries; the counts describe different snapshots.

T6 is reported complete within that browser-test scope. **M1 remains open.** Real
CPU STT and actual installed application lifecycle checks can proceed in the VM;
physical GPU, Windows/Firefox LAN and listening gates retain their distinct evidence
requirements. Qwen3:4b protocol success does not establish C11 model qualification.

Use [the M1 VM continuation prompt](prompts/RECONCILE-M1-VM.md). Publication to
Geeboh/VoiceChat was already authorized. Preserve the running QEMU test VM if still
healthy, inspect its actual state, and publish reviewed integration work without
treating unavailable hardware as a global implementation blocker.

## Intent and priority

All runtime LLMs must meet the owner's [uncensored model policy](docs/UNCENSORED-MODELS.md),
including directors, personas, summarizers, browser/native workers and fallback models.
VoiceChat adds no content moderation or silent sanitization. Actual checkpoint/service
qualification is pending; a universal zero-refusal guarantee is not established.

The owner wants the most expressive and lifelike local conversation practical on the
existing hardware. Voice cloning and standalone generation are secondary. The browser
must work from Windows over the LAN. A pleasant, interruptible conversation matters
more than a small isolated kernel-speed gain.

## Established facts

- The former CT581 preflight deployment is removed and is not a development
  prerequisite. Its results remain historical evidence. A future fresh allocation of
  the same unused number has a new identity and does not inherit those results.
- The former unprivileged CT 581 ran Ubuntu 24.04. The `voice` account opened the shared
  AMD render device. RADV identified an RX 5700 XT with about 8 GiB of dedicated VRAM.
  GID1000 access and `/opt/models` array access passed real write tests.
- The pinned qwentts.cpp and CustomVoice Q8 combination generated audio on Vulkan in
  that historical guest. Warm short first-PCM results were about 54–57 ms; long-response
  RTF was about 0.21. These are not measurements from the current VM.
- The earlier TTS worker and endpoint are no longer available. A future worker must own
  its configured port. Source and model hashes remain in `config/verified-baseline.json`.
  Raw recordings, host logs, and private identifiers are not committed.
- The test host is an LXC with QEMU 8.2.2, `qemu-img`, `cloud-localds`, and `/dev/kvm`.
  It has 16 effective CPUs and no observed cgroup memory or PID cap.
- The Navi 10 GPU remains bound to host `amdgpu`; QEMU has no `/dev/dri` device. No
  bare-metal VFIO passthrough was established. Do not rebind it or change LXC access.
- An isolated Ubuntu 24.04 VM booted with 8 vCPUs and 16 GiB RAM. Its cloud image
  matched Ubuntu's published SHA-256 `04e8f2461a16a44e78a370284471f29616cdd9baf1893df25807b71f985b6c94`.
  The `pristine-cloudinit` qcow2 snapshot exists.
- The VM has Ollama 0.40.21 and Qwen3:4b on CPU. Playwright Chromium sent a browser
  turn over trusted test HTTPS to the source checkout. `/api/chat` returned HTTP 200
  with separate `spoken_text` and `delivery`. The test config used Ollama's `/v1`
  endpoint, JSON response format, `reasoning_effort=none`, and a 256-token limit.
  Chromium displayed the spoken text and separate delivery note.
- Browser MediaRecorder capture reached `/api/transcribe`, but a loopback fixture
  returned a fixed transcript for a synthetic tone. Fixture TTS returned 24 kHz s16le
  PCM, and Chromium reached `Ready to listen`. The browser saved generated audio,
  exported a mono 24 kHz 24-bit PCM WAV, moved the asset to Trash, and restored it.
  These results do not establish real STT/TTS, physical microphone use, or audio quality.
- The installed immutable release was not updated. Its config has no STT endpoint. Its
  TTS endpoint at `127.0.0.1:8080` has no service or listener. Real STT/TTS inference,
  GPU inference, and complete M1 acceptance remain open.

## Delivered in this bootstrap

An executable application foundation, lifecycle tools, optional host and native runtime
provisioning, local HTTPS setup, selected legacy diagnostic helpers, and the complete
design/build handoff. The foundation provides explicit turn submission and browser
TTS streaming. It is not the continuous conversational state machine specified for
M2. See `docs/APP-FOUNDATION.md` for endpoint-level scope.

`docs/VALIDATION.md` records checks actually performed and separates fixture, VM,
and production target gates. Unit and fixture checks do not certify a fresh VM install,
real local inference, physical Radeon performance, Windows/Firefox audio, or actual
Proxmox provisioning. Run feasible gates in the isolated VM and keep physical/LAN gates
pending until those target profiles are exercised.

## Decisions to preserve

1. Keep qwentts.cpp/Vulkan as the first expressive TTS adapter; do not replace it based
   on generic llama.cpp speed claims. Explore alternative engines only behind contracts.
2. Keep the response LLM and voice director in one generation initially. Delivery is
   free text. The foundation uses a fixed prompt and strict validation with visible
   errors. Capability-conditioned prompting and neutral fallbacks are M3 work.
3. Use one resident TTS worker, silent warm-up and explicit readiness. Memory priority
   is an optional eviction hint to benchmark, not a VRAM lock.
4. Start STT on the CPU so the TTS GPU path remains predictable. Compare recognition
   quality and total latency before moving STT onto the shared GPU.
5. Preserve immutable model caches, existing accounts/GIDs, and shared array ownership.
6. Retain separate CustomVoice and cloning capability paths. Do not promise expressive
   cloning from a checkpoint whose runtime rejects instructions.
7. Use FLAC/native originals for references and masters, Opus for listening archives,
   explicit WAV export, and reversible Trash before permanent deletion.
8. Prefer a modular native installation in the Ubuntu guest. Development uses the VM;
   optional production LXC provisioning is a separate path and acceptance profile.

## Active milestones

M0 has passed repeat install, update, recovery after an injected candidate startup
failure, explicit rollback, preservation-checked uninstall and reinstall in the
disposable Ubuntu VM. The successful GitHub install resumed after interrupted
package configuration. It is not evidence of an uninterrupted pristine install.
See [the lifecycle evidence](docs/VALIDATION.md). Real Proxmox provisioning is separate.

M1 remains open. Playwright Chromium exercised the current source checkout over a
trusted test HTTPS endpoint with local Qwen3:4b CPU inference and loopback STT/TTS
fixtures. A later headed Firefox run completed a turn with native speech backends
and virtual audio, as described under [next steps](#next-implementation-step).
Physical audio, sustained playback and production model qualification remain open.

The installed Ubuntu VM service is version `0.1.0-bootstrap` and selects local
Ollama `qwen3:4b`. Its serving identity is missing, so it does not satisfy the
production model-qualification gate.

M2 includes hands-free capture, bounded segments and generation cancellation. With
strict `llm.framed_segments`, a complete validated frame can reach TTS before the
rest of the answer arrives. The default strict mode still waits for the complete
answer. Physical barge-in and upstream compute-stop acceptance remain open. VT1
supports ephemeral session selection and undo without granting persistent writes.

Continuous capture can stay armed through transcription, reply and playback.
The Ubuntu VM Firefox continuous-app fixture suite passed 9 tests on 2026-12-12.
It covers synthetic capture, cancellation, rearming, segmented playback and UI
interactions. Stop, permission loss and network loss require a deliberate restart.
Synthetic input does not establish physical speaker or microphone behavior.

Conversation snapshots are explicit, local and text-only. Users can name,
search, restore, export and delete them. System status can list models from
the configured local endpoint without changing the model. A listing is not
an owner judgment about that model or its serving configuration.

Voice Laboratory can connect a separate Base worker, register a consented
reference and audition new text. The Ubuntu Firefox integration exercised
registration, playback and removal with a fixture Base worker. Separately, CT582
registered a synthetic spoken reference and synthesized new text on RADV. A
fresh worker reconstructed the same registration and produced a lossless audition.
This does not establish speaker identity or expressive cloning.

The Library can now restore a portable audio pack without overwriting an existing
asset. For an authorized reference, it can measure duration, sample rate, channels,
peak and silence locally. The user can grant or revoke model inspection for that
one reference in the current session. Neither action registers a cloned voice.

Library retention requires a fresh preview and exact confirmation. An Ubuntu
Firefox test moved one aged Studio output to Trash and restored it. Retention
never purges, changes model storage, or runs in the background.
An isolated Firefox 159 run inspected a reference with model tools disabled.
The microphone selector also passed a Firefox test with simulated device changes.
The next capture uses the system default if the selected input disappears.

The Audio Library can measure peak and RMS locally without uploading the clip.
The user selects a browser worker or an available WebGPU adapter. Failure on
the selected target does not switch execution to another target. This is clip
analysis, not browser speech inference or a native desktop worker.

## Unresolved inputs

The test VM has a local Qwen3:4b CPU endpoint, as recorded above. That protocol smoke
test does not qualify the production checkpoint or serving configuration. The
production LLM base URL, exact model ID, authentication method, structured-output
support, and response speed remain unspecified. Do not embed an invented endpoint
or credentials in the package. The published source contains no live endpoint or
qualified production model configuration.
- The CT582 test endpoint has working LAN HTTPS. Trust on the Windows client is unverified.
- Human voice/style ratings and preferred assistant/reference voice are not recorded.
- Cloning quality, CPU STT quality/latency, sustained browser playback, long idle tests,
  double-talk behavior and complete cancellation remain to be measured.

## Next implementation step

Keep the existing QEMU VM and CT582. A pristine Ubuntu 24.04.5 VM installed
`85a2377` directly from GitHub with an empty guest-local model store. The same
guest repeated the install, updated to `cb077a4`, recovered from a failed candidate,
rolled back and reinstalled. Config, state and model sentinels survived uninstall.
A headed Firefox run on `2440b76` completed a known-speech
turn using real STT, the VM's local protocol-test LLM, Radeon TTS and virtual output.
Generation through playback took 27.098 s. See [measured stages](docs/VALIDATION.md).
Repeat with the qualified production checkpoint. Keep Windows listening separate.
Voice Laboratory supports revisioned persona preferences and a private speech-only
dictionary. A persona binds to a saved profile revision, not to a new model or a
cloned voice. Continue the separate clone, tool, scene and physical listening gates.

## Continuation checkpoint, 2026-12-12

The isolated Ubuntu VM passed 429 tests with 2 skips and validated a 183-file manifest. `scripts/package.py` excludes `.audit/`, which contains private acceptance evidence. A test now waits for asynchronous generation cleanup before asserting release. Two intermittent Firefox tests passed on rerun, but the full suite still has unexplained flakes. See [validation evidence](docs/VALIDATION.md). Production LLM qualification, GPU cleanup across lifecycle operations, Windows/Firefox trust, physical audio and listening remain open.

## Unicode request-size correction, 2026-12-15

The focused Unicode-history regression passed in the isolated VM. Package validation passed 430 tests, with 2 skipped, and verified an 181-file manifest. It checked 88 Python files, 4 Bash scripts, 15 JavaScript files, 14 JSON files, and 48 Markdown link sets. See [validation evidence](docs/VALIDATION.md).
The reviewed changes are published on [draft PR #4](https://github.com/Geeboh/VoiceChat/pull/4), which remains open. M1 remains open because CT582 has no configured production LLM endpoint, and the VM's only advertised model, `qwen3:4b`, is not C11-qualified.

## Continuous-turn over-limit regression, 2026-12-16

The integrated Firefox regression found that an utterance exceeding the PCM
segment limit was incorrectly dispatched as a partial turn. The controller now
discards buffered audio until end-of-silence before accepting another turn.
Three continuous-turn browser tests passed in the Ubuntu 24.04 VM on
`4919bdbca8c4aa402cb715c4ba44542f897c25ae`. The focused STT and package privacy
tests also passed. The final Ubuntu VM validator passed 435 tests, with 2 skips,
and verified a regenerated 181-file manifest. Production-model qualification,
full cancellation, physical audio, Windows/Firefox trust and target GPU lifecycle
gates remain open.
See [validation evidence](docs/VALIDATION.md).
