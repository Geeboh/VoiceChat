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
| OMP client | Root in existing running CT580; automatic dedicated client key, override with `--omp-client-ctid` |
| Application | VoiceChat foundation installed from the selected immutable source revision |
| Diagnostics | Actual render-device open, Vulkan identity, model-store access, SSH/sudo configuration and service readiness |

The host keeps `amdgpu` and the existing shared GPU arrangement. The script does not
unbind the GPU, use VFIO, attach `/dev/kfd`, or grant all DRM devices. Automatic key
preparation writes only its dedicated key directory in the existing OMP client; it
preserves unrelated client keys and SSH configuration. Native TTS preparation and
actual inference follow through OMP after handoff.

## Automatic OMP client key

No manual key-generation or copying step is required. On `--apply`, the launcher
uses `pct exec` to prepare a dedicated Ed25519 key as root inside the running OMP
client, which defaults to CT580. The private key stays there:

```text
/root/.ssh/voicechat/ct-582/id_ed25519
```

Only the validated public half is exported onto Proxmox, by default to
`/var/lib/voicechat-provision/582-omp-client-580.pub`. Its companion receipt at
`/var/lib/voicechat-provision/582-omp-client.json` records the client CT, account,
private-key **path**, public-key identity and target CT. The handoff uses this receipt
to tell OMP exactly which identity file to use.

The new key has an empty passphrase for unattended OMP use and is held in a private
root-owned directory with restrictive file permissions. Repeated application verifies
and reuses the managed pair. An owned private key can recreate a missing public half;
an absent private half, mismatched pair or unowned existing state is reported clearly
and preserved. Resume requires the original frozen key identity and cannot rotate it.

Use `--omp-client-ctid ID` if the root account running OMP is in another existing
LXC. The client must already be running and have Python3 and OpenSSH client tools.
The helper does not start/stop it, install packages in it or modify its general SSH
configuration. It never copies a client private key to Proxmox or the new guest.

`--ssh-public-key FILE` remains optional for an existing external client key. An
existing valid file is used as supplied. If the named file is absent, the launcher
automatically prepares the dedicated key in the selected OMP client and exports the
public half to that path. A different or invalid existing file is not overwritten.
The old manual-copy example depended on a VM-workflow key that was absent on the
owner's client; it has been replaced by this automatic flow.

## Download and preview on Proxmox

Run as root on the Proxmox host. The launcher uses the complete existing provisioner,
which downloads and validates the repository source manifest before creating a guest.

```bash
curl -fsSL \
  https://raw.githubusercontent.com/Geeboh/VoiceChat/feature/gpu-test-lxc/create-voicechat-gpu-lxc.sh \
  -o /root/create-voicechat-gpu-lxc.sh

bash /root/create-voicechat-gpu-lxc.sh \
  --ctid 582 \
  --omp-client-ctid 580 \
  --apt-proxy http://192.168.1.106:3142
```

Preview resolves the source and prints the base plan plus the automatic SSH plan.
It retains a private download/log directory, without creating a container or client
key. If the public key is absent, its fingerprint and the complete frozen SSH plan
are resolved during `--apply`; the base preview explicitly omits that unresolved
section. Actual host device, allocation and guest checks run during application.
Omit `--apt-proxy` if the cache is not reachable.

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
  --omp-client-ctid 580 \
  --apt-proxy http://192.168.1.106:3142 \
  --apply
```

Resource flags include `--cores`, `--memory` in MiB and `--disk` in GiB. The launcher
also supports `--storage`, `--template-storage`, `--bridge`, `--models-host`, `--pci`
and `--ssh-user`; use `--help` for their defaults. The entire automatic key preparation
and guest setup is launched by the one `--apply` command.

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
source revision and remaining checks. Automatic setup also records the client CT,
root account and exact private-key path from the host-controlled receipt. The first authenticated connection **from the
OMP client** remains pending until that client performs it. Server readiness alone
does not prove LAN firewall reachability or possession of the corresponding private key.

On the OMP machine, use the appropriate private key, compare the SSH host fingerprint
against the Proxmox handoff, then test the actual account:

```bash
ssh -i /root/.ssh/voicechat/ct-582/id_ed25519 omp@GUEST_LAN_IP \
  'id && sudo -n true && hostname && systemctl is-system-running'
```

Run that command inside the OMP client, using the report's real account/IP and key
path. OMP can configure normal SSH host-key verification from the report; do not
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
