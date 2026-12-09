# VoiceChat

Local voice conversation with local LLMs, expressive speech, and a browser interface.
Development and install testing use an isolated Ubuntu 24.04 VM. Production deployment
on Proxmox LXC remains supported; actual Proxmox provisioning and Radeon passthrough
are separate target gates.

**This repository is a build bootstrap and a working application foundation. It is
not yet the completed hands-free conversational product.** It includes executable
install/update/uninstall tooling, optional LXC/runtime/HTTPS setup, a browser audition
and conversation path, and a detailed implementation/acceptance package for finishing
the product. The distinction is deliberate: hardware measurements and their limits
are kept in the [verified baseline](docs/VERIFIED-BASELINE.md). Browser naturalness,
full interruption, and cloning still need their own evidence.

## What is here

| Area | Bootstrap scope |
| --- | --- |
| Installation | GitHub entry point, immutable source resolution, full manifest checks, systemd, updates, rollback, data-preserving uninstall |
| Proxmox | New Ubuntu guest provisioning, nesting/keyctl, managed render device, GID1000 passthrough, shared model mount; existing CTs are preserved |
| TTS | Pinned Qwen3-TTS 1.7B CustomVoice Q8 with qwentts.cpp/Vulkan; startup checks and silent warm-up |
| Speech recognition | Optional pinned whisper.cpp CPU server; explicit microphone recording/transcription in the foundation |
| Browser foundation | Typed conversation, automatic freeform delivery directions, streamed TTS playback, arbitrary-direction auditions, audio assets and Trash |
| LAN access | Dedicated local HTTPS proxy setup; Windows/Firefox trust instructions |
| Build specification | Requirements, architecture, schemas, decisions, test gates, roadmap, review prompts and implementation kickoff |
| Still to build/validate | Continuous VAD/turn taking, streaming LLM segmentation, complete barge-in, persistent conversation/profile UX, cloning workflow, optimizer UI and mature archive policy |

Read [the current state](PROJECT_STATE.md) and [foundation scope](docs/APP-FOUNDATION.md)
before treating any planned feature as available.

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

### Production Proxmox LXC

Use this route only for production provisioning on the Proxmox host. The creator
previews by default. The installer script is downloaded in the earlier install
section. Supply an unused numeric CTID explicitly for both preview and apply:
```bash
read -r -p 'Unused CTID: ' CTID
bash /tmp/voicechat-bootstrap.sh proxmox --ctid "$CTID"
bash /tmp/voicechat-bootstrap.sh proxmox --ctid "$CTID" --apply
```

Provisioning configures the managed render device, GID 1000 model mount, and
unprivileged Ubuntu guest. Preserve existing service accounts and data. Do not treat
the production LXC route as the isolated VM test route or as evidence that a fresh
container was tested. See [production installation details](docs/INSTALL.md).

### Enable actual voice services

After installing the foundation inside the guest:

```bash
bash /opt/voicechat/current/scripts/prepare-runtime.sh --install-service
python3 /opt/voicechat/current/scripts/prepare-stt.py --install-service
python3 /opt/voicechat/current/scripts/configure-https.py \
  --host voicechat.home.arpa --apply
```

Configure local DNS for that name and trust the generated public CA certificate on
Windows/Firefox. The default browser URL is `https://voicechat.home.arpa:8443`.
The [installation guide](docs/INSTALL.md) includes the exact certificate location,
LLM configuration, private access-token retrieval and validation sequence.

If the old TTS server already owns `127.0.0.1:8080`, keep using it initially. The new
runtime installer refuses to kill it. An operator can identify and stop that exact
foreground/service owner when ready to move to the supervised unit.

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

The [documentation index](docs/INDEX.md) links every design and operating document.
The [roadmap](docs/ROADMAP.md) prioritizes a usable conversation loop before more
runtime tuning or extra models.

## Local repository verification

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
