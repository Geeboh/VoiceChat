# Installation and first use

**Current development policy:** CT 581 was removed after preflight. All builds,
application execution and automated tests run inside an isolated test VM. Use an
Ubuntu 24.04 VM for the native installation and service gates. The optional production
LXC path is separate; it does not replace VM testing. See
[development and testing](DEVELOPMENT-ENVIRONMENT.md).

## Choose the correct entry point

| Situation | Action |
| --- | --- |
| An isolated Ubuntu 24.04 test VM exists | Prepare its mounted model/data store, then run the native guest installer there |
| A test VM is not yet prepared | Prepare the isolated VM first; do not create an external LXC as a testing substitute |
| An optional production LXC deployment is being prepared | Use the separate Proxmox provisioner with an explicitly selected free CTID |
| You only want to edit source | Work in the checkout; run package checks and all other tests in the VM |

The native scripts target Ubuntu 24.04. The pinned accelerated TTS preparer additionally
requires the measured RADV/Navi10 profile. They do not install GPU drivers on the
parent host or take exclusive ownership of the Radeon. Keep existing Jellyfin and
Agentic guest configurations unchanged.

## Install in the isolated Ubuntu VM

Use an Ubuntu 24.04 VM with systemd running, working package/GitHub access, and a
deliberately mounted model/data filesystem at `/opt/models`. For lifecycle and cleanup
tests, use a VM-owned volume or isolated test dataset with test assets. A production
array is not disposable test storage. The attachment/mount method depends on the VM
environment and must be configured there; an empty directory is not evidence of a
mounted store.

The native runtime preparers require `/opt/models` to be an actual mount. The foundation
installer checks that the directory exists and that its service account can access its
owned data paths; an installation success alone does not prove a mount or host mapping.
The installer creates/reuses the unprivileged `voice` account and adds numeric GID1000
access. The mounted store must allow that group to use the intended test namespace.
Do not recursively change ownership of a shared array. A VM does not need the LXC
subordinate-GID mapping merely to have a local group numbered 1000.

Inspect the VM and mounted store before installing:

```bash
systemd-detect-virt --vm
systemctl is-system-running
findmnt --mountpoint /opt/models
getent group 1000
```

An absent GID1000 group can be created by the installer; a conflicting existing group
must be resolved without renumbering unrelated accounts. Run the installer as root
**inside this VM**, keeping the source checkout separate from the installed application:

```bash
curl -fsSL https://raw.githubusercontent.com/Geeboh/VoiceChat/main/bootstrap.sh \
  -o /tmp/voicechat-bootstrap.sh
bash /tmp/voicechat-bootstrap.sh install --ref main
voicechatctl doctor
```

For acceptance, replace `main` in both the URL and `--ref` with the same reviewed,
published full commit. A local unpublished commit cannot be fetched by the GitHub
bootstrap. If using the existing apt-cacher-ng service, add
`--apt-proxy http://192.168.1.106:3142` to the install command.

The application defaults TTS to `http://127.0.0.1:8080`; that address does not establish
that a worker exists. Configure and qualify actual VM backends in the sections below.
The audio registry is `/opt/models/voice-chat/voicechat-assets`. Historical preflight
media/model directories are preserved, but CT581 and its old endpoint are unavailable.

## Optional production Proxmox provisioner

This is a separate deployment path. To test Proxmox provisioning, use an isolated nested
Proxmox environment inside the test VM and its own test storage. Do not invoke the
provisioner on the production parent host merely to complete a development gate.

For a deliberately chosen production deployment, run on its Proxmox host. Set
`VOICECHAT_CTID` to an inspected, free cluster ID first; the example deliberately has
no numeric default and does not assume that the removed CT581 should be recreated:

```bash
: "${VOICECHAT_CTID:?Set VOICECHAT_CTID to an inspected, free cluster ID}"
curl -fsSL https://raw.githubusercontent.com/Geeboh/VoiceChat/main/bootstrap.sh \
  -o /tmp/voicechat-bootstrap.sh
bash /tmp/voicechat-bootstrap.sh proxmox --ctid "$VOICECHAT_CTID" \
  --apt-proxy http://192.168.1.106:3142
bash /tmp/voicechat-bootstrap.sh proxmox --apply --ctid "$VOICECHAT_CTID" \
  --apt-proxy http://192.168.1.106:3142
```

Pin the bootstrap URL and `--ref` to the reviewed commit when recording acceptance.
The script refuses any occupied cluster ID, remaining storage allocation or ambiguous
runtime scaffold. It has no destroy/recreate mode. Existing production guests are not
provisioning fixtures.

The official Ubuntu24.04 amd64 template is resolved from the Proxmox catalogue and
downloaded by `pveam`. The exact template is recorded. Default resource allocation is
4 cores / 16,384 MiB / 48 GiB root disk / no swap, with DHCP on `vmbr0` and startup at
host boot enabled for the new production-oriented guest.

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

The device node is discovered from PCI `0000:83:00.0`; the render GID is read from the
new guest. No assumption that the host's GID104 equals the guest's GID993 is made.
The host's GID1000 grant is added only when not already covered. Existing duplicate
subgid lines and other containers' mappings are not rewritten.

The creator scopes umask022 to Proxmox child commands, avoiding the mapped-root
extraction failure seen previously. Private state stays private. It tests actual APT
access with bounded retries before treating networking as ready.

On failure, preserve the printed error and `/var/lib/voicechat-provision/<CTID>.json`.
Retry the **same pinned source revision and plan** with `--apply --resume` where the
record supports it. Ambiguous partially created storage/configuration is deliberately
left for inspection. Resume does not mean indiscriminate cleanup of LXC files.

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
  "max_tokens": 1024
}
```

Those uppercase values are placeholders, not a working default. Ollama can be used
through its supported OpenAI-compatible route; a native Ollama adapter is planned.
Enable `json_response_format` only after confirming the endpoint/model supports that
request field. The application still validates the returned object when it is false.

If authentication is required, name an environment variable in `api_key_env` and
supply it through a root-controlled systemd environment file/drop-in. Do not place a
key in the URL, a public repository, or a shell command copied into a support log.

```bash
systemctl restart voicechat
voicechatctl doctor
```

## Install the pinned TTS worker

Run this inside the isolated Ubuntu VM only after the physical RX5700XT/RADV Navi10
device is actually exposed and accessible there. Nesting alone does not prove access.
This preparer qualifies the pinned Radeon/Vulkan path; it rejects llvmpipe and does
not provide a CPU qualification mode. If the device is unavailable, record the observed
limitation and continue CPU STT, lifecycle, protocol and independent implementation
work. Do not detach or rebind the parent GPU to make the test pass.

With the model store mounted and device access verified, run as root inside the VM:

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

1. Confirm `voicechatctl doctor` and the three configured local backends separately.
2. Audition one sentence with a neutral direction, then a clearly different direction.
3. Submit a typed conversational message; confirm only the answer is spoken and the
   direction appears separately in diagnostics/UI.
4. Record a short phrase, inspect its local transcription, edit if needed and submit.
5. Press Stop during speech; confirm the speaker stops and stale audio does not resume.
6. Save a short asset, export Opus/FLAC, then exercise Trash and Restore.
7. Record actual Windows/Firefox behavior, listening quality and stage timings in the
   acceptance record. A successful installer is not the final conversation quality gate.

Use `docs/ACCEPTANCE.md` for the full test matrix before enabling hands-free use or
calling the product ready.
