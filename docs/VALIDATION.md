# Validation record and its limits

## Published update recovery and data preservation

The disposable Ubuntu 24.04 VM resumed an interrupted install from GitHub. Both the
bootstrap URL and `--ref` selected `fb7fb472b38b934ca54f6e9dce7ab46661737abb`.
Repeat install succeeded. Updating from `ff563b5c7b2712a78194989da933fc016789681c`
to `fb7fb47` preserved the test data.

A separate update verified the `ff563b5` source and passed its application self-check.
A candidate-specific systemd pre-start failure then forced the update to return
nonzero. The installer restored `fb7fb47`. Doctor reported verified source, an
active service and healthy HTTP. Explicit rollback subsequently selected `ff563b5`.
Hashes of config, state, audio, the test certificate and its private key matched
across uninstall. Reinstall of the same `fb7fb47` GitHub revision exited zero.
These are service lifecycle results, not a pristine install, HTTP readiness timeout
test, physical GPU cleanup measurement or listening result.

## One native API conversation turn

A temporary application in the isolated Ubuntu VM sent known speech to CT582 CPU
whisper.cpp, submitted the verified transcript to local `qwen3:4b`, and synthesized
the resulting spoken text with the separate delivery instruction on CT582 Radeon
CustomVoice. All three application requests returned HTTP 200.

| Stage | Observation |
| --- | --- |
| Transcription | Expected transcript matched in 1.387 s |
| Local chat | Valid two-field reply in 10.047 s with JSON-object output and `reasoning_effort: "none"` |
| Synthesis | First PCM at 3,707.73 ms; transport completed in 5.442 s; 384,000 bytes, 8.0 s at 24 kHz mono s16le |

With reasoning effort omitted, an earlier request returned HTTP 400 for malformed
model output. It did not reach synthesis. This single successful API turn does not
establish repetition, audible latency, browser playback or C11 model qualification.
The measured test did not change the installed CT582 application's LLM configuration.

## Firefox segmented-turn fixture run

Firefox 159.0 in the Ubuntu VM rendered delayed segments to a simulated PulseAudio
sink. Stop marked playback incomplete; the next request played. The explicit-turn
fallback rendered and a backend 502 did not expose the fixture's private error text.
This used fixture backends, loopback HTTP and the browser's normal policy. Nobody
heard the output. Chromium with its sandbox explicitly enabled refused to launch
on this VM; a run without that protection is not acceptance evidence.

## Native diagnostic archive

The collector ran against the installed CT582 application without optional logs
or Vulkan enumeration. The private ZIP had mode `0600`. Offline analysis reported
healthy application liveness, no configured LLM, and `NOT_EVALUATED` acceptance.
The initial analyzer also counted the `not_requested` Vulkan section as captured.
That section is not device evidence. A successful enumeration still does not prove
hardware inference.

## Local integration checkout, 2026-12-10

The existing Ubuntu 24.04 KVM guest passed 270 unit and fixture tests with no skips,
including cases for generation cancellation, native tool-call correlation, HTTPS and
diagnostic archive analysis. The offline catalog validator checked 99 contracts and
21 manual topics. These tests did not exercise a physical microphone or qualify an LLM.

The first run failed one key-ownership fixture with the guest user's `0002` umask.
The fixture now creates each private parent with mode `0700`, so the original assertion
reaches the unmanaged target. Production permission checks did not change.

On the earlier `28c91368de2458e49bcdd14bb2422bbf09008b26` release, VM records show
repeat install, update from `8a9dc35095d0a2eac4f5163d2edf0f8acc124dee`, explicit
rollback, preservation-checked uninstall, reinstall, and restoration of the
pre-uninstall snapshot. The retained-configuration reinstall was not a pristine
install. A nonexistent candidate returned 404 before switching releases; that was
not restoration after candidate health failure.

## Proxmox compatibility remediation, 2026-12-10

The owner supplied actual Proxmox output showing two compatibility failures in
`b6ee04a4cf2e4b84de67b45abeab62e5c178a38d`: `pveam available` included an architecture
column after the template filename, and the raw container description was stored as
`#VoiceChat bootstrap <identity>` while `pct config` returned an encoded trailing newline.
The first failure occurred before creation. The second occurred after extraction but
before the create-completion checkpoint. Private state, identity, storage and the
guest were retained; the owner later reported successful recovery and `ready_for_omp`.

| Evidence | Recorded result | What remains separate |
| --- | --- | --- |
| Actual owner-reported CT582 handoff after compatibility recovery | Packages, account, SSH configuration/service, LAN address, model-store and physical render/Vulkan access passed | First authenticated OMP-client login, native TTS/STT, GPU performance and physical Windows/Firefox/listening |
| Prior published source `b6ee04…` | [Isolated VM run](https://github.com/Geeboh/VoiceChat/actions/runs/48450314537): 202 tests, no skips; 119 manifest entries, catalog/manual validation and source ZIP creation passed | These older fixtures missed the two actual Proxmox output formats |
| Corrected source `c3bfb29e9ffd729933cab46050c89082e3584373` | [Isolated Ubuntu VM run](https://github.com/Geeboh/VoiceChat/actions/runs/48454088154): 235 tests passed, zero skips; 120 manifest entries, source/link checks, catalog/manual validation and source ZIP creation passed | A fresh actual Proxmox run of the corrected source has not been claimed |

The owner confirmation does not retroactively make the original launcher defect-free.
Regression inputs retain the observed output shapes with synthetic identities; public
source contains no live private key, host-key entry, guest address or diagnostic archive.
The corrective run reported VM platform `microsoft`. Its 33 added regression methods
include 14 launcher tests using actual Bash/Python helpers and pseudo-terminals with
a simulated Proxmox API, and 19 provisioner tests for template/config formats, retained
state, source migration and refusal cases. All execution and packaging occurred in
the isolated VM; source authoring and manifest hashing did not execute the application.
The corrected launcher prompts with the next free cluster VM/LXC ID, preserves explicit
IDs for automation, and requires the original ID on resume. The working CT582 is not
recreated or modified by this source remediation. M1 remains open.

## GPU target launcher added 2026-12-10

The automatic-key follow-up addresses the owner's failed manual-copy step: the
launcher now creates/reuses a dedicated key inside the selected running OMP client,
exports the public half, and carries verified client identity metadata into the
handoff. Preview remains free of client-key mutation. Keypair generation/derivation,
recovery, mismatch refusal, export preservation and resume identity are covered by
isolated-VM regression checks. The later owner handoff above records actual client-key
preparation separately; authenticated client login remains pending.

The new host launcher and optional SSH handoff stage are based on published integration
`28c91368de2458e49bcdd14bb2422bbf09008b26`. They add public-key validation, frozen SSH
identity in the saved plan, owned guest account/configuration, effective authentication
and sudo checks, real render/Vulkan and scoped store probes, private stage logging,
bounded root-owned handoff reports and current-readiness refresh on resume.

Source/fixture tests for these changes run in the isolated CI VM. Record the exact
published commit's CI result for counts. No project program, package build or test
is run in the source-authoring environment. The later owner handoff records actual
Proxmox creation/access after compatibility recovery. First authenticated OMP client
connection and native Radeon synthesis remain pending. The owner's explicit GPU-LXC
request changes the permitted target; authorization alone is not test evidence.

This repository contains a runnable **bootstrap/application foundation**, with a documented route to the complete conversational product. Validation separates repository checks, isolated Ubuntu 24.04 VM acceptance, historical RX 5700 XT evidence, and production/physical target acceptance. None substitutes for another.

## Latest published and owner-reported checkpoints

These records describe historical checkpoints before the integration branch was
published at `28c91368de2458e49bcdd14bb2422bbf09008b26`. Keep their original evidence
scope; the merge does not repeat their runtime checks:

| Snapshot | Evidence | Scope |
| --- | --- | --- |
| Published feature `13ccba2d60a4ca4568f247e55fb1c7d7c31ec4ec` | [GitHub VM run](https://github.com/Geeboh/VoiceChat/actions/runs/48260519427): 144 tests passed, zero skips; catalog/manual check, complete 108-entry manifest and source archive passed | Source/fixture validation in an isolated Ubuntu VM; no native speech/GPU or physical browser claim |
| Owner-reported OMP `90484be`, `7d84de9`, `aca8127` | 2026-12-09 report: 133 tests passed, 92-file manifest, trusted-HTTPS Chromium with synthetic microphone, actual local Qwen3:4b chat, fixture STT/TTS and audio save/export/Trash/restore | Reported T6 browser checkpoint; commits and underlying evidence not independently reviewed in this published tree |

GitHub did not resolve `aca8127` in Geeboh/VoiceChat at the handoff check. Do not add these counts, overwrite the active OMP work, or treat a fixture-backed browser pass as native speech/listening acceptance. The reported QEMU VM was deliberately left running; inspect its actual state before reuse.

M1 remains open. Actual application install/update/rollback/uninstall and CPU STT can proceed in the isolated VM without the Radeon. Physical GPU exposure must be observed; Windows/Firefox LAN, physical audio, and listening remain separate gates. The reported Qwen3:4b endpoint is not automatically qualified under C11.

## Voice-tools and scene extension

This extension adds an offline catalog/manual helper, 17 authored regression tests, 99 operation contracts, 128 preset specifications, schemas, and implementation plans. The helper reads documentation and exports schemas; it has no live tool dispatcher, audio processing, network, subprocess, or backend execution path.

General source/package checks and destructive lifecycle tests run in an isolated VM. The owner's later GPU-target request permits native preparation and inference/integration testing in that new LXC. The CI workflow checks its VM environment before source/fixture validation, validates the catalog/manual mapping, and builds the source archive there. No new application build or test was executed in the source-authoring container. CI covers automated checks only; actual tools, cloning/refinement, scenes, GPU/browser rendering, and listening acceptance remain unimplemented or pending as their work plan states.

The first extension CI run at commit `d521404182efc66459f59afb59bd3a85be6adc88` confirmed an Amazon VM and completed 144 tests with 9 FFmpeg-dependent skips (135 passed). The 99-contract/two-manual structural check and source ZIP build also passed: [recorded run](https://github.com/Geeboh/VoiceChat/actions/runs/48254775468). The workflow now explicitly installs FFmpeg inside the VM so those existing audio tests execute on subsequent runs. Use the exact published commit's CI result for its final counts; the earlier run does not certify a later revision.

The earlier 127-test record belongs to the original bootstrap. Do not count its historical authoring environment as satisfying the newer VM-only policy retroactively.

## Checks included in the repository

```bash
python3 scripts/package.py --manifest
python3 scripts/validate_package.py --run-tests
python3 scripts/package.py --check-manifest
python3 scripts/package.py --output-dir dist
```

Regenerate the manifest only after reviewing the intended edits. A CI checksum
failure is not a reason to update hashes without understanding the source change.
While editing, `validate_package.py --skip-manifest` checks the current source
without pretending it matches the published package.

The validator checks Python AST syntax, Bash syntax, JavaScript syntax with Node
when available, strict JSON parsing/duplicate keys, local schema references,
ordinary Markdown file/heading links, and complete source-manifest coverage.
Its JSON checks are **not a full JSON Schema validation engine**. Remote links
are not fetched by the offline validator. The Python test suite runs only when
the preceding source checks pass.

The CI workflow runs on GitHub's Ubuntu 24.04 runner with read-only repository
permissions and no persisted checkout credentials. Its `actions/checkout` revision
was verified from the project's official `v6` ref on 2026-12-09 and pinned to
`d23441a48e516b6c34aea4fa41551a30e30af803`; its [action definition](https://github.com/actions/checkout/blob/d23441a48e516b6c34aea4fa41551a30e30af803/action.yml)
declares Node 24. CI validates source/tests and builds a source ZIP. It does not
provision an LXC, execute installation as root, synthesize real model audio, or
publish a signed binary release.

## Test coverage

| Area | Concrete coverage | Boundary |
| --- | --- | --- |
| Application | API/authentication, direction parsing, assets, and backend fixtures in `tests/test_app.py` | Fixture responses do not establish an actual LLM/TTS's behavior |
| Lifecycle | Complete manifest, archive path traversal/links, existing-group reuse, private umask, candidate isolation, failed-health rollback, occupied-port refusal, owned-service cleanup, data retention | APT/account/systemd mutations use mocks and temporary paths |
| Proxmox | Template columns/cache validation, raw-comment/encoded descriptions, saved identity/plan checks, config drift, mount/device/GID expectations, subordinate grants, durable create receipt/reconciliation, early source-upgrade refusal boundaries, scoped child umask, manifest-only payload | No host, storage volume, or CT was created by these tests |
| GPU launcher | Actual Bash/Python selection helpers through a pseudo-terminal: Enter/default, custom/invalid input, EOF, JSON int/string, API failures, explicit headless ID, resume/upgrade guards and target-specific paths | `pvesh` is a fixture; this is not cluster reservation or actual Proxmox creation |
| HTTPS | Candidate-before-active validation, exact origins/token preservation, certificate/key/unit/config restoration, resumability, unowned/symlink refusal | Caddy and systemd are mocked; Windows trust and actual microphone use remain separate |
| Native runtime setup | Pinned sources/model metadata and preparation/launcher guards, where covered by runtime/STT fixture suites | Native builds and physical GPU inference are not run in this environment |
| Source packaging | Excluded recordings/weights/secrets/caches, complete hashes, changed/new-file detection, unsafe path/version rejection, ZIP readback, deterministic archive bytes for unchanged input under one runtime, link/schema-reference checks | Exclusion rules do not replace reviewing source for accidentally pasted secrets |

## Recorded integrated result

On **2026-12-09**, the final reviewed source passed package validation in the isolated
Ubuntu 24.04 VM:

```text
python3 scripts/package.py --check-manifest
python3 scripts/validate_package.py --run-tests
Manifest verified: 91 source files
Ran 130 tests in 30.323s
OK
unittest_exit_code: 0
```

The previous validation run covered 34 Python files, 3 Bash scripts, 8 JSON files,
34 Markdown link sets, and 91 manifest files. Node.js 18.19.1 ran JavaScript syntax
checks and the browser-callback regression. This predated the WebM fix and separate
browser run; native deployment, GPU, and browser acceptance were not included.

The suite includes real local HTTP/TCP restart tests, a Node callback regression
for browser capture sequencing, real FFmpeg asset conversions, and temporary
filesystem tests. Root account, APT, systemd, Caddy, Proxmox, and native-build
operations use fixtures/mocks. In particular, the new regressions check restart
after TCP `TIME_WAIT`, immutable-release bytecode contamination, and lock-scoped
TTS preparation preconditions. A JavaScript callback test is not a real browser
microphone or speaker test.

GitHub CI runs the same checks independently after publication; the local result
above is not a claim about the later CI outcome. Individual test files are the
executable evidence; do not promote a fixture pass into hardware certification.

## Source archive behavior

The source archive contains the complete manifest-covered code, tests, prompts,
configuration templates, schemas, and documentation. It excludes `.git`, caches,
build/output folders, local state, model weights, common audio formats, private
keys, and live configuration. A tracked file that the package intentionally
excludes is an error: otherwise GitHub's source archive and the bootstrap
manifest would disagree.

`dist/` receives the ZIP, a provenance JSON receipt, and `SHA256SUMS`. The ZIP uses
fixed entry timestamps and permissions for repeatable bytes from unchanged input
under the same compression runtime. The separate receipt records generation time,
archive bytes/hash, manifest hash, version, and any available Git revision.

A dirty or unversioned worktree is labeled as such. A bootstrap revision marker
is recorded as a marker, not an independent attestation. The archive never embeds
an invented commit SHA or a self-referential checksum. A source package is not a
signed release and contains no pretrained models.

## Earlier workspace evidence (2026-12-09)

On 2026-12-09, package validation in the isolated Ubuntu 24.04 VM verified 92 source files and passed all 133 tests. It checked 34 Python files, 3 Bash scripts, 1 JavaScript file, 8 JSON files, and 34 Markdown link sets. This package-validator command did not run browser acceptance, GPU tests, or native deployment; separate browser evidence follows.

The development workspace runs inside an LXC with QEMU 8.2.2, `qemu-img`, `cloud-localds`, `/dev/kvm`, and `/dev/dri/renderD128`. It has 16 effective CPUs and no observed cgroup memory/PID cap. The Navi 10 GPU is bound to `amdgpu` and accessible to root. The Ubuntu 24.04 cloud image SHA-256 matched `04e8f2461a16a44e78a370284471f29616cdd9baf1893df25807b71f985b6c94`. The VM booted with 8 vCPUs and 16 GiB RAM. Cloud-init completed and the VM shut down cleanly. The `pristine-cloudinit` qcow2 snapshot exists. The guest has no `/dev/dri`.

The VM has Ollama 0.40.21 and Qwen3:4b. Authenticated Playwright Chromium submitted a browser turn over locally trusted test HTTPS to the current source checkout. The Ollama config used `http://127.0.0.1:11434/v1`, JSON response format, `reasoning_effort=none`, and a 256-token limit. `/api/chat` returned HTTP 200 with `spoken_text` and `delivery`. The browser rendered the answer and showed the delivery note separately.

The browser captured a synthetic-tone MediaRecorder WebM and sent it to a loopback STT fixture. The fixture returned its fixed transcript. Loopback TTS returned 24 kHz s16le PCM. Chromium consumed the response and reached `Ready to listen`. The browser saved generated speech, downloaded a WAV that decoded as mono 24 kHz 24-bit PCM, moved the asset to Trash, and restored it. These checks do not establish real STT/TTS inference, physical microphone or speaker use, or subjective audio quality.

For this earlier checkout, the installed app was not updated. Its config had an empty STT `base_url` and a TTS endpoint at `127.0.0.1:8080` with no matching listener or service. Later CT582 results are recorded below.

A source archive install succeeded in the VM, but the archive came from the local checkout, not a fresh GitHub install. The VM has no `/dev/dri`; the host GPU remains bound to `amdgpu`, and bare-metal PCIe/VFIO passthrough was not established. Venus paravirtualized Vulkan is a separate profile, not PCIe passthrough acceptance. No GPU inference, runtime benchmark, or Vulkan summary is established. Host `vulkaninfo` is unavailable. Historical RX 5700 XT measurements remain in [the verified baseline](VERIFIED-BASELINE.md).

## CT582 native inference (2026-12-10)

The authenticated session used the pinned CT582 SSH host key. The guest returned
`uid=1000(omp) gid=1001(omp) groups=1001(omp),1000(host-data),993(render)` and
hostname `voicechat-582`. The native tests ran in the authorized guest, not the
isolated application VM.

`/dev/dri/renderD128` was `root:render` mode `0660`. PCI `1002:731f` was AMD Navi10
RX 5700 XT on `amdgpu`. RADV Mesa 25.2.8 enumerated the Radeon and llvmpipe. The TTS
runtime selected the Radeon with `MESA_VK_DEVICE_SELECT=1002:731f!`.

TTS source revision was `2edb35f87b709a070b2d5379f77e5c52a1daa585`; ggml revision was
`ef4555b7aede4467a5de803b103615e0a5f30dd8`; model revision was
`b7ee2e8c7459c3bea99da23e3d178125a7d1713c`; binary SHA-256 was
`4fced9454c96b6b43d702bfd9091fb2bbc4dd0a8d62101faa51650f880311f2b`. Qwen3-TTS
1.7B CustomVoice Q8_0 and its 12 Hz codec generated 24 kHz mono PCM. Cold first PCM
took 3,677.32 ms for 5.76 audio seconds, with RTF 0.88416. Warm instruction changes
returned first PCM in 55.82–71.63 ms, with RTF 0.2128–0.2187. A 40.8-second utterance
returned first PCM in 100.161 ms, with RTF 0.213952. Cancellation closed the stream,
and the immediate next request completed. Seven lossless FLAC auditions remain in
`/var/lib/voicechat/gpu-acceptance-20261210T033842Z/`; no human listening ratings
were recorded.

CPU whisper.cpp source revision was `45acbbae461c975622bdb6093176b6ddabd1b9ff`;
model revision was `5359861c739e955e79d9a303bcbc70fb988958b1`; runtime used four
threads. Known speech produced the expected transcript in 0.958 seconds. During
concurrent GPU TTS, STT completed in 1.016 seconds and TTS returned HTTP 200 with
1,578,240 PCM bytes. Idle whole-device memory readings were stable at 0, 5, 10, and
15 seconds. Stopping and restarting only `voicechat-tts` restored its health.
Whole-GPU GTT changed from 2,889,908,224 to 13,930,496 bytes; VRAM remained
11,681,792 bytes. These counters do not identify per-process usage.

Evidence files remain private in `/code/voicechat-test-vm/ct582-gpu-preflight.log`,
`ct582-native-inference.log`, `ct582-native-runtime-evidence.log`,
`ct582-concurrent-stt-tts.log`, and `ct582-idle-residency.log`. Worker shutdown
evidence remains at `/var/log/voicechat/gpu-worker-shutdown-20261210T040702Z.log`
inside CT582. The VM still has no GPU device.

CT582's installed LLM fields were empty during these probes. A later HTTPS setup using
`default_sni` for the IP origin passed CA-verified `/health` (200), unauthenticated API
(401) and untrusted-origin (403) checks from CT580. The app, STT and TTS listeners
remained loopback-only. These checks do not establish physical playback, the production
LLM requirement or Windows trust. The timing comparison with `VERIFIED-BASELINE.md` is
uncontrolled and does not establish a speedup.

Fifteen fresh workers produced thirty FLACs in a rotated short-text comparison.
Each worker used the same pinned runtime, Ryan preset, text and seed. Each ran
one first request and one warm request. All files decoded as 24 kHz mono.

| Vulkan profile | Warm first PCM, median (ms) | Warm RTF, median |
| --- | ---: | ---: |
| Default | 54.699 | 0.213461 |
| Memory priority | 54.342 | 0.213534 |
| Graphics queue | 53.866 | 0.216014 |

Neither option improved warm synthesis enough to change defaults. First requests
were not comparable across workers. Device-wide peak VRAM was 2,846,441,472 bytes.
The utilization counter returned `EBUSY`. This comparison did not measure per-process
VRAM, GPU compute-stop latency, lifecycle cleanup, or listening quality.

A separate native API replay used CPU whisper.cpp, the temporary local
`Qwen3.5-4B-Uncensored-HauhauCS-Aggressive-BF16` candidate and Radeon TTS.
Known-speech transcription took 1.159 s. Turn two sent the preceding exchange as
history without repeating STT. Both replies round-tripped through FLAC with
identical PCM. These are server measurements, not time to first audible speech.

| Turn | Chat (s) | TTS first PCM (ms) | Audio (s) | API elapsed (s) |
| --- | ---: | ---: | ---: | ---: |
| Known speech | 21.491 | 3844.012 | 12.00 | 28.987 |
| Follow-up | 11.423 | 4189.361 | 7.52 | 17.339 |

No production LLM configuration changed. The replay did not qualify the checkpoint,
assess whether its follow-up was correct, or exercise browser playback.

On Ubuntu 24.04, Firefox 159 ran the framed generation browser check with fixture
backends and a private simulated sink. It scheduled 19,200 PCM bytes, stopped an
interrupted generation, and completed the next request in 1.014 s. Taking the
context offline during a pending simulated microphone request discarded it. The
browser reconnected without requesting the microphone again. Explicit-turn fallback
scheduled 9,600 PCM bytes. Saving a generated clip, exporting a pack, and importing
it into a separate library preserved its displayed title. The separate pack
contract tests checked audio hashes. No microphone or listening acceptance is implied.

Firefox 159 also uploaded an authorized test reference and displayed its measured
24 kHz sample rate with model tools disabled. Local inspection did not grant the
model access. A separate Firefox run with simulated device enumeration verified
input selection, refresh failure, removal messaging and system-default fallback.
The capture callback tests verified track release and suppression of stale audio.
These runs did not use a physical microphone.

Firefox 159 exercised peak/RMS analysis in a browser CPU worker, cancellation,
the input size limit and refusal of an unavailable WebGPU target. No clip was
uploaded. This run does not establish WebGPU execution on a physical GPU.

A headed Firefox 159 run used the normal permission dialog and a virtual microphone
playing known speech. Real CPU STT returned the expected transcript, and the browser
submitted it to the local model. Radeon synthesis returned PCM and the output
monitor recorded nonzero samples. Firefox then reported `Error in input stream`;
Save stayed disabled. This run on source receipt `3d1c443a69ec9b4d27450f2791b9769930b65754`
did **not** pass playback completion. An HTTP 200 and nonzero audio are insufficient.

A subsequent run used the published source `2440b762c08043dacd7d11ac0c4a0ba9dbc0260c`.
Headed Firefox 159 granted microphone access to the VM's virtual input. CPU
whisper.cpp transcribed the known speech in 1.233 s including HTTP. The VM's local
`qwen3:4b` returned one framed segment and a `complete` event. CT582 Radeon TTS
returned its first PCM in 3.654 s and delivered 11.04 s of audio in 5.894 s
(transport RTF 0.5339). Firefox reached “Ready to listen”, enabled Save, and the
virtual output monitor recorded a nonzero peak of 18368. Generation through
playback took 27.098 s. This is one successful virtual-audio turn, not a physical
listening result, a sustained latency distribution, or production LLM qualification.

Firefox 159 also restored a saved profile as revision `r3`, selected its voice,
stopped and resumed a two-paragraph Studio job, and exported 9,600 mono FLAC
samples at 24 kHz. The test added and removed a licensed palette association
and loaded the resulting library asset in the scene mixer. This run used a
local speech fixture. The separate Firefox mixer test measured stereo samples
and distance attenuation and checked cancellation of a pending asset fetch.
Neither test establishes audible identity or native synthesis quality.

### GitHub installation and interrupted installation recovery

A disposable Ubuntu 24.04.5 overlay started with no `/opt/voicechat` and no
VoiceChat dependency cache. The bootstrap URL and `--ref` both pinned
`0942a9be50119dbe2a82ca74c3e9850237ad7213`. Source verification passed.
APT downloaded 153 packages, but package configuration exceeded its one-hour
deadline. On the same guest, `dpkg --configure -a` finished the six pending
packages and triggers in 90.26 s. The same-SHA retry finished in 22.05 s.
This was recovered installation, not an uninterrupted fresh-install pass.

Repeat installation and the pinned update to `2440b762c08043dacd7d11ac0c4a0ba9dbc0260c`
passed. A guest-only pre-start failure on a verified candidate caused bootstrap
to return 1 and restore the healthy prior service. Explicit rollback, uninstall
and reinstall preserved hashes for config, state and model-store sentinels.
The final service was active at `2440b76`, web health was `ok`, `dpkg --audit`
was clean and the injected override was absent. The overlay shut down and the
base image hash did not change. No GPU or production array was used.

### Saved personas and speech-only pronunciation

Firefox 159.0 in the isolated Ubuntu VM activated and deactivated a saved
persona. The conversation request contained its preference only while active.
The dictionary changed the text sent to fixture TTS, not the displayed reply.
The same run stopped and resumed a Studio job, played the resulting library
asset in the palette and scene, and exported mono FLAC at 24 kHz. Playback used
a private null sink. This does not establish audible pronunciation or identity.

### Native optimizer and pristine installation

CT582 ran three disposable workers against the pinned Radeon CustomVoice runtime.
Each profile made eight synthesis requests. The first-PCM measurements below start
at HTTP submission to an already loaded worker; they exclude model-load time.

| Profile | First short request | Warm short request | First request after 60 s idle | Warm long RTF (two requests) |
| --- | ---: | ---: | ---: | --- |
| Baseline | 78.82 ms | 49.51 ms | 3650.31 ms | 0.2152, 0.2102 |
| Memory priority | 76.80 ms | 51.17 ms | 4355.29 ms | 0.2108, 0.2103 |
| Graphics queue | 76.94 ms | 53.65 ms | 3976.21 ms | 0.2168, 0.2132 |

All three profiles identified the Radeon, returned nonzero PCM, and completed
a new request after client cancellation. GPU activity counters covered the
whole device. Concurrent CPU whisper.cpp requests returned HTTP 200 in
0.934–1.021 s; this particular matrix did not score their transcripts.
Neither option improved both timing measures on every comparable sample.
The runner skipped the combined profile and left the production settings alone.
It did not measure a CPU TTS profile, physical output, or the time at which
upstream computation stopped. Service PIDs survived the disposable worker runs.

A separate pristine Ubuntu 24.04.5 VM installed
`85a2377c45ae47c06ed0e7f446f88de766e035f4` uninterrupted from GitHub, using
that SHA in both the bootstrap URL and `--ref`. Its `/opt/models` was guest-local
and initially empty. Doctor verified the source; systemd reported active and
enabled; the configured loopback `/health` returned `ok`; `dpkg --audit` was
clean. This checks installation, not inference. A different run without the
model-store directory failed explicitly before starting the service.

The pristine guest then repeated the install and updated to
`cb077a4deb5759e733eddf00e41371a73b061c0e`. An injected candidate-only
service startup failure occurred after source and static verification. The
updater restored the previous healthy service. Explicit rollback returned to
`85a2377`. Uninstall and reinstall preserved the config and guest-local state
and model sentinel hashes. The first reinstall refused a root-owned test
directory; correcting that directory for the service account allowed the retry.
No production mount, model inference, or GPU participated in this lifecycle test.

Firefox in the Ubuntu VM played two checksum-verified blind audition fixtures
and kept the clip mapping hidden until review submission. It rejected a checksum
mismatch and invalid ratings, exported the review locally, and stopped an in-flight
audio fetch. Automated form input tested the workflow; it is not a listener rating.

### Continuous capture, conversation snapshots and Base protocol

On Ubuntu 24.04, Firefox 159.0 exercised continuous capture and interruption
with synthetic WebAudio input. Separate conversation tests covered stale
requests, version-1 migration, metadata-only search, JSON download and removal
of a deleted snapshot from the working file and its local recovery copy.

An integrated Firefox run listed fixture LLM models, registered a consented
Base reference, auditioned new text, verified 32 fixture PCM bytes at playback
completion and removed the voice. The Studio export contained 9,600 mono FLAC
samples at 24 kHz. Separately, the VM's configured local model endpoint listed
`qwen3:4b`. These checks do not establish physical playback, native Base
synthesis, speaker identity or production model qualification.

Firefox 159 also reviewed an aged Studio output in an isolated library. The
test used a real completed job and changed only its fixture creation time. The
Library required exact confirmation, moved the reviewed ID to Trash and
restored it with its original checksum. This test used a private virtual sink.

The VM's model inventory reported Ollama `0.40.21`, `qwen3:4b`, `Q4_K_M`,
and manifest digest `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`.
This is an inventory result, not an owner-reviewed model declaration.

### CT582 native Base audition

A separate loopback worker reused the pinned binary and codec. The Base talker
was absent from cache; preparation downloaded and verified 2,079,448,256 bytes
against SHA-256 `4b9a33a236908dd9435a42f7a396e38038329d053b704342a6413c08544c4fda`.
The worker ran as `voice` and reported `Vulkan0` on `AMD Radeon RX 5700 XT
(RADV NAVI10)`. A machine-generated spoken reference registered successfully.
New text produced 99,840 bytes of mono 24 kHz PCM (2.08 seconds). First PCM
arrived in 215.09 ms; the response finished in 0.647 seconds. Decoding the
private FLAC returned identical PCM.

| Device-wide counter (bytes) | Before | After synthesis | After worker shutdown |
| --- | ---: | ---: | ---: |
| Dedicated VRAM | 11,681,792 | 3,109,298,176 | 11,681,792 |
| GTT | 2,851,946,496 | 2,862,346,240 | 2,851,946,496 |

The probe removed only its test registration. Port 8082 closed. CustomVoice
and STT kept their original process IDs. The installed application was not
upgraded. This was a native Base protocol test, not a browser test, human
speaker comparison, style-control test or subjective listening assessment.

Two fresh Base worker processes then exercised the application registry on CT582.
The first registered one synthetic speech reference. The second started with an
empty runtime registry. `CloneStudio.start()` reconstructed the same voice and
synthesized 130,560 PCM bytes. The private FLAC decoded to the original PCM
SHA-256 `3c8d8228ce94b33bcbe626bb76e1035c9db33d126b1e35956919226e6b737efd`.
Deleting the clone preserved its source. Both workers stopped, port 8082 closed,
and the VRAM/GTT counters returned to the pre-run values in the table above.

## Acceptance still required

Use the [acceptance gates](ACCEPTANCE.md) and record separate evidence for each:

- **Isolated Ubuntu 24.04 VM:** repeat the pristine installation and preservation gates on the shipping revision. Installation and lifecycle evidence above applies only to the named revisions.
- **VM application integration:** The installed VM service uses local Ollama `qwen3:4b`. Its configuration lacks `serving_identity`, and its status endpoint exposes no model qualification. No qualification is recorded for this exact checkpoint and serving setup. Exercise additional chat scenarios, backend failure and recovery, and diagnostic completeness.
- **GPU profile:** CT582 measured the bounded Radeon profiles above. Per-process memory attribution, longer idle and contention sweeps, and GPU cleanup across application update, rollback and uninstall remain open.
- **Physical and deployment gates:** Windows/Firefox certificate trust, microphone, speaker, audio quality, listening, and actual Proxmox guest/device/mount/identity behavior. Simulated nested-Proxmox evidence remains labeled simulation.

M0 and M1 remain incomplete. M2 implementation is underway and has not passed its acceptance gates.

## Local M2 checkpoint and later CT582 probes, 2026-12-11

The local M2 checkpoint `d0c864f1f4c1a9963d5038c7d1ec0de64d028395` passed 43
`test_app.py` tests in 11.327 seconds. Its isolated Ubuntu 24.04 VM Firefox suite
passed 9 tests in 291.507 seconds. Two separate continuous-turn tests passed in
64.058 seconds. Logs remain under `/tmp/voicechat-diagnostics/`. These results
predate the native-acceptance merge and do not validate the combined source.

CT582's pinned Radeon service produced 188,160 bytes of 24 kHz mono PCM. First PCM
arrived in 0.338302 seconds. The request took 1.159561 seconds for 3.92 seconds of
decoded audio, an observed RTF of 0.296. This was one warm-service sample, not a
cold-start or sustained result.

A later probe used an already-warmed service. Its first request returned PCM in
4.106116 seconds for 5.76 seconds of audio. Two repeat requests returned first PCM
in 54.769 and 55.082 milliseconds, with RTFs of 0.213364 and 0.213690. A long
40.8-second utterance had 110.076 milliseconds to first PCM and 0.215472 RTF.
The client-disconnect probe closed after 1.026 seconds and 4.48 seconds of partial
PCM. It does not prove server-side cancellation.

One concurrent CPU STT and Radeon TTS probe completed STT in 0.927412 seconds.
Its transcript differed from the generated speech. TTS returned 5.76 seconds of
audio, first PCM in 3.644654 seconds, and 0.839468 RTF. The sample does not establish
human-speech accuracy or repeatable contention latency.

Restarting only `voicechat-tts.service` changed its main PID from 35337 to 0.
Device-wide GTT fell to 13,930,496 bytes and VRAM measured 11,681,792 bytes.
The service restarted and produced PCM in 56.094 milliseconds. These counters include
all GPU processes and do not prove per-process memory use. Update, rollback and
uninstall cleanup remain untested on CT582.

CT582 still had empty LLM `base_url` and `model` fields. No listener or qualified
uncensored checkpoint was available. The full real browser-to-STT-to-LLM-to-TTS path
remains open.

## Firefox continuation verification (2026-12-12)

The staged integration checkout passed all 9 continuous-app Firefox tests in the
isolated Ubuntu 24.04 VM. The run took 271.413 seconds. The test fixture used
synthetic capture and fixture STT, chat and TTS responses. It verifies Firefox UI
and protocol behavior, not real-backend integration or physical listening.
The log is `/code/voicechat-test-vm/t95-continuous-app-firefox-after-fixture-fix-20261212.log`.

The fixture sent two HTTP responses for each `/api/speak` request. The duplicate
response was removed before the focused tests and full suite passed. The focused
clone and consented-hands-free tests passed in 171.221 seconds.

The standalone continuous-turn Firefox file passed 2 tests in 126.331 seconds.
Its log is `/code/voicechat-test-vm/t95-continuous-turn-firefox-20261212.log`.

The installed VM answered authenticated status as VoiceChat `0.1.0-bootstrap`
with chat configured. Its `/etc/voicechat/config.json` selects Ollama `qwen3:4b`,
but has no `serving_identity`; `/api/status` exposes no qualification data. This
inventory did not run inference on that installed revision.

## Final VM validation and Firefox diagnostics, 2026-12-12

Package review found that the VM-generated manifest included `.audit/` paths, despite `.gitignore` excluding that private directory. `scripts/package.py` now excludes `.audit` from source packages. No private evidence content was published.

The first complete validation run found an asynchronous cleanup race in `test_unclaimed_segments_expire_and_release_generation`. The test checked generation removal before the producer thread finished. It now waits for `producer_done`. The focused regression passed 1 test in 0.508 seconds.

The isolated Ubuntu VM then passed `python3 scripts/package.py --manifest`, `python3 scripts/package.py --check-manifest`, and `python3 scripts/validate_package.py --run-tests`. The validator passed 429 tests with 2 skips in 203.127 seconds. It reported 89 Python AST checks, 4 Bash checks, 16 JavaScript checks, 14 JSON checks, 48 Markdown-link checks, and 183 manifest files. The log is `/code/voicechat-test-vm/t95-final-package-validation-3-20261212.log`.

A three-test Firefox diagnostic run failed clone-studio navigation and consented-turn playback waits. A repeat of those two tests passed in 95.973 seconds. The intermittent failures remain unexplained. The separate nine-test suite result above used fixtures, not real inference or physical audio.

## Unicode conversation request limit

The VM regression reproduced HTTP 413 on `/api/chat` and `/api/generations` with 20 history messages containing 2,000 emoji each. The UTF-8 JSON body measured 160,796 bytes. The shared 128 KiB request cap rejected it before route validation.

`Handler.post` now allows 512 KiB only for `/api/chat` and `/api/generations`. Other JSON routes retain the 128 KiB cap. The focused regression confirmed that `/api/chat` returned 200, `/api/generations` reached its strict-schema check and returned the expected 409, and `/api/retention/preview` still returned 413.

The isolated VM package validator passed 430 tests, with 2 skipped. It verified 88 Python files, 4 Bash scripts, 15 JavaScript files, 14 JSON files, 48 Markdown link sets, and an 181-file manifest.
The full test output remains in the private VM diagnostics directory.
The changes are published in [draft PR #4](https://github.com/Geeboh/VoiceChat/pull/4).

## Continuous-turn regression and integrated package validation, 2026-12-16

On integrated revision `4919bdbca8c4aa402cb715c4ba44542f897c25ae`, Firefox
reproduced an oversized utterance being sent as one partial turn instead of
discarded. The pre-fix case dispatched one turn where zero was expected. The
controller now rejects audio until the configured end-silence interval clears
the discarded-segment marker.

The Ubuntu 24.04 VM passed all 3 tests in `tests/continuous_turn_browser.py`
(`69.079 s`, exit 0). Controller SHA256 is
`17206e5ef26006ee20d0d9a028ac2cd97e205d17acc147b8af74e05d5d81bb27`; test SHA256
is `54bd50b9c27cc289544d401350d13a127d230bc827703fc88391dc8da4f1cfb2`. The
pre-fix and fixed logs are
`/home/ubuntu/.runtime/diagnostics/T237/overflow-test-before-fix-clean.log` and
`/home/ubuntu/.runtime/diagnostics/T237/continuous-turn-firefox-fixed.log`.

Focused STT and package privacy tests passed 10 and 14 tests respectively. The
final reviewed-source validator passed 435 tests, with 2 skipped. Manifest
generation and verification each reported 181 source files. The log is
`/home/ubuntu/voicechat-integration-review-T237/.runtime/diagnostics/T237/review-package-validation-final.log`.
The existing fixture and source tests do not qualify the production LLM,
physical audio, target GPU lifecycle or Windows/Firefox trust.

## Windows integrated backend candidate

The Windows port is based on published integration commit
`3d1a6a3d9b694554843145250f7b09d0fa70405f`. Dedicated Windows launcher
fixtures cover pinned downloads, rollback isolation, cloning profile, private
store persistence and authenticated backend routes. Native Windows tests
cover handle/reparse refusal, purge refusal and Job Object ownership; these require
a Windows runner. No native Windows compiler, driver, microphone, consented
clone synthesis or listening qualification has been performed in the hosted
Linux workspace. See [Windows](WINDOWS.md) for actual PC acceptance gates.

Hosted Linux regression: 444 tests passed, four Windows-only tests were skipped
in that run, and two Firefox DOM fixtures were excluded because the browser
binary is unavailable. An additional native ACL rejection fixture was added
after the run. Static source validation and manifest verification passed.

The attempted Chromium fallback also could not launch because its installed wrapper
points to a missing browser executable; neither browser test was executed.
After adding the fifth native Windows fixture, the focused suite ran 16 tests:
11 passed, five skipped on Linux.

## Windows prerequisite automation (2027-01-01)

The Windows launcher now resolves each Python application path independently,
refuses WindowsApps Python aliases, detects installed native tools, acquires
only missing packages through exact WinGet IDs, refreshes process discovery,
and verifies each result. Preflight remains read-only unless explicitly opted
in; non-install actions cannot invoke the package manager. Regression fixtures
exercise plan selection, idempotence, Python alias handling, package arguments,
missing Python bootstrap, explicit Python overrides and failure isolation in
Windows PowerShell 5.1 and PowerShell 7 without real package installs. The ACL
fixture uses the native PowerShell host's default module paths to avoid the
previous Windows CI Security module import failure. The actual vendor packages,
UAC/restart handling, physical Radeon and model/audio acceptance require desktop
qualification.

The first Windows CI run of the new prerequisite tests passed 75 assertions in
each shell. It exposed a separate false rejection of legitimate NTFS short-name
paths in asset storage. Canonicalization now verifies both original and resolved
path chains with reparse-point refusal and compares the deepest existing
ancestor by filesystem identity, while matching any nonexistent suffix. Fixtures
cover a new child of a plain Windows directory, existing junction refusal, and
clone/palette/application store startup. Linux path checks are unchanged.

Windows CI then identified an additional CPython/NTFS mismatch when creating
mode-0700 directories with the Windows-specific generated ACL. State-directory
creation now inherits exclusively from a verified private parent and verifies
the resulting child DACL before writing content. The junction and untrusted
ACL tests remain fail-closed; no extra trustees have been admitted.

## Windows runtime CLI probe (2027-01-01)

The owner's desktop completed the Vulkan Qwen build, including
`tts-server.exe`, then the installer rejected its help command's exit code 1.
At the pinned Qwen revision `2edb35f87b709a070b2d5379f77e5c52a1daa585`,
`tools/tts-server.cpp` calls `print_usage` (stderr) and returns 1 for the
unrecognised `--help`. At the pinned Whisper revision
`45acbbae461c975622bdb6093176b6ddabd1b9ff`, `examples/server/server.cpp`
explicitly prints help and exits 0. The installer now requires each role's
exact exit and expected usage signature, retains diagnostic output, and
refuses a receipt on unexpected output, error, timeout or corrupt staged
bytes. Regression fixtures exercise both roles, failure paths, and retry of
the existing incremental build and identical promoted executable. The
observed compilation is not evidence of Vulkan inference, model readiness,
clone synthesis or desktop acceptance; all activation checks remain mandatory.
