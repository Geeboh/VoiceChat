# VoiceChat

Local voice conversation with local LLMs, expressive speech, and a browser interface.
The first measured profile used an Ubuntu 24.04 unprivileged Proxmox LXC with an
AMD RX 5700 XT exposed through Vulkan. Those results are historical. Development builds
and tests use an isolated Ubuntu 24.04 VM. Production LXC provisioning remains supported;
actual Proxmox behavior and PCIe or Venus GPU access are separate target gates.

**This repository is a build bootstrap and a working application foundation. It is
not yet the completed hands-free conversational product.** It includes executable
install/update/uninstall tooling, optional LXC/runtime/HTTPS setup, a browser audition
and conversation path, and a detailed implementation/acceptance package for finishing
the product. The distinction is deliberate: hardware measurements and their limits
are kept in the [verified baseline](docs/VERIFIED-BASELINE.md). Browser naturalness,
full interruption, and cloning still need their own evidence.

**Development update:** the former preflight CT 581 has been removed. Source/package
checks and destructive lifecycle tests run in an isolated VM. On 2026-12-10 the owner
authorized a new GPU test LXC with SSH for OMP, including native runtime preparation
and inference tests; see [the GPU target launcher](docs/GPU-TEST-LXC.md) and
[the environment policy](docs/DEVELOPMENT-ENVIRONMENT.md).
The new [LLM voice-tools design](docs/VOICE-TOOLS.md) and
[interactive audio-scene design](docs/SCENE-AUDIO.md) cover reusable user clones,
reference-bank refinement, personas, spatial sound, environments, effects and journeys.
The optional local LLM broker exposes six read-only discovery tools. The remaining
voice and scene catalog entries are specifications, not executable operations.

**Model requirement:** all runtime LLM roles and fallback targets must follow the
[uncensored model policy](docs/UNCENSORED-MODELS.md). VoiceChat adds no content
moderation or silent sanitization; actual model qualification remains pending.

## What is here

| Area | Bootstrap scope |
| --- | --- |
| Installation | GitHub entry point, immutable source resolution, full manifest checks, systemd, updates, rollback, data-preserving uninstall |
| Proxmox | New Ubuntu guest provisioning, nesting/keyctl, managed render device, GID1000 passthrough, shared model mount; optional OMP SSH handoff; existing CTs are preserved |
| TTS | Pinned Qwen3-TTS 1.7B CustomVoice Q8 with qwentts.cpp/Vulkan; startup checks and silent warm-up |
| Speech recognition | Optional pinned whisper.cpp CPU server; explicit microphone recording/transcription in the foundation |
| Browser foundation | Typed conversation, automatic freeform delivery directions, streamed TTS playback, arbitrary-direction auditions, audio assets and Trash |
| LAN access | Dedicated local HTTPS proxy setup; Windows/Firefox trust instructions |
| Build specification | Requirements, architecture, schemas, decisions, test gates, roadmap, review prompts and implementation kickoff |
| Still to build/validate | Continuous VAD and turn taking, complete barge-in, persistent conversation/profile UX, cloning workflow, optimizer UI and mature archive policy |

Read [the current state](PROJECT_STATE.md) and [foundation scope](docs/APP-FOUNDATION.md)
before treating any planned feature as available.

## Native Windows integrated backend pilot

See [Windows installation and backend scope](docs/WINDOWS.md) for the native
Windows candidate with optional Qwen Base cloning, CPU Whisper and existing
PolyStrata integration. This is source/fixture-qualified only; target-machine
Windows deployment, audio and GPU acceptance remain pending.

## Create the authorized GPU test LXC

Run [create-voicechat-gpu-lxc.sh](create-voicechat-gpu-lxc.sh) as root on Proxmox.
On `--apply` it automatically creates or verifies a dedicated SSH key inside the
running OMP client CT580 and exports only its public half. No manual key copy is
needed; use `--omp-client-ctid` for another client or `--ssh-public-key` for an existing
external key. It previews by default. If `--ctid` is omitted, it prompts for a container
number with Proxmox's next available cluster ID as the default; press Enter to accept
or enter another unused ID. Use `--ctid ID` for unattended operation and all resumes.
Defaults are Ubuntu 24.04, 8 cores, 16 GiB RAM, 64 GiB root disk, the shared Radeon
and existing model array. It provides a separate
`omp` account with key-only SSH and guest sudo, then prints actual IP, host-key trust
data and access checks. Read [the complete instructions](docs/GPU-TEST-LXC.md).
The owner has reported a successful CT582 handoff after compatibility recovery.
Authenticated client login and native inference remain separate acceptance evidence.

```bash
curl -fsSL \
  https://raw.githubusercontent.com/Geeboh/VoiceChat/feature/gpu-test-lxc/create-voicechat-gpu-lxc.sh \
  -o /root/create-voicechat-gpu-lxc.sh &&
bash /root/create-voicechat-gpu-lxc.sh \
  --omp-client-ctid 580 \
  --apt-proxy http://192.168.1.106:3142 \
  --apply
```

This command creates a new guest. An already working CT582 does not need to be
recreated to use the repository fixes. Omit `--apply` for a preview. For reproducible
installation, use the same reviewed full commit in the download URL and `--ref`.

## Install and test in an isolated VM

Use an isolated Ubuntu 24.04 VM for development install tests. Keep the host checkout
separate from a VM checkout such as `~/VoiceChat` and the installed app under
`/opt/voicechat`. Take a clean VM snapshot before installation and restore it before
each fresh-install run. See the [repeatable VM workflow](docs/VM-TESTING.md).

Run the installer inside the VM as root. Prepare `/opt/models` as described in the
[installation guide](docs/INSTALL.md).

```bash
curl -fsSL https://raw.githubusercontent.com/Geeboh/VoiceChat/main/bootstrap.sh \
  -o /tmp/voicechat-bootstrap.sh
bash /tmp/voicechat-bootstrap.sh install
```

For reproducibility, fetch `bootstrap.sh` from a reviewed full commit and add
`--ref <the-same-full-commit>`. `main` is a convenience channel, not a signed release.
The installer prints and records the immutable commit it resolves. These commands
describe the implemented bootstrap entry point; they do not report a tested VM run.

The three direct entry points are:

```bash
bash /tmp/voicechat-bootstrap.sh install
bash /tmp/voicechat-bootstrap.sh update
bash /tmp/voicechat-bootstrap.sh uninstall
```

After installation, `voicechatctl update`, `voicechatctl doctor`,
`voicechatctl rollback`, and `voicechatctl uninstall` are also available. Uninstall
preserves config, state, models, reference audio, exports, certificates, and accounts.
See [lifecycle behavior and its trust boundary](docs/LIFECYCLE.md).

### Optional production Proxmox LXC

Development uses the isolated test VM. To use the separate production LXC path, inspect
and select a free CTID on the Proxmox host. Set `VOICECHAT_CTID` explicitly. The
bootstrap previews by default.

Use this route only for production provisioning on the Proxmox host. The creator
previews by default. The installer script is downloaded in the earlier install
section. Supply an unused numeric CTID explicitly for both preview and apply:
```bash
: "${VOICECHAT_CTID:?Set VOICECHAT_CTID to an inspected, free cluster ID}"
bash /tmp/voicechat-bootstrap.sh proxmox --ctid "$VOICECHAT_CTID" \
  --apt-proxy http://192.168.1.106:3142
bash /tmp/voicechat-bootstrap.sh proxmox --apply --ctid "$VOICECHAT_CTID" \
  --apt-proxy http://192.168.1.106:3142
```

The provisioner configures the managed render device, GID1000 model mount, and
unprivileged Ubuntu guest. Preserve existing service accounts and data. The documented
resource defaults use 4 cores, 16 GiB RAM, 48 GiB `local-zfs`, `vmbr0`, the existing
`/chunk01/ai-workspace/models` array directory, and PCI `0000:83:00.0`. This lower-level
entry point requires `--ctid`; the interactive next-ID prompt belongs to the GPU
launcher above. The removed preflight deployment is not a test dependency.
Provisioner acceptance belongs in an isolated
nested-Proxmox environment. See the [installation guide](docs/INSTALL.md).

### Enable actual voice services

After installing the foundation and preparing the mounted model store inside the
Ubuntu VM, CPU STT and HTTPS can be prepared independently of the GPU. Run as root
inside the VM:

```bash
python3 /opt/voicechat/current/scripts/prepare-stt.py --install-service
python3 /opt/voicechat/current/scripts/configure-https.py \
  --host voicechat.home.arpa --apply
```

The pinned TTS preparer requires the physical RX5700XT/RADV device. Inspect actual
VM access first; nesting alone is not evidence of passthrough. When it is present:

```bash
bash /opt/voicechat/current/scripts/prepare-runtime.sh --install-service
```

Configure local DNS for that name and trust the generated public CA certificate on
Windows/Firefox. The default browser URL is `https://voicechat.home.arpa:8443`.
The [installation guide](docs/INSTALL.md) includes the exact certificate location,
LLM configuration, private access-token retrieval and validation sequence.

If a process already owns `127.0.0.1:8080` in the actual target, identify it before
changing services. The runtime installer refuses to kill an unrelated listener.
The removed preflight container does not provide a current endpoint.

## Why this baseline

Historical RX 5700 XT measurements and their limits are recorded in the
[verified baseline](docs/VERIFIED-BASELINE.md). They do not establish GPU behavior in
the isolated VM or production Proxmox LXC.

The conversational LLM supplies both the answer and a short natural-language delivery
instruction. An adapter translates supported fields for the selected TTS runtime.
That avoids a giant style list and a mandatory second LLM call. Qwen CustomVoice is
the expressive baseline; cloning is a separate capability track, because the pinned
Base implementation rejects delivery instructions. See
[performance direction](docs/PERFORMANCE-DIRECTION.md) and the
[primary-source model audit](docs/MODEL-RUNTIME-AUDIT.md).

## Start or resume implementation

Use [OMP-KICKOFF.md](prompts/OMP-KICKOFF.md) with an agent working in this repository.
It directs the agent to inspect the actual state, implement the next end-to-end
milestone, test it, and keep evidence current. [CONTINUE.md](prompts/CONTINUE.md)
resumes without rebuilding the project from scratch each turn.
For the reported Chromium browser checkpoint, use
[RECONCILE-M1-VM.md](prompts/RECONCILE-M1-VM.md) to preserve the active OMP commits,
integrate the published branch and complete the available native VM checks.

The [documentation index](docs/INDEX.md) links every design and operating document.
The [roadmap](docs/ROADMAP.md) prioritizes a usable conversation loop before more
runtime tuning or extra models.

## Local repository verification

Run these commands inside the isolated test VM:

```bash
python3 scripts/validate_package.py --run-tests
python3 scripts/package.py --manifest
python3 scripts/package.py --check-manifest
python3 scripts/package.py --output-dir dist
```

The package command creates a source ZIP and SHA256 receipt. Runtime/model weights,
live config and private recordings are not part of this repository. See
[validation](docs/VALIDATION.md), [acceptance gates](docs/ACCEPTANCE.md), and
[third-party licenses](THIRD_PARTY.md).
