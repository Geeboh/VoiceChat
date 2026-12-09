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

## Current workspace and evidence status

On 2026-12-09, `python3 scripts/package.py --manifest && python3 scripts/validate_package.py --run-tests` passed. The validator checked 34 Python files, 3 Bash scripts, 1 JavaScript file, 8 JSON files, 33 Markdown link sets, and 89 manifest files. All 127 tests passed.

The workspace runs inside an LXC with QEMU 8.2.2, `qemu-img`, `cloud-localds`,
`/dev/kvm`, and `/dev/dri/renderD128`. It has 16 effective CPUs and no observed
cgroup memory/PID cap. The Navi 10 GPU is bound to `amdgpu` and accessible to root.
The Ubuntu 24.04 cloud image SHA-256 matched `04e8f2461a16a44e78a370284471f29616cdd9baf1893df25807b71f985b6c94`.
The VM booted with 8 vCPUs and 16 GiB RAM. Cloud-init completed and the VM shut down
cleanly. The `pristine-cloudinit` qcow2 snapshot exists. The guest has no `/dev/dri`.

No app, local LLM, Ollama, Whisper, TTS service, or `/etc/voicechat` configuration
is installed in the VM. No VM install, GPU inference, runtime benchmark, M1 acceptance,
or M2 implementation is established. Do not detach or rebind the host GPU.
The RX 5700 XT Vulkan and timing measurements in [the verified baseline](VERIFIED-BASELINE.md) are historical owner-supplied evidence. They are preserved with their original scope and do not establish current workspace or test-VM results.

## Acceptance still required

Use the [acceptance gates](ACCEPTANCE.md) and record separate evidence for:

- **Isolated Ubuntu 24.04 VM:** source/install separation, snapshot/restore, install,
  update, rollback, uninstall, HTTPS, and integration/lifecycle checks.
- **VM application integration:** real local inference where practical; CPU inference
  and hardware-independent tests when GPU passthrough is unavailable; automated
  browser with simulated microphone; audio-library save/export/Trash/restore; diagnostic
  self-analysis and explicit missing-evidence reporting.
- **GPU requests:** fail explicitly unless physical hardware acceleration is verified.
  Never report CPU or software Vulkan fallback as GPU coverage.
- **Physical target gates:** Windows/Firefox certificate trust, microphone, speaker,
  actual audio/listening quality, and actual Proxmox guest/device/mount/identity
  behavior. Simulated nested-Proxmox evidence remains labeled simulation.

These VM checks are pending; documentation of the gates does not claim M0 or M1
complete. M2 remains unimplemented until the source implements its planned behavior.
