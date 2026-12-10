# Installation and first use

**Current development policy:** CT 581 was removed after preflight. Source/package checks and destructive lifecycle tests run inside an isolated Ubuntu 24.04 VM. The owner's 2026-12-10 request explicitly authorizes a new LXC with shared GPU access and SSH for native runtime preparation and inference/integration tests. Use [the GPU test LXC launcher](GPU-TEST-LXC.md). See [development and testing](DEVELOPMENT-ENVIRONMENT.md) for the scope of this exception.

## Choose the correct entry point

| Situation | Action |
| --- | --- |
| Development or install testing | Use an isolated Ubuntu 24.04 VM. Keep the host checkout, VM checkout, and installed app under `/opt/voicechat` separate. Use a VM-owned test volume and restore a clean snapshot before each fresh-install run. |
| Authorized Radeon test target for OMP | Run `create-voicechat-gpu-lxc.sh` on Proxmox. It prompts with the next available cluster ID and prepares a dedicated client key inside the running OMP client. Explicit `--ctid` and external public-key options remain available. Follow [GPU-TEST-LXC.md](GPU-TEST-LXC.md); native preparation and GPU integration tests run in that new guest. |
| Optional production Proxmox LXC | Use the separate Proxmox provisioning path with an explicitly selected unused CTID. |
| Source-only work | Edit the checkout, but run package checks and all application tests in the VM. Do not run the root installer on the source checkout. |

The native scripts target Ubuntu 24.04. The pinned accelerated TTS preparer requires the measured RADV/Navi10 profile. Do not install GPU drivers on the parent host or take exclusive ownership of its Radeon. A VM test does not establish actual Proxmox provisioning, Radeon passthrough, or physical browser acceptance.

## Install in the isolated Ubuntu VM

Create an isolated Ubuntu 24.04 VM with the [documented QEMU workflow](VM-TESTING.md). Keep the host checkout separate from a VM checkout such as `~/VoiceChat` and the installed app at `/opt/voicechat`. Use a deliberately mounted, VM-owned model/data filesystem at `/opt/models`; do not use production array data as disposable test storage. Native runtime preparers require `/opt/models` to be an actual mount. The foundation installer checks the directory and service-account access but does not prove a mount or production host mapping. The installer creates or reuses `voice` and adds numeric GID1000 access without renumbering unrelated groups or recursively changing shared ownership.

Inspect the VM and mounted store before install:

```bash
systemd-detect-virt --vm
systemctl is-system-running
findmnt --mountpoint /opt/models
getent group 1000
```

Run bootstrap as root inside the VM. For acceptance, use the same reviewed full commit SHA in the raw bootstrap URL and `--ref`:

```bash
COMMIT='<full-reviewed-commit-sha>'
curl -fsSL "https://raw.githubusercontent.com/Geeboh/VoiceChat/${COMMIT}/bootstrap.sh" \
  -o /tmp/voicechat-bootstrap.sh
bash /tmp/voicechat-bootstrap.sh install --ref "$COMMIT"
voicechatctl doctor
```

A local source-archive install is not evidence of a fresh GitHub install. A successful VM run does not establish a production LXC or hardware gate. If using the existing apt-cacher-ng service, add `--apt-proxy http://192.168.1.106:3142` to the install command.

The application defaults TTS to `http://127.0.0.1:8080`; that address does not establish that a worker exists. Configure and qualify actual VM backends separately. The audio registry is `/opt/models/voice-chat/voicechat-assets`. Historical preflight media/model directories are preserved, but CT581 and its old endpoint are unavailable.

## Optional production Proxmox provisioner

This is a separate deployment path. Run `bootstrap.sh proxmox` on a deliberately selected Proxmox host, with `VOICECHAT_CTID` set to an inspected free cluster ID. It previews by default and requires `--apply` to create a container. Do not invoke the provisioner on the production parent merely to complete a development gate. Test it only in an isolated nested Proxmox environment with test storage where practical. The provisioner refuses occupied IDs and has no destroy/recreate mode. Existing production guests are not provisioning fixtures.

### Provision a production Proxmox LXC

Run the preview and apply commands on the Proxmox host. Set `CTID` to an unused
numeric ID before running either command. Download the bootstrap script first:

```bash
curl -fsSL https://raw.githubusercontent.com/Geeboh/VoiceChat/main/bootstrap.sh \
  -o /tmp/voicechat-bootstrap.sh
read -r -p 'Unused CTID: ' CTID
bash /tmp/voicechat-bootstrap.sh proxmox --ctid "$CTID"
bash /tmp/voicechat-bootstrap.sh proxmox --ctid "$CTID" --apply
```

The creator refuses an occupied CTID and has no destroy/recreate mode. It provisions
an unprivileged Ubuntu 24.04 LXC with nesting and keyctl, a managed render device, and
the shared `/opt/models` mount with host GID 1000 mapped into the guest. It preserves
existing host group mappings and unrelated containers. The guest installer reuses
the existing `voice` service account and adds required supplementary access without
renumbering groups or recursively changing shared model data. Use the managed
systemd units for service supervision and the dedicated HTTPS proxy for LAN access.

The official Ubuntu 24.04 amd64 template is resolved from the Proxmox catalogue;
both older two-column and current filename-plus-architecture formats are supported.
`pveam download` verifies and reuses a matching cached archive or downloads it.
The exact template is recorded. Default resource allocation is
4 cores, 16,384 MiB RAM, a 48 GiB root disk, no swap, DHCP on `vmbr0`, and startup at
host boot. These are implementation defaults, not evidence of a completed production
provisioning run.

The resulting important configuration is equivalent to:

```ini
unprivileged: 1
features: nesting=1,keyctl=1
dev0: /dev/dri/renderD128,gid=<actual-guest-render-gid>,mode=0660
mp0: /chunk01/ai-workspace/models,mp=/opt/models,acl=1,replicate=0
lxc.idmap: u 0 100000 65536
lxc.idmap: g 0 100000 1000
lxc.idmap: g 1000 1000 1
lxc.idmap: g 1001 101001 64535
```

The device node is discovered from PCI `0000:83:00.0`; the render GID is read from
the new guest. The creator does not assume that host GID 104 equals guest GID 993.
It adds the host GID 1000 grant only when needed and does not rewrite other
containers' mappings.

On failure, preserve the printed error and
`/var/lib/voicechat-provision/<CTID>.json`. Retry the same pinned source revision and
plan with `--apply --resume --ctid ID` only when the record supports it. A successful
create can be reconciled from its durable receipt only after the saved identity,
stopped guest, cluster registration and root storage agree. The GPU launcher also
supports an explicitly reviewed provisioner upgrade for early failures before any
foundation installation; see [recovery instructions](GPU-TEST-LXC.md#early-recovery-with-a-corrected-provisioner).
Inspect ambiguous partial storage or configuration instead of cleaning it up automatically.

### Install into an existing production LXC

Do not recreate or repurpose an existing production container to run install tests.
Preserve its service account, model data, and other container configuration. Confirm
`/opt/models`, render access, and GID 1000 before running the guest installer. If a
TTS worker already owns port 8080, identify its actual supervisor before installing
or stopping another worker.

## Configure the local LLM

Inside the guest, edit `/etc/voicechat/config.json`. The URL and model must come from
your actual local LLM deployment. The foundation uses an OpenAI-compatible endpoint:

```json
"llm": {
  "base_url": "http://YOUR-LOCAL-LLM-HOST:PORT/v1",
  "model": "YOUR-EXACT-MODEL-ID",
  "api_key_env": "",
  "timeout_seconds": 120,
  "json_response_format": false,
  "strict_json_schema": false,
  "max_tokens": 1024,
  "reasoning_effort": ""
}
```

Those uppercase values are placeholders, not a working default. Ollama can be used
through its supported OpenAI-compatible route; a native Ollama adapter is planned.
Enable `json_response_format` for JSON-object support. This keeps explicit turns.
Enable `strict_json_schema` only after testing strict structured output with streaming
on the selected endpoint. That setting takes precedence and enables segmented turns.
`reasoning_effort` is omitted when empty. Set it only to a value
supported by the selected backend (`none`, `low`, `medium`, or `high`). The application
still validates the returned object when structured response format is false.

If authentication is required, name an environment variable in `api_key_env` and
supply it through a root-controlled systemd environment file/drop-in. Do not place a
key in the URL, a public repository, or a shell command copied into a support log.

```bash
systemctl restart voicechat
voicechatctl doctor
```

## Install the pinned TTS worker

Run this in the isolated Ubuntu VM when the physical RX 5700 XT is available there,
or in the dedicated CT582 GPU test guest. Verify device access as the service account.
This preparer qualifies the pinned Radeon/Vulkan path; it rejects llvmpipe and does
not provide a CPU qualification mode. If the device is unavailable, record the observed
limitation and continue CPU STT, lifecycle, protocol and independent implementation
work. Do not detach or rebind the parent GPU to make the test pass.

With the model store mounted and device access verified, run as root in that guest:

```bash
bash /opt/voicechat/current/scripts/prepare-runtime.sh --jobs 4 --install-service
```

This installs native build dependencies, checks the real Radeon as `voice`, builds the
pinned qwentts.cpp source/GGML revision and verifies both pinned GGUF sizes/SHA256s.
It reuses already correct shared model files. It installs an owned systemd service
with an accessible working directory and performs silent representative warm-up.

The build links GGML statically. CT582 exercised this profile with the pinned
model and codec. See [measured timings and limits](VALIDATION.md); the historical
preflight used a different build and is not an interchangeable latency baseline.

An occupied port8080 belongs to a process, not to an environment-variable experiment.
Inspect it before replacing the old worker:

```bash
ss -ltnp 'sport = :8080'
systemctl status voicechat-tts --no-pager
```

If a different foreground worker owns the port, inspect its origin and stop it through
its own terminal/supervisor only when that replacement is intended. The removed
preflight CT is not a current port owner. The installer never uses a broad
`pkill -f tts-server`; it can restart only a verified owned worker.

```bash
systemctl status voicechat-tts --no-pager
journalctl -u voicechat-tts -n 80 --no-pager
cat /var/lib/voicechat/tts-ready.json
```

Model loading and warm-up must finish before evaluating the first conversational turn.
Do not interpret the diagnostic “first PCM” figure as browser audible onset.

### Optional Base voice cloning

Install this only on a guest with the verified pinned Vulkan runtime and a
mounted model store. Base downloads a separate 2,079,448,256-byte talker when
absent and verifies the cached codec. Check GPU and RAM headroom before
starting a second model on a shared device.

```bash
sudo python3 /opt/voicechat/current/scripts/prepare-clone-runtime.py --install-service
sudo systemctl start voicechat-tts-base
```

Preparation does not start or enable the unit. In `/etc/voicechat/config.json`,
set `clone_studio.enabled` to `true`, `clone_studio.base_url` to
`http://127.0.0.1:8082` and `clone_studio.model_id` to `qwen3-tts-base`.
Restart `voicechat`, then connect in Voice Laboratory. Register only a reference
you have permission to use. Base does not support delivery instructions. Leave
the conversational TTS configuration unchanged. Stop `voicechat-tts-base` to
release the Base model without removing saved references.

## Install local speech recognition

Run as root inside the VM:

```bash
python3 /opt/voicechat/current/scripts/prepare-stt.py --install-service
```

The initial CPU profile uses English `base.en`; `--model small.en` is available for a
quality/latency comparison. Record the VM's actual CPU allocation and measured
recognition performance. This native CPU service can be tested without the Radeon.
See [STT details](STT.md).

The browser records explicitly, the application normalizes the submitted audio to
16 kHz mono WAV, and the local whisper.cpp `/inference` endpoint transcribes it.
The transcript is editable before Send. Continuous mode requires separate consent;
its synthetic microphone checks do not qualify real speaker echo or double-talk.

## LAN HTTPS and Windows/Firefox

Reserve the guest's DHCP address and either configure a LAN DNS name such as
`voicechat.home.arpa` or use that reserved IPv4 address. Then, inside the guest:

```bash
python3 /opt/voicechat/current/scripts/configure-https.py \
  --host voicechat.home.arpa
python3 /opt/voicechat/current/scripts/configure-https.py \
  --host voicechat.home.arpa --apply
```

This sets the exact allowed browser origin and runs a dedicated Caddy proxy on8443.
It uses a local CA without ACME/cloud certificate requests. Existing unrelated Caddy
configuration is not replaced. A supplied certificate/key pair is also supported;
use `--help` for the matching inputs.

For the generated CA, inspect **only the public certificate** inside the VM:

```bash
openssl x509 -in /etc/voicechat-proxy/root-ca.crt -noout -fingerprint -sha256
```

Copy `/etc/voicechat-proxy/root-ca.crt` to the Windows test client using your normal
file-transfer method and confirm
its fingerprint. Import it as a trusted root for your account. If Firefox still does
not trust it, import it under Settings → Privacy & Security → Certificates → View
Certificates → Authorities and allow it to identify websites. Caddy's primary
[running guide](https://caddyserver.com/docs/running) documents this trust requirement.
No private `.key` file belongs on the desktop.

Open `https://voicechat.home.arpa:8443`. Microphone APIs require a trusted secure
context; a plain LAN HTTP address is insufficient. See Mozilla's
[getUserMedia documentation](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia).
The browser must resolve the chosen name to the guest and must see no certificate
error. No SSH tunnel or internet-facing port forward is needed.

Run automated browser integration in the test VM and record its actual browser and
input/output devices. Chromium or synthetic microphone evidence does not satisfy the
separate Windows/Firefox and physical-device acceptance profile. Keep those gates
pending until that profile can be exercised under the agreed test arrangement; do not
move the backend into an external LXC as a substitute.

The application access token is generated during installation. Retrieve it locally
inside the guest and paste it into the browser's authentication field:

```bash
python3 - <<'PY'
import json
print(json.load(open('/etc/voicechat/config.json'))['access_token'])
PY
```

The token is private; do not include that output in diagnostic uploads. Network
access should be limited to the intended LAN/VLAN. Backend8080/8081/8765 listeners
stay on loopback.

## First acceptance pass

1. In the isolated VM, run automated checks with a simulated microphone where browser microphone input is needed. Record the exact VM snapshot and result.
2. Confirm `voicechatctl doctor` and the three configured local backends separately.
3. Audition one sentence with a neutral direction, then a clearly different direction.
4. Submit a typed conversational message; confirm only the answer is spoken and the direction appears separately in diagnostics/UI.
5. Record a short phrase, inspect its local transcription, edit if needed, and submit.
6. Press Stop during speech; confirm the speaker stops and stale audio does not resume.
7. Save a short asset, export Opus/FLAC, then exercise Trash and Restore.
8. Separately record target acceptance on physical Windows/Firefox with a physical microphone over trusted LAN HTTPS. VM simulation does not pass this gate.

Use `docs/ACCEPTANCE.md` for the full test matrix. Neither automated VM checks nor source tests establish production Proxmox provisioning or physical target acceptance.

Calling the product ready requires the separate target acceptance gates.
