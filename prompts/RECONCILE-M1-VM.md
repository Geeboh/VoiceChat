# Continue M1 from the reported browser acceptance checkpoint

**2026-12-10 update:** the integration branch is now published at
`28c91368de2458e49bcdd14bb2422bbf09008b26`. The owner also authorized a new shared-GPU
LXC with SSH for native runtime preparation and inference/integration tests. Use
[GPU-LXC-OMP.md](GPU-LXC-OMP.md) for that target. Inspect the actual checkout before
repeating any historical integration step below; general package and destructive
lifecycle checks remain in the VM.

Continue implementation and acceptance in the owner's active VoiceChat checkout.
The publication target is **https://github.com/Geeboh/VoiceChat**; pushing reviewed
project work there is already authorized. Do not stop to ask for the target again.
Except for the authorized GPU target above, builds, application execution and tests run inside an isolated VM. CT 581 was
removed after preflight and is not a development or acceptance dependency.

Read `AGENTS.md`, `PROJECT_STATE.md`, `docs/DEVELOPMENT-ENVIRONMENT.md`,
`docs/ACCEPTANCE.md`, `docs/LIFECYCLE.md`, `docs/VALIDATION.md` and the actual checkout
before acting. Preserve the owner's work and existing requirement/milestone IDs.

## 1. Reconcile the two source histories

The owner reported commits `90484be`, `7d84de9` and `aca8127`, with 133 tests and a
92-file manifest, after a Chromium browser acceptance continuation. These are a
reported checkpoint, not source changes available in this published tree. At the
handoff check, GitHub did not resolve `aca8127` in Geeboh/VoiceChat.

The published `feature/voice-tools-and-audio-scenes` branch includes the voice/scene
contracts, manuals, offline helper, VM policy and uncensored-model requirement C11.
Its last verified pre-handoff revision was
`13ccba2d60a4ca4568f247e55fb1c7d7c31ec4ec`: 144 passing tests without skips and a
108-entry manifest. Fetch the branch's current head, which may contain later handoff
documentation. Counts from these separate snapshots must not be added or treated as
evidence that tests disappeared.

1. Inspect Git status, current branch, recent history and remote URLs. Preserve the
   reported commits and any uncommitted changes before integration. Use a separate
   worktree/branch when it avoids disturbing an active task.
2. Create an integration branch based on the actual OMP work. Fetch and merge the
   published feature branch, reviewing conflicts in code, tests, state, roadmap,
   validation and manifest. Do not reset to published `main`, overwrite unrelated
   local work, force-push, or accept all of one side's conflict hunks indiscriminately.
3. Preserve both the browser work and the extension. Catalog entries remain
   `contract_only` unless a handler, adapter, authorization path and acceptance
   evidence actually exist. Keep M and VT/SA identities distinct.
4. Review intended source changes, then regenerate the complete manifest and run
   package/catalog checks in the VM. Record discovered test names, counts, skips and
   exact revision. Resolve omissions from evidence, not from a target test count.
5. Push the reviewed integration branch to Geeboh/VoiceChat and open or update a
   draft integration PR to `main`, referencing existing PR #1. If an equivalent PR
   already exists, reuse it. Keep the original work recoverable. Publication of a
   draft does not mean M1 or release acceptance is complete.

The native GitHub bootstrap cannot install an unpublished local revision. Publish
the integrated source before testing GitHub installation. Pin the same reviewed full
commit in both the downloaded `bootstrap.sh` URL and its `--ref` argument. Do not
claim a test of `main` exercised unmerged integration work.

## 2. Preserve and reuse the running test VM

The last report deliberately left a QEMU VM running. Inspect the actual process,
management/SSH connection, image and source checkout before starting another VM.
Record a private resumable checkpoint with VM identity, owner, allocation, mounts,
service state and evidence locations. Reuse the healthy VM; do not kill processes by
name, discard its disk, or assume a report proves it is still running.

Use snapshots or a separate disposable VM disk for lifecycle mutations. Keep the
development checkout, VM installed releases and VM-owned test assets separate.
Do not use production recordings or shared production state for fault injection.
Record actual CPU/RAM limits before choosing model threads or build jobs.

Inside the VM, establish Ubuntu 24.04, systemd, the `voice` account and actual groups.
Prepare a real VM-owned test mount at `/opt/models` and demonstrate access as `voice`
with GID1000. The application installer checks a directory; native preparation has
stronger mount checks. A test volume can satisfy VM runtime prerequisites but does
not prove the production Proxmox/ZFS bind mount or subordinate-GID mapping.

## 3. Finish actual application lifecycle checks in the VM

These checks do not require the Radeon or a production LLM endpoint. The source
fixture suite does not exercise real account/APT/systemd changes. Use the documented
installer against the published integration commit and collect actual evidence for:

- Fresh GitHub install and repeat install with the same revision.
- Correct accounts, ownership, installed source receipt, service unit, health and
  listener ownership. Application health alone does not prove backend readiness.
- Update between two real published revisions and a healthy service after switching.
- Rejection of corrupt source before any release switch, and separately restoration
  of the previous release after a valid staged candidate fails startup/health.
- Explicit rollback when a previous release exists. Code/unit rollback does not
  automatically roll back configuration or a future database migration.
- Data-preserving uninstall, followed by reinstall. Use before/after inventories and
  hashes for VM test configuration, certificates, state, models and audio. Account
  retention and remaining runtime caches must match the lifecycle contract.

Reinstalling the foundation alone does not reconstruct removed optional STT/TTS/HTTPS
units. Exercise their supported setup commands separately when those services are
part of the installed profile. Do not report `--no-start` staging as a startup pass.

Use a disposable VM-local staging checkout for deliberate corruption/failure tests;
never edit an installed immutable release or publish intentionally broken source.
A checksum rejection before switching does not establish failed-health rollback. Record
which test used the GitHub entry point and which used a controlled local candidate.
Optional Proxmox provisioning has a separate nested-Proxmox gate; it is not a
prerequisite for the native application's VM lifecycle checks.

## 4. Replace fixture speech services incrementally

Start with real CPU recognition. After the actual VM account, package and mounted
model-store prerequisites are ready, run the supported preparation command as root
inside the VM:

```bash
python3 /opt/voicechat/current/scripts/prepare-stt.py --install-service
```

Record source/model hashes, service startup and transcription of known speech
recordings. The silent readiness probe establishes protocol readiness, not recognition
accuracy. Run browser input to real STT to the local LLM while retaining fixture TTS
temporarily; label the remaining fixture explicitly. Evaluate representative speech
before expanding models or benchmarking every option.

Then inspect GPU access inside the VM: virtualization, `/dev/dri`, service-user access
and the full Vulkan device identity. Nesting alone does not expose the physical GPU.
Distinguish the RX 5700 XT/RADV device from llvmpipe or other software implementations.

When the physical device and required access are present, run the existing native
path as root inside the VM:

```bash
bash /opt/voicechat/current/scripts/prepare-runtime.sh --jobs 4 --install-service
```

Adjust jobs to the VM allocation. The current preparer requires the recorded RADV
Navi10 profile and has no documented CPU/build-only qualification mode. Do not bypass
that guard and label the result a GPU pass. An alternate CPU profile would be separate
implementation with its own provenance, not a flag that already exists.

If physical GPU access is absent, record the concrete probe result and continue CPU,
lifecycle, browser protocol and independent implementation work. Do not rebind the
parent GPU, change unrelated guests, or recreate the removed preflight LXC.

## 5. Qualify browser, model and native conversation behaviour

Retain the reported T6 evidence at its demonstrated scope: trusted HTTPS, Chromium,
synthetic microphone input, actual local Qwen3:4b chat, fixture STT/TTS, and audio
save/export/Trash/restore. Inspect the local report/artifacts before recording any
additional assertion as independently verified.

Run Firefox automation in the VM against the trusted origin. This adds Firefox
protocol evidence; it does not establish Windows/Firefox LAN or physical audio.
As native services become ready, repeat ten ordinary turns, technical/numerical text,
a long reply, Stop, failure/recovery and library actions with the real services.
Record browser-scheduled timing separately from physical audible onset, and playback
cancellation separately from stopped backend computation.

Qwen3:4b is the reported protocol-test endpoint. Its name alone does not qualify it
against C11 or select it as the production model. Inventory the exact weights,
quantization, template, prompts, runtime and middleware; apply
`docs/UNCENSORED-MODELS.md` to every role and fallback. Keep qualification evidence
separate from protocol success. Add no hidden content moderation, silent rewriting,
cloud fallback or unnecessary per-turn judge call. Technical authorization and
validation remain explicit.

Keep these gates pending until actually observed: Windows/Firefox on the user's LAN,
physical microphone/output, echo/double-talk, end-to-end listening quality, delivery
adherence and clone resemblance. Do not reopen already completed scoped work merely
because a different environment still needs acceptance.

## 6. Continue independent implementation

M1 remains open until its required gates have evidence. This does not prohibit
dependency-ready M2 work on bounded streaming, turn state and cancellation, or the
first VT slice: discover actual voices, inspect capabilities, select, audition, undo.
Use `prompts/VOICE-TOOLS-IMPLEMENTATION.md` for that slice after reconciliation.

Preserve the requested follow-ons for browser/native processing offload and typed
actor vocalizations. They are not established by browser playback or freeform TTS
directions. Keep them visible in the work plan without delaying the first native
conversation path or pretending the contract catalog implements them.

## 7. Publish evidence and a useful continuation state

Update project state, the affected requirements, roadmap and validation with exact
source revisions and environment. Separate owner-reported, independently observed,
fixture, native-service, GPU, browser and physical/listening evidence. Public reports
must omit secrets, live credentials, raw private conversations, recordings, model
weights and VM images. Store detailed private evidence in its existing location.

Revalidate the manifest/package in the VM after final source edits, publish reviewed
changes and report the PR/commit links. End with completed work, underway work, next
owned action, remaining gates and concrete blockers. T6 may be 100% complete for its
defined scope while M1 remains partial. Do not infer an overall product percentage
from test counts, file counts or a completed browser task.
