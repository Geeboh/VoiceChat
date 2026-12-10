# Use the authorized Radeon test LXC

The owner explicitly requested a new unprivileged Proxmox LXC with shared Radeon
access and SSH on 2026-12-10. This authorizes GPU runtime preparation, necessary native
compilation and inference/integration testing inside that newly provisioned guest.
It is a limited update to the earlier VM-only rule. Source/unit/package validation
and destructive lifecycle tests continue in the isolated VM. The old CT581 remains
historical; use the actual new CTID in the handoff, not an assumed old endpoint.

The owner has reported CT582 `ready_for_omp` after recovering Proxmox template-column
and description-format failures. Preserve that working guest. The corrected launcher
prompts with the next available cluster ID for future creation; this does not change
the existing handoff's target. Do not recreate a healthy guest to pick up provisioner
fixes. An early `--upgrade-provisioner` operation is for incomplete host provisioning,
not for updating an installed application.

Read `AGENTS.md`, `docs/GPU-TEST-LXC.md`, the supplied host handoff, and actual Git
status/history. Preserve current local changes, the test VM and existing evidence.
The published integration branch at `28c91368de2458e49bcdd14bb2422bbf09008b26`
already joins the earlier OMP history and the voice-tools branch. The GPU target
branch is based on it; inspect current branch heads rather than resetting local work.

1. Read the host-produced CTID, LAN IP, SSH username, source revision, client-key
   fingerprints and SSH host fingerprint/key. Automatic setup creates/verifies its
   dedicated client key inside root@CT580 by default; use the exact client CT/account
   and private-key path in the host receipt/handoff, not the absent old VM key path.
   Confirm host trust against the Proxmox report and make a real SSH
   connection. Do not disable host-key checking or request/send a private key.
2. Confirm the named account's noninteractive guest sudo, `voice` identity/groups,
   mounted model store and actual render node. Keep the distinction between mapped
   root inside an unprivileged LXC and Proxmox host root explicit.
3. Review and integrate the GPU provisioner source with the active checkout. Keep a
   source checkout separate from the immutable installed application. Publish reviewed
   work to the already authorized Geeboh/VoiceChat repository and pin tested revisions.
4. Prepare the pinned qwentts.cpp/Vulkan runtime in this GPU guest with its supported
   installer. Reuse verified cached model files. Start only the owned supervised TTS
   worker; identify any existing listener before changes. Keep host `amdgpu`, Jellyfin
   and the Agentic guest unchanged. No VFIO rebinding or broad device grants.
5. Require actual RX5700XT/RADV selection and synthesize known speech. Record native
   source/model/build hashes, startup/warm-up, first PCM, full generation, audio duration,
   real-time factor and cancellation behaviour. Preserve generated audio privately for
   listening. Enumeration alone is not an inference result or a voice-quality rating.
6. Add real CPU STT in the target as needed for the native conversation path, recovering
   the existing local LLM configuration rather than inventing a URL. Observe the
   uncensored-model requirement for every production role/fallback. Test endpoint
   protocol success and model qualification remain separate.
7. Configure the actual LAN HTTPS origin and expose the application through it. Keep
   internal native service ports on loopback. Run automated checks in the VM where
   appropriate and use the actual Windows/Firefox/client devices for their acceptance.
8. Record live command output, structured stages, readiness, failure reasons and current
   process/service state. Inspect a failed background job promptly; do not wait for a
   global timeout while assuming it is healthy. Bound retries and preserve partial reports.

The application is still a foundation: contracts/manuals do not implement all voice,
clone or scene operations. Continue the smallest useful native conversation and
voice-tool slices while keeping evidence honest. Update state, requirements, validation
and the manifest, validate in the VM and publish reviewed results. Do not mark M1
complete solely because SSH, Vulkan enumeration or fixture tests passed.
