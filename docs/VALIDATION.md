# Validation record and its limits

## Latest published and owner-reported checkpoints

These records describe separate source histories pending integration:

| Snapshot | Evidence | Scope |
| --- | --- | --- |
| Published feature `13ccba2d60a4ca4568f247e55fb1c7d7c31ec4ec` | [GitHub VM run](https://github.com/Geeboh/VoiceChat/actions/runs/48260519427): 144 tests passed, zero skips; catalog/manual check, complete 108-entry manifest and source archive passed | Source/fixture validation in an isolated Ubuntu VM; no native speech/GPU or physical browser claim |
| Owner-reported OMP `90484be`, `7d84de9`, `aca8127` | 2026-12-09 report: 133 tests passed, 92-file manifest, trusted-HTTPS Chromium with synthetic microphone, actual local Qwen3:4b chat, fixture STT/TTS and audio save/export/Trash/restore | Reported T6 browser checkpoint; commits and underlying evidence not independently reviewed in this published tree |

GitHub did not resolve `aca8127` in Geeboh/VoiceChat at the handoff check. Do not add
these counts, overwrite the active OMP work, or treat a fixture-backed browser pass
as native speech/listening acceptance. The reported QEMU VM was deliberately left
running; inspect its actual state before reusing it. See
[the continuation prompt](../prompts/RECONCILE-M1-VM.md).

M1 remains open. Actual application install/update/rollback/uninstall and CPU STT
can proceed in the isolated VM without the Radeon. Physical GPU exposure must be
observed; Windows/Firefox LAN, physical audio and listening remain separate gates.
The reported Qwen3:4b endpoint is not automatically qualified under C11.

## Voice-tools and scene extension

This extension adds an offline catalog/manual helper, 17 authored regression tests,
99 operation contracts, 128 preset specifications, schemas and implementation plans.
The helper reads documentation and exports schemas; it has no live tool dispatcher,
audio processing, network, subprocess or backend execution path.

All new builds/tests are required to run in an isolated VM. The CI workflow now checks
its VM environment before source/fixture validation, validates the catalog/manual
mapping, and builds the source archive there. No new application build or test was
executed in the source-authoring container. A later CI result is evidence for those
automated checks only; actual tools, cloning/refinement, scenes, GPU/browser rendering
and listening acceptance remain unimplemented or pending as their work plan states.

The first extension CI run at commit `d521404182efc66459f59afb59bd3a85be6adc88`
confirmed an Amazon VM and completed 144 tests with 9 FFmpeg-dependent skips
(135 passed). The 99-contract/two-manual structural check and source ZIP build
also passed: [recorded run](https://github.com/Geeboh/VoiceChat/actions/runs/48254775468).
The workflow now explicitly installs FFmpeg inside the VM so those existing audio
tests execute on subsequent runs. Use the exact published commit's CI result for
its final counts; the earlier run does not certify a later revision.

The earlier 127-test record below belongs to the original bootstrap. Do not count its
historical authoring environment as satisfying the newer VM-only policy retroactively.

This is a runnable **bootstrap/application foundation**, with a documented route
to the complete conversational product. Validation evidence is separated into
source/fixture checks performed here, previously supplied hardware measurements,
and deployment/listening/browser acceptance that still needs the actual system.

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

On **2026-12-09**, the final application/installer/runtime source passed:

```text
python3 scripts/package.py --manifest
python3 scripts/validate_package.py --run-tests
Ran 127 tests in 4.585s
OK
unittest_exit_code: 0
```

No tests were skipped in that run. The environment supplied Python 3.12.16,
Node.js 24.22.3, and FFmpeg/ffprobe 7.1.6. The source checks covered 34 Python
files, 3 Bash scripts, 1 application JavaScript file, and 8 JSON files. Markdown
links and the complete manifest were also checked; release-note documentation is
validated again after this result is recorded.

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

## Deployment checks still required

Run the [acceptance gates](ACCEPTANCE.md) in the isolated Ubuntu VM and on the actual
Windows browser where the gate requires it. Complete real install/update/rollback/
uninstall, account identity, model-store writes, CPU recognition and browser protocol
checks independently of physical GPU access. Native Radeon synthesis, physical
microphone/output, LAN trust, interruption and listening require their actual target
profiles. Optional Proxmox creation/GID mapping is a distinct nested-Proxmox gate.
The earlier RX 5700 XT results are recorded separately in
[the verified baseline](VERIFIED-BASELINE.md), with their scope and unknowns intact.
