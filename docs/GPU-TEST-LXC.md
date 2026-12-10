# Proxmox GPU test LXC and OMP handoff

On 2026-12-10 the owner explicitly requested a new unprivileged LXC with shared GPU
access and SSH so OMP can test native inference on the Radeon. This is an authorized
GPU test target alongside the isolated VM. The removed preflight CT581 is historical;
the new launcher proposes CT582 and refuses any occupied or ambiguous ID.

## What the launcher creates

| Setting | Default |
| --- | --- |
| Guest | Ubuntu 24.04 amd64, unprivileged, `voicechat-582` |
| Resources | 8 cores, 16,384 MiB RAM, 64 GiB root disk, swap 0 |
| Storage | Root on `local-zfs`; official template on `local` |
| Network | DHCP on `vmbr0`; SSH on the guest's LAN address, port22 |
| Features | `nesting=1,keyctl=1`; onboot enabled |
| GPU | Host PCI `0000:83:00.0`, discovered `/dev/dri/renderD…` shared through managed `dev0` |
| Device permission | Guest root, actual guest `render` GID, mode0660 |
| Models | `/chunk01/ai-workspace/models` mounted at `/opt/models`, ACLs enabled, replication disabled |
| Shared group | Guest GID1000 maps to host GID1000; other IDs retain the unprivileged mapping |
| Service identity | Existing/new `voice` account and actual groups |
| OMP identity | Separate `omp` SSH user with key-only login and passwordless sudo inside this guest |
| Application | VoiceChat foundation installed from the selected immutable source revision |
| Diagnostics | Actual render-device open, Vulkan identity, model-store access, SSH/sudo configuration and service readiness |

The host keeps `amdgpu` and the existing shared GPU arrangement. The script does not
unbind the GPU, use VFIO, alter Jellyfin/Agentic, attach `/dev/kfd`, or grant all DRM
devices. Native TTS preparation and actual inference follow through OMP after handoff.

## Supply the public key belonging to OMP's machine

The launcher requires `--ssh-public-key FILE` on Proxmox. Supply the OpenSSH **public**
key whose corresponding private key is already usable by the account running OMP.
No private key is uploaded to Proxmox or the new guest. The script does not infer the
OMP key from Proxmox's own `authorized_keys`.

If OMP is running as root in Agentic CT580 and is using the key from the existing
VoiceChat QEMU workflow, the public key can be copied from Proxmox with:

```bash
pct exec 580 -- test -s /root/.local/share/voicechat-test-vm/id_ed25519.pub &&
pct exec 580 -- cat /root/.local/share/voicechat-test-vm/id_ed25519.pub \
  > /root/voicechat-omp.pub &&
ssh-keygen -lf /root/voicechat-omp.pub
```

The checks are chained so a missing key stops the copy. That path is an example from the
documented VM workflow, not an assertion about the current client filesystem. If OMP
uses another key or runs elsewhere, copy that client's `.pub` file instead. The launcher
rejects private-key material, malformed keys and authorized-key command/options syntax.

If a new client key is needed, create it on the OMP machine under a new, unused filename
using `ssh-keygen -t ed25519`, then transfer only its `.pub` file to Proxmox. Retain the
private key there with its normal restrictive permissions or SSH-agent arrangement.

## Download and preview on Proxmox

Run as root on the Proxmox host. The launcher uses the complete existing provisioner,
which downloads and validates the repository source manifest before creating a guest.

```bash
curl -fsSL \
  https://raw.githubusercontent.com/Geeboh/VoiceChat/feature/gpu-test-lxc/create-voicechat-gpu-lxc.sh \
  -o /root/create-voicechat-gpu-lxc.sh

bash /root/create-voicechat-gpu-lxc.sh \
  --ctid 582 \
  --ssh-public-key /root/voicechat-omp.pub \
  --apt-proxy http://192.168.1.106:3142
```

Preview resolves the source and validates the plan/key. It retains a private download
and log directory; it does not create a container. Actual host device, allocation and
guest checks run during application. Omit `--apt-proxy` if the cache is not reachable.

For a frozen version, download the launcher from a reviewed full commit instead of
the branch and pass `--ref` with that same commit. A branch is resolved once to an
immutable revision, which is printed and saved. No signature beyond the repository
trust boundary is implied by the source manifest.

## Create the guest

Use the same arguments with `--apply`. Pin `--ref` to the revision printed by preview
if the exact reviewed plan must be preserved:

```bash
bash /root/create-voicechat-gpu-lxc.sh \
  --ctid 582 \
  --ssh-public-key /root/voicechat-omp.pub \
  --apt-proxy http://192.168.1.106:3142 \
  --apply
```

Resource flags include `--cores`, `--memory` in MiB and `--disk` in GiB. The launcher
also supports `--storage`, `--template-storage`, `--bridge`, `--models-host`, `--pci`
and `--ssh-user`; use `--help` for their defaults.

The operation runs in the foreground. Private host output is retained at
`/var/tmp/voicechat-gpu-lxc-<CTID>.<random>/bootstrap.log`. Provision state and stage
events are retained under `/var/lib/voicechat-provision/`. Account setup, package
operations and diagnostics run inside the owned guest. Shared array ownership is not
recursively changed; test writes are limited to the guest's diagnostic namespace.
Guest diagnostics are retained privately in `/var/lib/voicechat-gpu-test/`, including
`access.log`, `access.jsonl` and `vulkan.txt`.

The named SSH account has administrative authority inside the unprivileged guest,
including access through the already requested shared model mount. It has no Proxmox
host login grant. Password and keyboard-interactive authentication and SSH root login
are disabled. The service user `voice` remains separate from the operator account.

## Read the OMP handoff

After success, the host prints the report and retains:

```text
/var/lib/voicechat-provision/582-handoff.md
/var/lib/voicechat-provision/582-handoff.json
/var/lib/voicechat-provision/582.json
/var/lib/voicechat-provision/582-events.jsonl
```

The canonical guest report is under `/etc/voicechat/gpu-test-handoff.{md,json}`, in
a root-owned directory. Use the host's trusted `pct` transport/report to obtain the
SSH host Ed25519 key and fingerprint. A copy under service-owned mutable state is
not the trust anchor for a new SSH connection.

The report records the actual IPv4 address, account, SSH command, client-key
fingerprints, guest host key/fingerprint, groups, model-store access, GPU results,
source revision and remaining checks. The first authenticated connection **from the
OMP client** remains pending until that client performs it. Server readiness alone
does not prove LAN firewall reachability or possession of the corresponding private key.

On the OMP machine, use the appropriate private key, compare the SSH host fingerprint
against the Proxmox handoff, then test the actual account:

```bash
ssh -i /path/to/the/omp-client-private-key omp@GUEST_LAN_IP \
  'id; sudo -n true; hostname; systemctl is-system-running'
```

Use the report's real account/IP. Configure normal SSH host-key verification; do not
disable it or accept a changed key without checking the new Proxmox-side fingerprint.
No SSH tunnel is required for eventual browser access: configure LAN HTTPS on the
application guest as documented in `INSTALL.md`.

Give OMP the report and [GPU-LXC-OMP.md](../prompts/GPU-LXC-OMP.md). It should deploy
the reviewed integration source, prepare the pinned native TTS worker, confirm actual
Radeon synthesis and record the result before making performance or voice-quality claims.

## Resume and failure handling

A failure retains the guest, root disk, source payload and logs. The script has no
destroy/recreate path. An unrelated occupied ID or leftover allocation is refused.
Do not use broad directory deletion to clear an unexplained Proxmox failure.

If a provision record was created, fix the reported cause and repeat the same options
with `--apply --resume`. If `--ref` is omitted, the launcher reads the original full
revision from the private saved record. The creator requires the same plan, key digest,
identity and source. A source-download failure before any record exists is retried
with the original invocation, without `--resume`.

A completed SSH stage is verified again on resume: IP addresses, effective SSH
configuration, sudo, model-store access and GPU checks are refreshed without reinstalling
packages or rewriting account/configuration state. Changed owned state must be diagnosed;
it is not silently replaced to force a pass.

The script changes no host firewall rules. If port22 is unreachable, inspect the actual
guest listener, address, Proxmox/datacenter firewall and LAN routing from the OMP client.
Keep credentials and full private diagnostic output out of public issues or commits.

## Acceptance boundaries and sources

Source/fixture checks run in the isolated CI VM. A passing unit suite is not a claim
that this launcher has created an LXC on the owner's Proxmox server. Actual host
creation, first client SSH login, native inference, Windows/Firefox and listening remain
distinct evidence until executed. GPU enumeration and opening a render node are access
checks; only a real inference workload establishes the requested native runtime path.

- [Proxmox container configuration and managed dev options](https://github.com/proxmox/pve-docs/blob/master/generated/pct.conf.5-opts.adoc)
- [Proxmox container toolkit and unprivileged guests](https://github.com/proxmox/pve-docs/blob/master/pct.adoc)
- [OpenSSH server authentication configuration](https://man.openbsd.org/sshd_config)
