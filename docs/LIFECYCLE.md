# Install, update, uninstall, and recovery

The GitHub entry point is [`bootstrap.sh`](../bootstrap.sh). It installs the runnable
VoiceChat application foundation into an **Ubuntu 24.04 guest**. Runtime/model
preparation and LAN HTTPS setup are separate explicit steps. A successful
application install does not mean an LLM, speech recognizer, synthesizer, or
trusted browser microphone connection has been configured.

**Development and acceptance use an isolated Ubuntu 24.04 VM.** Run all builds,
application execution, automated tests and lifecycle mutations there. CT581 was
removed after preflight; it is not a working installation to adopt. Keep the source
checkout separate from the installed release and use VM snapshots for clean-install,
rollback and uninstall tests. See [development policy](DEVELOPMENT-ENVIRONMENT.md).

## Supported layout

| Location | Purpose | Default uninstall |
| --- | --- | --- |
| `/opt/voicechat/releases/<commit>` | Immutable application source releases | Remove |
| `/opt/voicechat/current` | Atomic pointer to active code | Remove |
| `/opt/voicechat/previous` | Pointer to previous code for rollback | Remove |
| `/usr/local/bin/voicechatctl` | Local lifecycle entry point | Remove |
| `/etc/voicechat` | Configuration, token, backend settings | Preserve |
| `/etc/voicechat-proxy` | Dedicated HTTPS configuration, public CA, private backup history | Preserve |
| `/var/lib/voicechat` | Application state and build cache | Preserve |
| `/var/lib/voicechat-proxy` | Optional local HTTPS CA/certificate state | Preserve |
| `/var/log/voicechat/lifecycle.jsonl` | Lifecycle stage history | Preserve |
| `/opt/models/voice-chat/voicechat-assets` | New application audio assets | Preserve |
| `/opt/models/voice-chat/audio` | Earlier preflight audio library | Preserve; not automatically imported |
| `/opt/models/voice-chat/tts` | Shared model weights | Preserve |
| `/opt/voicechat-runtimes` | Optional pinned native runtime cache | Preserve |
| `voice` / `voicechat-proxy` accounts and supplementary groups | Service identities | Preserve |

Only units containing `# Managed by Geeboh/VoiceChat` are removed. Those units
are `voicechat.service`, and, if installed, `voicechat-tts.service`, `voicechat-stt.service`, and
`voicechat-https.service`. Existing Jellyfin, other Caddy instances, preflight
TTS launchers, and other LXCs are outside this lifecycle manager.

The web service binds loopback at port 8765. The LAN interface is an explicitly
configured HTTPS proxy. The native synthesizer remains on its configured local
port (normally 8080); application updates do not rebuild or replace model files.

## Install directly from GitHub

Run these commands **inside the isolated Ubuntu 24.04 VM**, as root. Prepare a mounted
model/data filesystem at `/opt/models` and GID1000 access to the intended test namespace.
Use a VM-owned volume or isolated test dataset for lifecycle and preservation checks.
The installer creates/reuses `voice` and its group memberships. It checks that
`/opt/models` exists as a directory; it does not itself prove a mount or a production
host's GID mapping. The native runtime preparers additionally require an actual mount.

```bash
curl -fsSL https://raw.githubusercontent.com/Geeboh/VoiceChat/main/bootstrap.sh -o /tmp/voicechat-bootstrap.sh
bash /tmp/voicechat-bootstrap.sh install --ref main
```

For the specified apt-cacher-ng installation:

```bash
bash /tmp/voicechat-bootstrap.sh install --ref main --apt-proxy http://192.168.1.106:3142
```

An equivalent pipe invocation is supported when inspection is not needed:

```bash
curl -fsSL https://raw.githubusercontent.com/Geeboh/VoiceChat/main/bootstrap.sh | bash -s -- install --ref main
```

`main` is resolved once through GitHub to a full commit SHA; the source archive
then comes from that immutable SHA. For a reproducible rollout, replace `main`
in **both** the bootstrap URL and `--ref` with the reviewed full commit SHA.
The resolved revision is printed and retained in the installed release metadata.
Publish the integrated test revision before testing this GitHub entry point; it cannot
download a commit that exists only in an OMP checkout.

The bootstrap download needs `curl`, `python3`, working DNS, and HTTPS access
to GitHub's API/raw-content/archive hosts. Ubuntu's package stage installs
Python, curl, CA certificates, FFmpeg, and OpenSSL; it does not upgrade the OS.
`--skip-packages` skips that stage for an already prepared or offline guest.
It does not install missing prerequisites by some other route.

The installer rejects a Proxmox host and unsupported guests. The optional production
`bootstrap.sh proxmox` entry point is a different operation: it invokes a host
provisioner, previews by default, and requires `--apply` to create a container. Choose
and inspect a free CTID explicitly; do not use the removed CT581 as an assumed default.
Test that provisioner only in an isolated nested Proxmox environment with test storage.
It is not a substitute for native VM lifecycle testing or authorization to change the
production parent host. See [installation](INSTALL.md).

### What installation does

1. Resolve the requested source revision and safely extract its archive. Reject
   traversal paths, links, special files, duplicate entries, oversized packages,
   missing manifest entries, and changed hashes.
2. Acquire a guest lifecycle lock, verify fixed managed locations, and record
   stages in a structured lifecycle log. Re-running a failed install rechecks
   actual state rather than trusting a previous success flag.
3. Install guest packages with bounded APT timeouts/retries. An optional HTTP
   cache is configured without intercepting HTTPS APT traffic.
4. Reuse the existing `voice` account and group. If only the `voice` group exists,
   create the account with that explicit group; do not attempt to create it a
   second time. Preserve an existing account's UID, GID, home, and shell.
5. Add supplementary `render` and numeric GID 1000 group access. The installer
   never renumbers an existing group. Host GID mapping and `/dev/dri` attachment
   are the separate Proxmox provisioning step's responsibility.
6. Create only named application directories. Require `/opt/models` to exist;
   do not silently place an assumed array under a new root-filesystem directory.
   Shared directory trees are never recursively chowned or chmodded.
7. Generate a private random access token for a new config, preserving existing
   config on subsequent runs. Config is root-owned and readable by the service
   group; it must not be writable by that group or by everyone.
8. Stage root-owned immutable code, run the app's configuration/import self-check
   as `voice`, then switch `current` atomically. The service uses an accessible
   working directory rather than inheriting `/root`.
9. Start the managed application and verify its own web health response. If that
   check fails, restore the previous code pointer and unit and try to restore
   the old running state. An unrelated occupied port causes a refusal; the
   installer does not kill its owner.

This protects against accidental corruption and incomplete packages. The manifest
is downloaded with the repository, so it is **not an independent signature** of
the maintainer or a defense against a compromised repository/commit. Do not
describe this bootstrap as cryptographically authenticated beyond its actual
HTTPS/commit/hash checks. Release signing is a later distribution hardening task.

### Historical preflight data

CT581 and its service endpoint are no longer available. Preserve its benchmark
records and any separately retained model/media files as historical assets; do not
recreate or try to adopt that container for testing. Configure actual VM backends.
An occupied service port still requires identifying its real owner before an intended
replacement through that process's own supervisor; the installer does not terminate
unrelated workers.

The app asset root remains distinct from the previous CLI audio library. Neither the
installer nor the archive browser treats retained preflight files as disposable.

## Update

Installed entry point:

```bash
voicechatctl update --ref main
```

Directly from GitHub, including when the local wrapper needs replacement:

```bash
curl -fsSL https://raw.githubusercontent.com/Geeboh/VoiceChat/main/bootstrap.sh | bash -s -- update --ref main
```

Use a reviewed full commit for controlled updates. Updates preserve configuration,
accounts, audio, model weights, runtime builds, and application state. The first
bootstrap version performs no data-schema migration; future migrations must
include an explicit backup/compatibility plan before this contract is changed.

`--no-start` stages and selects code without starting or enabling the service.
If the managed web service was running, it is stopped. An already enabled unit
remains enabled and may start the selected code on the next boot. This option is
useful while configuring the backend/proxy; it does not establish web health.

Old releases are retained to support rollback. Automatic release pruning is not
implemented. Inspect disk usage and keep the active/previous releases if doing
an explicit administrative cleanup. Shared audio retention is a separate feature.

## Rollback

```bash
voicechatctl rollback
```

The previous release receives the same self-check and web-health validation
before the rollback is accepted. Code rollback preserves config and data; it
cannot undo an independently changed model, a user edit to config, or a future
incompatible database migration. A configuration incompatible with the previous
app causes the self-check to fail before switching.

## Diagnose and resume

```bash
voicechatctl doctor
systemctl status voicechat --no-pager
journalctl -u voicechat -n 100 --no-pager
```

Doctor reports source integrity, selected revisions, service status, and web
liveness. `model_readiness: not_checked` is deliberate: successful HTTP liveness
does not establish successful model synthesis or end-to-end browser operation.
It prints a diagnostic report and does not repair or restart anything.

After a failure, inspect `/var/log/voicechat/lifecycle.jsonl` and the package/service
output, fix the reported prerequisite, and rerun the same install/update command.
The managed code marker allows the same installation to resume. A directory with
unknown ownership is refused; it is never silently adopted or recursively cleared.

Local `doctor`, `rollback`, and `uninstall` use the installed lifecycle code and
do not require GitHub connectivity. A downloaded entry point can also use that
installed code when present.

## Uninstall directly from GitHub

```bash
curl -fsSL https://raw.githubusercontent.com/Geeboh/VoiceChat/main/bootstrap.sh | bash -s -- uninstall
```

Or use:

```bash
voicechatctl uninstall
```

Uninstall removes only the marked app code directory, owned service units, and
local command wrapper. It refuses unexpected symlinks, an unowned service/command,
or any mounted filesystem under the app code directory before deleting code.

There is intentionally no broad `--purge` switch. Config, private access token,
certificates, state, model cache, clone references, recordings, exports, service
accounts, logs, and APT proxy settings remain. Delete those only through a
separate explicit retention or administrator action with a known target. The
shared model array is never a recursive uninstall target.

## Validation boundary

Record real VM lifecycle acceptance separately: actual account/package/systemd work,
fresh install, repeat, pinned update, controlled failure recovery, rollback and
preservation-checked uninstall/reinstall. Compare hashes of the intended preserved
test data. VM-volume results do not establish production ZFS/bind-mount backup or
Proxmox mapping behaviour; those belong to their own supported-deployment gates.

Automated tests exercise manifest verification, hostile archive entries,
existing-group reuse, idempotent source staging, private-umask traversal, source
and release path containment, occupied-port refusal, failed-candidate isolation,
failed-health rollback, proxy validation, ownership checks, and preservation of
state/config/shared models on uninstall. They use temporary directories and
mock account/APT/systemd mutations. Run those automated tests inside the test VM too.
Fixture passes do **not** claim a fresh Proxmox creation, real systemd restart,
browser certificate trust, GPU workload, or acoustic quality. Exact evidence belongs
in the validation record with its environment, source revision and observed scope.
