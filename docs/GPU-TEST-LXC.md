# Proxmox GPU test LXC and OMP handoff

On 2026-12-10 the owner explicitly requested a new unprivileged LXC with shared GPU
access and SSH so OMP can test native inference on the Radeon. This is an authorized
GPU test target alongside the isolated VM. The removed preflight deployment is
historical. The launcher prompts for a container number, suggests Proxmox's next
available cluster ID, and refuses occupied or ambiguous targets. An explicit
`--ctid ID` bypasses the prompt.

The owner has reported a successful `ready_for_omp` handoff for CT582 after recovering
two Proxmox compatibility failures in source `b6ee04a4cf2e4b84de67b45abeab62e5c178a38d`.
The repository fixes cover those failures for future creation and guarded early
recovery. That working guest does not need to be recreated. Its authenticated client
login, native inference and physical browser/listening checks remain separate gates.

## What the launcher creates

| Setting | Default |
| --- | --- |
| Container number | Prompt; Enter accepts Proxmox's next available cluster VMID |
| Guest | Ubuntu 24.04 amd64, unprivileged, `voicechat-<CTID>` |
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
client, which defaults to CT580. The private key stays there. For target CT582:

```text
/root/.ssh/voicechat/ct-582/id_ed25519
```

Every target-specific path is derived from the selected container number. For CT582,
only the validated public half is exported onto Proxmox, by default to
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
  --omp-client-ctid 580 \
  --apt-proxy http://192.168.1.106:3142
```

Preview resolves the source and prints the base plan plus the automatic SSH plan.
It retains a private download/log directory, without creating a container or client
key. If the public key is absent, its fingerprint and the complete frozen SSH plan
are resolved during `--apply`; the base preview explicitly omits that unresolved
section. Actual host device, allocation and guest checks run during application.
Omit `--apt-proxy` if the cache is not reachable.

### Container-number prompt

When `--ctid` is omitted, the launcher asks Proxmox for the next free ID with
`pvesh get /cluster/nextid --output-format json`, then displays it in the prompt.
Press Enter to use that number, or enter another unused numeric ID. VM and LXC IDs
share the cluster namespace, so the suggestion also accounts for existing VMs and
Proxmox's configured next-ID allocation policy. It is not simply the largest local
container number plus one.

The prompt reads from the controlling terminal. Without a terminal, supply `--ctid ID`;
the launcher does not silently accept a default from redirected input. A failed or
invalid next-ID response stops selection with an actionable error. Preview does not
reserve a number. If another guest claims it before application, normal cluster,
configuration and storage checks refuse the conflict; no existing guest is replaced.
Residual volumes, provision records or runtime directories can also require inspection
even when Proxmox reports a number free.

For unattended creation, use `--ctid ID`. For any resume, explicitly supply the original
`--ctid ID`; a resume never discovers a new target. The previous preflight CT581 has
no special allocation role: any deliberately selected free number represents a new
guest identity, without inheriting earlier measurements or state.

For a frozen version, download the launcher from a reviewed full commit instead of
the branch and pass `--ref` with that same commit. A branch is resolved once to an
immutable revision, which is printed and saved. No signature beyond the repository
trust boundary is implied by the source manifest.

## Create the guest

Use the same arguments with `--apply`. This example prompts for the target number:

```bash
bash /root/create-voicechat-gpu-lxc.sh \
  --omp-client-ctid 580 \
  --apt-proxy http://192.168.1.106:3142 \
  --apply
```

To retain the exact previewed target and source, add `--ctid` with the printed number
and `--ref` with the printed immutable revision. A second prompt may suggest a different
number if cluster allocations changed since preview.

Resource flags include `--cores`, `--memory` in MiB and `--disk` in GiB. The launcher
also supports `--storage`, `--template-storage`, `--bridge`, `--models-host`, `--pci`
and `--ssh-user`; use `--help` for their defaults. The entire automatic key preparation
and guest setup is launched by the one `--apply` command.

The template selector accepts both the older two-column catalogue and the current
three-column output ending with an architecture. It selects an official Ubuntu 24.04
amd64 template by its filename and validates any advertised architecture. Cached
templates are reused through `pveam download`, retaining Proxmox's checksum check;
the presence of a local archive alone does not authorize an unverified image.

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

After success, the host prints the report and retains target-specific files. For CT582:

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

On the OMP machine, create the dedicated `known_hosts` file using the exact entry from
the trusted Proxmox handoff and compare its fingerprint with that report. Then use the
report's actual target account, address and identity path. For target CT582:

```bash
ssh -i /root/.ssh/voicechat/ct-582/id_ed25519 \
  -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes \
  -o UserKnownHostsFile=/root/.ssh/voicechat/ct-582/known_hosts \
  omp@GUEST_LAN_IP \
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
with `--apply --resume --ctid ID`, using the original number. If `--ref` is omitted,
the launcher reads the original full
revision from the private saved record. The creator requires the same plan, key digest,
identity and source. A source-download failure before any record exists is retried
with the original invocation, without `--resume`.

The identity check understands Proxmox's actual description formats: a raw comment
such as `#VoiceChat bootstrap <identity>`, or a `description:` value with its encoded
trailing newline. It still requires the exact saved identity. A different marker,
conflicting descriptions, changed resources, unexpected mounts/devices, snapshots or
pending configuration are not accepted as a matching guest.

A successful `pct create` is recorded before post-create validation. If that validation
or a subsequent checkpoint write is interrupted, a later resume can reconcile the
recorded success only after checking the stopped guest, matching configuration,
cluster registration and root allocation. A private state backup and recovery event
record any accepted reconciliation. General ambiguous partial extractions remain
refused; the presence of a configuration file alone is insufficient.

### Early recovery with a corrected provisioner

Normal resume deliberately retains its saved source revision. Fetching a new launcher
does not silently replace that source. For an incomplete run that has **not started
the guest foundation installation**, the launcher supports an explicit
`--upgrade-provisioner` together with `--apply --resume --ctid ID --ref NEW_REVISION`.
Download the launcher from that same reviewed new revision. Repeat the original resource,
storage, proxy, SSH and OMP-client options.

The upgrade changes only the source revision and manifest identity, keeps a private
backup and source-history entry, and validates the original guest/plan first. It refuses
changes to the frozen resource or key plan and refuses a new source change once the
foundation stage has begun or completed. It is not an application update or a way to adopt an unrelated
container. A completed working guest such as the owner's CT582 should proceed directly
to OMP runtime testing.

If the source upgrade succeeds and a later stage fails, retry the same command.
An exact saved-plan match with the recorded applied upgrade is recognized as already
applied, so normal resume continues without another migration, backup or history entry.
This also works after a later foundation-stage failure; it does not permit a further
source change at that point. Normal `--resume` without the upgrade flag remains valid.

The known `b6ee04…` failure immediately after successful extraction has a narrowly
checked recovery path. Its original identity, failure record/events, stopped guest,
cluster registration, root volume and extracted Ubuntu files must agree. Unknown
legacy partial creates are retained for inspection. Neither this recovery nor source
upgrade destroys a guest, edits shared model content or grants wider GPU access.

A completed SSH stage is verified again on resume: IP addresses, effective SSH
configuration, sudo, model-store access and GPU checks are refreshed without reinstalling
packages or rewriting account/configuration state. Changed owned state must be diagnosed;
it is not silently replaced to force a pass.

The script changes no host firewall rules. If port22 is unreachable, inspect the actual
guest listener, address, Proxmox/datacenter firewall and LAN routing from the OMP client.
Keep credentials and full private diagnostic output out of public issues or commits.

## Acceptance boundaries and sources

Source/fixture checks run in the isolated CI VM. The owner-reported CT582 handoff is
actual target evidence for provisioning/access after compatibility recovery; it does
not certify a fresh run of the corrected launcher. First client SSH login, native
inference, Windows/Firefox and listening remain distinct evidence until executed.
GPU enumeration and opening a render node are access checks; only a real inference
workload establishes the requested native runtime path. See [the validation record](VALIDATION.md).

- [Proxmox container configuration and managed dev options](https://github.com/proxmox/pve-docs/blob/master/generated/pct.conf.5-opts.adoc)
- [Proxmox container toolkit and unprivileged guests](https://github.com/proxmox/pve-docs/blob/master/pct.adoc)
- [Proxmox template catalogue columns](https://github.com/proxmox/pve-manager/blob/master/PVE/CLI/pveam.pm)
- [Proxmox next free cluster ID](https://github.com/proxmox/pve-manager/blob/master/PVE/API2/Cluster.pm)
- [Proxmox description serialization](https://github.com/proxmox/pve-container/blob/master/src/PVE/LXC/Config.pm)
- [OpenSSH server authentication configuration](https://man.openbsd.org/sshd_config)
