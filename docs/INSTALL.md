# Installation and first use

## Choose an installation route

| Situation | Action |
| --- | --- |
| Development or install testing | Use an isolated Ubuntu 24.04 VM. Keep the host checkout, VM checkout, and installed app under `/opt/voicechat` separate. Snapshot the clean VM and restore it before each fresh-install run. |
| Production on Proxmox | Use the separate Proxmox LXC provisioning path with an explicitly selected unused CTID. |
| Existing production LXC | Preserve its configuration and data, then use the guest installer. |
| Source-only work | Clone the repository outside the test VM. Do not run the root installer on the checkout. |

The VM is the development and install-test environment, not a production guest.
The production LXC route remains supported. A successful VM check does not establish
actual Proxmox provisioning, Radeon passthrough, or physical browser acceptance.

### Install in the test VM

Create an isolated Ubuntu 24.04 VM with the [documented QEMU workflow](VM-TESTING.md).
Keep the host checkout separate from a VM checkout such as `~/VoiceChat` and
`/opt/voicechat`. Take a clean snapshot before installing. Restore it before each
fresh install. The VM workflow records the current VM facts and GPU boundary.

Run the bootstrap entry point inside the VM as root. Create a VM-local `/opt/models`
directory first. Do not mount the host model directory into the test VM:

```bash
sudo install -d -o root -g root -m 0755 /opt/models
```

```bash
curl -fsSL https://raw.githubusercontent.com/Geeboh/VoiceChat/main/bootstrap.sh \
  -o /tmp/voicechat-bootstrap.sh
bash /tmp/voicechat-bootstrap.sh install
```

For a controlled test, fetch the script from a reviewed full commit and add
`--ref <the-same-full-commit>`. `main` is a convenience channel, not a signed
release. The resolved commit is recorded in installed release metadata. A local
source-archive install succeeded in the VM; the fresh GitHub install gate remains open.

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

The official Ubuntu 24.04 amd64 template is resolved from the Proxmox catalogue and
downloaded by `pveam`. The exact template is recorded. Default resource allocation is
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
plan with `--apply --resume` only when the record supports it. Inspect ambiguous
partial storage or configuration instead of cleaning it up automatically.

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
  "max_tokens": 1024,
  "reasoning_effort": ""
}
```

Those uppercase values are placeholders, not a working default. Ollama can be used
through its supported OpenAI-compatible route; a native Ollama adapter is planned.
Enable `json_response_format` only after confirming the endpoint/model supports that
request field. `reasoning_effort` is omitted when empty. Set it only to a value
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

For a clean guest, inside the guest:

```bash
bash /opt/voicechat/current/scripts/prepare-runtime.sh --jobs 4 --install-service
```

This installs native build dependencies, checks the real Radeon as `voice`, builds the
pinned qwentts.cpp source/GGML revision and verifies both pinned GGUF sizes/SHA256s.
It reuses already correct shared model files. It installs an owned systemd service
with an accessible working directory and performs silent representative warm-up.

The new build explicitly links GGML statically to make binary deployment complete.
That is a recorded build-profile change from the original preflight, and needs a
target-machine smoke/latency comparison. It is not represented as already benchmarked.

An occupied port8080 belongs to a process, not to an environment-variable experiment.
Inspect it before replacing the old worker:

```bash
ss -ltnp 'sport = :8080'
systemctl status voicechat-tts --no-pager
```

If it is the old foreground preflight process, stop it in its original terminal. If
it is supervised elsewhere, stop its identified service. The installer never uses a
broad `pkill -f tts-server`. It can restart only a verified owned worker.

```bash
systemctl status voicechat-tts --no-pager
journalctl -u voicechat-tts -n 80 --no-pager
cat /var/lib/voicechat/tts-ready.json
```

Model loading and warm-up must finish before evaluating the first conversational turn.
Do not interpret the diagnostic “first PCM” figure as browser audible onset.

## Install local speech recognition

```bash
python3 /opt/voicechat/current/scripts/prepare-stt.py --install-service
```

The initial CPU profile uses English `base.en`; `--model small.en` is available for a
quality/latency comparison. Recognition performance on the four-core guest is not yet
measured. The GPU remains available for expressive TTS. See [STT details](STT.md).

The browser records explicitly, the application normalizes the submitted audio to
16 kHz mono WAV, and the local whisper.cpp `/inference` endpoint transcribes it.
The transcript is editable before Send. Hands-free VAD/turn taking is a later gate.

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

For the generated CA, pull **only the public certificate** on the Proxmox host:

```bash
pct pull <CTID> /etc/voicechat-proxy/root-ca.crt /root/voicechat-root-ca.crt
openssl x509 -in /root/voicechat-root-ca.crt -noout -fingerprint -sha256
```

Copy that certificate to Windows using your normal file-transfer method and confirm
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
