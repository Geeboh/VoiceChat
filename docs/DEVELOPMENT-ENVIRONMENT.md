# Development and testing environment

## Authorized GPU target added 2026-12-10

The owner explicitly requested a new unprivileged Proxmox LXC with shared Radeon
access and SSH for OMP. [GPU-TEST-LXC.md](GPU-TEST-LXC.md) defines that limited target.
Native runtime preparation, necessary compilation and GPU inference/integration
testing may run inside this new guest. Source/unit/package validation and destructive
lifecycle tests continue in the isolated VM. The host remains on `amdgpu`; there is
no authorization to rebind it, replace occupied guests or delete shared model data.

This explicit request supersedes older blanket prohibitions on external LXC testing
for this named GPU target only. It does not resurrect the old preflight endpoint. The
launcher prompts with Proxmox's next available cluster VM/LXC ID; Enter accepts the
suggestion and `--ctid ID` bypasses the prompt. The owner-reported ready CT582 is an
existing target, not a fixed default to recreate. Resume requires the original ID.

## General VM workflow

Apart from the authorized target above, the owner requires **builds and testing inside an isolated test VM**. The previous
voice-preflight LXC 581 was removed; it is not an available target or a deployment
dependency. Preserve its recorded benchmark evidence as historical evidence.

Source editing, architecture and contract authoring can take place in the development
checkout. Application execution, native compilation, automated tests, dependency and
model installation, integration/browser tests and lifecycle mutation tests belong in
the VM. Keep the source checkout separate from the installed test application. Use
VM snapshots/restoration for clean-install and destructive lifecycle tests.

GitHub's Ubuntu VM runner can run source and fixture checks. It does not provide the
owner's Radeon or demonstrate local microphone/speaker, native inference or Proxmox
acceptance. Record the actual environment for every evidence item.

Nesting is enabled in the owner's development environment. Attempt GPU-specific tests
there. First inspect virtualization and device access, then confirm Vulkan device
identity and actual accelerated inference. Nesting does not itself prove that a
physical GPU is exposed to a nested VM. Reject silent software-Vulkan fallback when
the test asks for the Radeon. Report the observed limitation and diagnostics before
declaring a GPU gate blocked; continue independent CPU, protocol and lifecycle work.

Do not detach or rebind the shared parent GPU, change unrelated production host
configuration, recreate the historical preflight deployment, or weaken isolation
to make a test pass. A deliberately selected fresh guest may reuse a currently free
number without inheriting the former deployment's identity or evidence. Production LXC provisioning
remains a supported installation path and should be tested in an isolated nested
Proxmox environment when available; simulated provisioning fixtures remain labeled.

Track implementation, automated VM verification, real backend/GPU acceptance, browser
acceptance and subjective listening separately. An unavailable external service blocks
the dependent acceptance gate, not all independent development. Preserve milestone
IDs and reconcile the actual active OMP checkout before applying these additions.

This policy supersedes earlier instructions that describe CT 581 as a working guest
to adopt. Existing installers need no external LXC for development. Examples in older
installation documents that assume CT 581 exists are historical and must not be run
against an assumed deployment.
