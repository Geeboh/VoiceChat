# VoiceChat

Local voice conversation with local LLMs, expressive speech, and a browser interface.
The first hardware profile is an Ubuntu 24.04 unprivileged Proxmox LXC sharing an AMD
RX 5700 XT through Vulkan.

**This repository is a build bootstrap and a working application foundation. It is
not yet the completed hands-free conversational product.** It includes executable
install/update/uninstall tooling, optional LXC/runtime/HTTPS setup, a browser audition
and conversation path, and a detailed implementation/acceptance package for finishing
the product. The distinction is deliberate: the measured TTS results are real, while
browser naturalness, full interruption and cloning still need their own evidence.

**Development update:** the former preflight CT 581 has been removed. All builds and
testing run in an isolated VM; see [the environment policy](docs/DEVELOPMENT-ENVIRONMENT.md).
The new [LLM voice-tools design](docs/VOICE-TOOLS.md) and
[interactive audio-scene design](docs/SCENE-AUDIO.md) cover reusable user clones,
reference-bank refinement, personas, spatial sound, environments, effects and journeys.
Their catalogs/manuals are specifications, not enabled runtime tools.

**Model requirement:** all runtime LLM roles and fallback targets must follow the
[uncensored model policy](docs/UNCENSORED-MODELS.md). VoiceChat adds no content
moderation or silent sanitization; actual model qualification remains pending.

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

## Install directly from GitHub

Run **inside an Ubuntu 24.04 guest**, as root. The foundation uses no Python package
dependencies; optional native runtimes build separately. `/opt/models` must be prepared
as described in [installation](docs/INSTALL.md).

```bash
curl -fsSL https://raw.githubusercontent.com/Geeboh/VoiceChat/main/bootstrap.sh \
  -o /tmp/voicechat-bootstrap.sh
bash /tmp/voicechat-bootstrap.sh install --apt-proxy http://192.168.1.106:3142
```

The proxy argument is specific to the original deployment; omit it elsewhere.
For reproducibility, fetch `bootstrap.sh` from a reviewed full commit and add
`--ref <the-same-full-commit>`. `main` is a convenience channel, not a signed release.
The installer prints and records the immutable commit it resolves.

The three direct entry points are:

```bash
bash /tmp/voicechat-bootstrap.sh install
bash /tmp/voicechat-bootstrap.sh update
bash /tmp/voicechat-bootstrap.sh uninstall
```

After installation, `voicechatctl update`, `voicechatctl doctor`,
`voicechatctl rollback`, and `voicechatctl uninstall` are also available. Uninstall
preserves config, state, models, reference audio, exports, certificates and accounts.
See [lifecycle behavior and its trust boundary](docs/LIFECYCLE.md).

### New Proxmox guest

On the **Proxmox host**, the same downloaded bootstrap previews by default:

```bash
bash /tmp/voicechat-bootstrap.sh proxmox --apt-proxy http://192.168.1.106:3142
bash /tmp/voicechat-bootstrap.sh proxmox --apply --apt-proxy http://192.168.1.106:3142
```

Defaults are CT581, 4 cores, 16 GiB RAM, 48 GiB `local-zfs`, `vmbr0`, the existing
`/chunk01/ai-workspace/models` array directory, and PCI `0000:83:00.0`. An occupied
CT581 is refused if occupied. The original preflight container no longer exists;
use the [installation guide](docs/INSTALL.md) for a prepared guest or later production
LXC, and the test VM for development.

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

The supplied RX 5700 XT measurements showed approximately **54–57 ms to first PCM**
for warm short TTS requests, **RTF around 0.21**, and approximately **2.65 GiB whole-GPU
VRAM usage**. Those measurements exclude microphone capture, STT, LLM generation and
browser playback. Slow initial requests also occurred. Keeping a supervised worker
warm is justified; claiming permanently pinned VRAM or complete 55 ms conversations
would not be. See [the evidence and limits](docs/VERIFIED-BASELINE.md).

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
