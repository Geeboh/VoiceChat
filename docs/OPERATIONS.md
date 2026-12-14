# Operations and recovery

## Routine status

Inside the guest:

```bash
voicechatctl doctor
systemctl status voicechat voicechat-tts voicechat-stt voicechat-https --no-pager
journalctl -u voicechat -u voicechat-tts -u voicechat-stt -n 100 --no-pager
```

Optional units may legitimately be absent. Application `/health` is scoped to the
application; TTS warm-up has its own record at `/var/lib/voicechat/tts-ready.json`.
Inspect explicit readiness rather than counting processes matching a loose name.

## Update and rollback

```bash
voicechatctl update --ref <reviewed-full-commit>
voicechatctl doctor
voicechatctl rollback
```

The lifecycle stages code by revision, validates it before switching and retains a
previous release. Configuration and user data are preserved. Model/runtime source
pins are not automatically upgraded when app code changes. Review the change notes,
back up private config/state and record the current commit before a production update.
If a candidate fails after the switch, the installer restores the old links and unit.
For a previously running service, `recovered` in the lifecycle log means both the
old web endpoint and managed unit passed their checks. The update still exits
unsuccessfully. If recovery also fails, the error reports both failures.

The current foundation has no production metadata migration system. When SQLite is
added, each migration needs an explicit backup and rollback-compatibility policy.
Restoring old code cannot automatically undo an irreversible data migration.

## Common faults

| Symptom | Check/action |
| --- | --- |
| `cannot bind 127.0.0.1:8080` | `ss -ltnp 'sport = :8080'`; identify the owner before changing anything. Do not start another model copy. |
| `/root` permission messages | Service WorkingDirectory and nonroot launch context; do not chmod `/root`. |
| `voice` group already exists | Reuse `getent group voice` and explicit primary GID; do not create a conflicting user-private group. |
| Vulkan shows only software renderer | Guest render node/group access and Mesa device selection. `vulkaninfo` must identify RADV/NAVI10. |
| Shared mount appears but writes fail | Numeric GID1000 map, service supplementary groups, parent traverse ACL and actual write test. Do not recursively chown the array. |
| First request is slow | Confirm resident worker and successful warm-up; inspect prompt build/prefill, driver and memory observations. Do not assume eviction. |
| Systemd warning | Check `systemctl is-system-running`, failed units and D-Bus; ensure nesting/keyctl before weakening isolation. |
| APT/cache unavailable | DHCP/default route, DNS, guest clock, proxy host/port and bounded `apt-get update`; `pct exec true` is not network evidence. |
| Microphone API missing/denied | Trusted HTTPS origin, browser permission/device and Windows privacy settings. Do not disable TLS checks. |
| Directions spoken aloud | Structured response validation and separate `input`/`instructions`; inspect the actual backend capability. |
| TTS ignores numeric speed | Pinned qwentts parses but ignores `speed`; use its supported instruction path or explicit audio editing. |
| Clone won't accept instructions | Base and CustomVoice differ; use a separately validated cloning path and honest UI controls. |
| Resume refused | Compare saved source revision/plan and actual state. Preserve ambiguous CT/storage evidence; no broad recursive cleanup. |

## Backup scope

| Location | Back up? | Reason |
| --- | --- | --- |
| `/etc/voicechat` | Yes, private | Access token, local endpoints, runtime provenance and settings |
| `/var/lib/voicechat` | Yes, selectively | Saved conversations, personas, pronunciation, clone registry and managed reference copies, unfinished jobs and private qualification evidence |
| `/opt/models/voice-chat/voicechat-assets` | Yes | User recordings/references/generated masters and registry metadata |
| Legacy `/opt/models/voice-chat/audio` and `/exports` | Yes if still used | Existing preflight assets are not migrated/deleted |
| `/etc/voicechat-proxy` and `/var/lib/voicechat-proxy` | Yes, private | Certificate configuration and local CA keys; losing them changes browser trust |
| Model cache | Optional if reproducible downloads acceptable | Keep immutable revision/hash manifests even when weights are excluded |
| Code/runtime binaries | Rebuildable | Keep exact source/build provenance; signed/released artifacts may be cached |

The private state directory contains preset revisions, `personas.json`,
`pronunciation.json`, and unfinished Generation Studio jobs. Stop the application
before taking a coordinated state and asset backup. Restore both to a separate
guest with the same service-account ownership before switching versions. These
schema-v1 stores do not migrate unknown versions. Preserve unsupported state and
restore the matching program and snapshot rather than deleting it.

Include `conversations/`, `clone-studio/` and `model-qualification/` in the
same private snapshot as the asset registry. The Base worker's in-memory
voice list is not a backup. Keep model and runtime identities with the snapshot.
Deleting a saved conversation cannot erase previously exported or backed-up copies.

The Proxmox administration guide states that bind-mount contents are not backed up
by `vzdump`. Coordinate guest metadata and array snapshots/backups. Test a restore
to a separate guest/path and verify references, hashes and certificate identity.

## Review older generated audio

In Audio Library, choose a minimum age and preview the eligible IDs and byte
counts. Only completed local Studio outputs with matching receipts qualify.
Pinned, in-use, palette-associated and clone-owned assets stay in place.
Type `MOVE TO TRASH` to move the unchanged selection to recoverable Trash.
If the scope changes or the review expires, preview again. A partial move
reports both counts; review the remaining scope rather than repeating the old
confirmation. Nothing runs on a timer. Permanent removal is a separate action.

## Uninstall and retained data

```bash
voicechatctl uninstall
```

Owned application services/code are removed. Shared models/audio, private config,
state, certificate data, accounts and runtime build caches are preserved. The
application's audio purge is a separate scoped operation. Destroying an LXC is a
separate Proxmox action requiring an explicit backup/data decision; uninstall never
destroys the container or touches Jellyfin/Agentic.

For a later complete decommission, first inventory and back up retained locations,
confirm which are shared with other applications, then remove only the reviewed scope.
This package deliberately supplies no “delete everything under the array” shortcut.
