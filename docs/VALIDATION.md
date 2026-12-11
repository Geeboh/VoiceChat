# Validation record and its limits

This repository contains a runnable **bootstrap/application foundation**, with a
documented route to the complete conversational product. Validation separates
repository checks, isolated Ubuntu 24.04 VM acceptance, historical RX 5700 XT evidence,
and production/physical target acceptance. None substitutes for another.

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
| Proxmox | Saved identity/plan checks, config drift, mount/device/GID expectations, duplicate subordinate grants, early resume, ambiguous partial-create refusal, scoped child umask, manifest-only payload | No host, storage volume, or CT was created by these tests |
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

## Current workspace and evidence status

On 2026-12-09, package validation in the isolated Ubuntu 24.04 VM verified 92 source
files and passed all 133 tests. It checked 34 Python files, 3 Bash scripts, 1 JavaScript
file, 8 JSON files, and 34 Markdown link sets. This package-validator command did not
run browser acceptance, GPU tests, or native deployment; separate browser evidence follows.

The workspace runs inside an LXC with QEMU 8.2.2, `qemu-img`, `cloud-localds`,
`/dev/kvm`, and `/dev/dri/renderD128`. It has 16 effective CPUs and no observed
cgroup memory/PID cap. The Navi 10 GPU is bound to `amdgpu` and accessible to root.
The Ubuntu 24.04 cloud image SHA-256 matched `04e8f2461a16a44e78a370284471f29616cdd9baf1893df25807b71f985b6c94`.
The VM booted with 8 vCPUs and 16 GiB RAM. Cloud-init completed and the VM shut down
cleanly. The `pristine-cloudinit` qcow2 snapshot exists. The guest has no `/dev/dri`.

The VM has Ollama 0.40.21 and Qwen3:4b. Authenticated Playwright Chromium submitted
a browser turn over locally trusted test HTTPS to the current source checkout. The
Ollama config used `http://127.0.0.1:11434/v1`, JSON response format,
`reasoning_effort=none`, and a 256-token limit. `/api/chat` returned HTTP 200 with
`spoken_text` and `delivery`. The browser rendered the answer and showed the delivery
note separately.

The browser captured a synthetic-tone MediaRecorder WebM and sent it to a loopback STT
fixture. The fixture returned its fixed transcript. Loopback TTS returned 24 kHz s16le
PCM. Chromium consumed the response and reached `Ready to listen`. The browser saved
generated speech, downloaded a WAV that decoded as mono 24 kHz 24-bit PCM, moved the
asset to Trash, and restored it. These checks do not establish real STT/TTS inference,
physical microphone or speaker use, or subjective audio quality.

The installed immutable app release was not updated. Its config has an empty STT
`base_url` and a TTS endpoint at `127.0.0.1:8080`, with no matching listener or service.
No real STT/TTS inference was tested in that earlier VM run.

A source archive install succeeded in the VM, but the archive came from this local
checkout, not a fresh GitHub install. The VM has no `/dev/dri`; the host GPU remains
bound to `amdgpu`, and bare-metal PCIe/VFIO passthrough was not established. Venus
paravirtualized Vulkan would be a separate profile, not PCIe passthrough acceptance.
That historical VM run established no GPU inference or runtime benchmark.

## CT582 native inference sample, 2026-12-11

The authorized GPU guest `voicechat-582` was reached over strict SSH host-key
verification as `omp`; `sudo -n true` succeeded. The running native TTS service used
the pinned qwentts.cpp revision `2edb35f87b709a070b2d5379f77e5c52a1daa585`, ggml
revision `ef4555b7aede4467a5de803b103615e0a5f30dd8`, and Qwen CustomVoice model
revision `b7ee2e8c7459c3bea99da23e3d178125a7d1713c`. Both model files matched their
configured SHA-256 values. Vulkan selected `AMD Radeon RX 5700 XT (RADV NAVI10)`,
vendor `0x1002`, device `0x731f`, driver `radv`, through
`MESA_VK_DEVICE_SELECT=1002:731f!`.

One real local TTS request produced 188,160 bytes of 24 kHz mono s16le PCM. First PCM
arrived in 0.338302 seconds; request time was 1.159561 seconds for 3.92 seconds of
decoded audio, an observed RTF of 0.296. Lossless FLAC is retained privately at
`/var/lib/voicechat-gpu-test/native-acceptance-20261211/short.flac` in CT582.
The request proves GPU-backed inference on the selected service, not cold-start,
long-utterance, sustained, cancellation, residency, or cleanup behavior.

The CPU whisper.cpp service used revision
`45acbbae461c975622bdb6093176b6ddabd1b9ff`, model revision
`5359861c739e955e79d9a303bcbc70fb988958b1`, and a model matching its configured
SHA-256. It transcribed the generated TTS waveform in 0.841265 seconds.
Expected: “This is a real GPU test of the local VoiceChat speech service.”
Observed: “This is a real GPU test of the local voice chat speech service.”
The result differed in several words and does not establish human-speech accuracy.

At observation time, sysfs reported 11,681,792 bytes VRAM used of 8,573,157,376 and
2,889,908,224 bytes GTT used of 270,341,718,016. These are device counters, not proof
that model weights reside in dedicated VRAM. The configured local LLM endpoint and
model were empty, and no LLM listener was present in CT582. The complete real
browser-to-STT-to-uncensored-LLM-to-TTS path therefore remains unverified.
## CT582 native GPU matrix and worker restart, 2026-12-11

The pinned `run-tts-probe.py` (`b8b71a5a37b683249033fe0690b0b3429d8055fba4b87392a579081c24f7b742`) ran against the active native TTS service. The runtime was already marked warmed; this was not a cold-start measurement.

The first request returned PCM after 4.106116 seconds for 5.76 seconds of audio, with RTF 0.920226. Two identical warm requests returned first PCM in 54.769 and 55.082 ms, with RTF 0.213364 and 0.213690. Three changed delivery instructions returned first PCM in 55.105–55.656 ms, with RTF 0.212294–0.250376. The long request returned 40.8 seconds of audio, first PCM in 110.076 ms, and RTF 0.215472.

The cancellation probe disconnected after 1.026 seconds, after receiving 4.48 seconds of partial PCM. A following request completed with first PCM in 234.626 ms. Client disconnect does not prove that backend generation stopped; server-side cancellation remains unverified.

During inference, whole-GPU counters observed VRAM usage peaking at 2,883,977,216 bytes and GTT usage beginning at 2,889,908,224 bytes. The counters include all GPU processes and do not attribute memory to VoiceChat. Stopping `voicechat-tts.service` changed its main PID from 35337 to 0 and GTT usage to 13,930,496 bytes; VRAM usage was 11,681,792 bytes. Restart restored the health response and a real TTS request, with first PCM in 56.094 ms. The measurement does not cover application update, rollback, or uninstall.

Lossless FLAC audition audio and JSON reports remain private in CT582 under `/var/lib/voicechat-gpu-test/native-acceptance-20261211/`. No human listening score was recorded. Cold-start, persistent residency over a long idle, STT/TTS contention, browser playback, and physical audio acceptance remain open.

The installed CT582 application config had empty LLM `base_url` and `model` fields, and the guest had no LLM listener. No compatible, uncensored serving configuration was available to qualify the full conversation path.
CPU whisper.cpp and Radeon TTS also ran concurrently in one target probe. The STT
request completed in 0.927412 seconds and returned “This is a real GPU test of the
local voice chat speech service.” The simultaneous TTS request completed with 5.76
seconds of FLAC audio, first PCM at 3.644654 seconds, and RTF 0.839468. Their
measured execution intervals overlapped. This is one concurrency sample and does not
establish human-speech accuracy or repeatable latency under load.



## M2 streamed-segment verification and static script regression, 2026-12-11

The isolated Ubuntu 24.04 VM `voicechat-test` ran the staged checkout at
`/tmp/voicechat-m2.vTWPWy`, separate from the installed application. Before the fix,
an unauthenticated request for `/static/continuous-turn.js` returned HTTP 401. The
index loads that script before login, but the public static route omitted it. The
server now exposes only that explicit static file, and a regression test confirms
that the response contains `window.mountContinuousTurn`.

The focused application tests passed 43 tests in 11.327 seconds:

```text
PYTHONPATH=src python3 -m unittest discover -s tests -p test_app.py -v
Ran 43 tests in 11.327s
OK
```

The final Firefox suite ran in the isolated VM with Python 3.12.3, Playwright
1.66.0, and cached Firefox. All 9 tests passed in 291.507 seconds. Coverage includes
Clone Studio mount/status, incremental speech before LLM completion, ordered segment
playback and aggregate save, transcript editing, Stop/cancellation, and astral Unicode
limits. The retained log is
`/tmp/voicechat-diagnostics/T89-firefox-final-20261211T214335/firefox.log`.


The earlier tests cover fixture backends and simulated audio. They do not establish
physical device use, subjective speech quality, Windows/Firefox LAN trust, or Radeon
execution. Separate CT582 real TTS and CPU STT evidence appears above.

The continuous-turn Firefox suite passed 2 tests in 64.058 seconds. It covered
interruption, microphone cleanup on Stop, restart after renewed consent, and callback
handoff cancellation. Its log is
`/tmp/voicechat-diagnostics/T89-turn-browser-final/firefox.log`.

An earlier package pass used a partially synchronized stage and is superseded. After
all candidate paths were copied, app-test import exposed an extra unreachable
`response.close()` at `src/voicechat/server.py:429`. `stream_pcm()` already closes the
response in its `finally` block. Removing that line restored parsing.

The next complete package run reached 160 tests, then found the deployment restart
fixture using the privileged default `state_dir=/var/lib/voicechat`. The fixture now
sets `state_dir` beneath its temporary directory. No application data was changed.

The partial-run output below is retained for diagnosis, not as acceptance evidence.

```text
python3 scripts/package.py --manifest
Manifest written: 97 source files
python3 scripts/validate_package.py --run-tests
Ran 158 tests
OK
python3 scripts/package.py --check-manifest
Manifest verified: 97 source files
```
The latest complete-candidate VM validation passed 160 tests in 125.638 seconds.
It regenerated and verified 97 manifest entries. Logs are in
`/tmp/voicechat-diagnostics/T89-final-7/`.

The validator checked 38 Python files, 3 Bash scripts, 3 JavaScript files, 8 JSON
files, and 34 Markdown link sets. Full output is in
`/tmp/voicechat-diagnostics/T89-final-7/` inside the VM. The validator does not run
Firefox acceptance. The separate browser results above cover fixture behavior.
## Acceptance still required

The following gates remain. Use the [acceptance gates](ACCEPTANCE.md) and record
separate evidence for each:

- **Isolated Ubuntu 24.04 VM:** fresh GitHub install, source/install separation,
  snapshot/restore, update, rollback, uninstall, and interrupted-install recovery.
- **VM application integration:** real local STT/TTS inference where practical,
  additional chat scenarios, backend failure and recovery, diagnostic collection and
  self-analysis, and explicit missing-evidence reporting. The browser smoke run above
  used a real local LLM with fixture STT/TTS.
- **GPU requests:** fail explicitly unless physical hardware acceleration is verified.
  Never report CPU or software Vulkan fallback as GPU coverage.
- **Physical target gates:** Windows/Firefox certificate trust, microphone, speaker,
  audio quality, and actual Proxmox guest, device, mount, and identity behavior.
  Simulated nested-Proxmox evidence remains labeled simulation.

M2 remains in progress. The bounded segment route, serial browser speech and
generation-wide cancellation passed fixture tests. The continuous listening state
machine and its hardware and real-model acceptance remain open.
