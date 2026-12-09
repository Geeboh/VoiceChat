# Installation and first use

**Current development policy:** CT 581 was removed after preflight. All builds and
tests run inside an isolated test VM. The production LXC path remains supported;
do not use it to replace the VM testing workflow. See
[development and testing](DEVELOPMENT-ENVIRONMENT.md).

## Choose the correct entry point

| Situation | Action |
| --- | --- |
| A prepared Ubuntu test VM exists | Run the guest installer there; configure and qualify local backends |
| You want a new guest from scratch | Run the `proxmox` bootstrap on the host with a free CTID |
| Ubuntu24.04 is already prepared elsewhere | Provide the shared storage/GID/render access, then run the guest installer |
| You only want to work on the source | Clone the repository and run the package checks; do not run a root installer |

The supplied scripts target the measured Ubuntu24.04/Proxmox/RADV environment. They
do not install GPU drivers on the host or take exclusive ownership of the Radeon.
Keep the existing Jellyfin and Agentic guest configurations unchanged.

## Historical CT 581 adoption example

The original preflight CT581 has been removed. The example below describes the earlier
adoption path and is not a current deployment instruction. Do not run `pct exec 581`
unless a separately authorized actual guest exists; testing belongs in the VM.

The earlier working guest had the useful prerequisites: nesting/keyctl, the managed
render device, `voice`, `render`, shared GID1000 and `/opt/models`. Install the
foundation from the Proxmox host:

```bash
pct exec 581 -- bash -s <<'GUEST'
set -eu
curl -fsSL https://raw.githubusercontent.com/Geeboh/VoiceChat/main/bootstrap.sh \
  -o /tmp/voicechat-bootstrap.sh
bash /tmp/voicechat-bootstrap.sh install --apt-proxy http://192.168.1.106:3142
GUEST
```

For a frozen build, substitute a reviewed full commit for `main` in that URL and add
`--ref <the-same-commit>` to the command. Do not rerun the old creator or destroy the
guest to install this application.

The application initially points TTS at `http://127.0.0.1:8080`, matching the working
preflight server. If that server is running, the Voice Laboratory can use it directly.
The new audio registry is `/opt/models/voice-chat/voicechat-assets`; the preflight
`audio`, `exports`, model cache and reports are retained.

## New guest from scratch

On the Proxmox host:

```bash
curl -fsSL https://raw.githubusercontent.com/Geeboh/VoiceChat/main/bootstrap.sh \
  -o /tmp/voicechat-bootstrap.sh
bash /tmp/voicechat-bootstrap.sh proxmox --ctid 581 \
  --apt-proxy http://192.168.1.106:3142
bash /tmp/voicechat-bootstrap.sh proxmox --apply --ctid 581 \
  --apt-proxy http://192.168.1.106:3142
```

Use a different free ID, for example `--ctid 582`, if keeping the working CT581 while
validating a clean build. The script refuses any occupied cluster ID, remaining
storage allocation or ambiguous runtime scaffold. It has no destroy/recreate mode.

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
pct pull 581 /etc/voicechat-proxy/root-ca.crt /root/voicechat-root-ca.crt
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
