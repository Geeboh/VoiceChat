# Project state

Last consolidated: 2026-12-09. Package version: `0.1.0-bootstrap`.

## Intent and priority

The owner wants the most expressive and lifelike local conversation practical on the
existing hardware. Voice cloning and standalone generation are secondary. The browser
must work from Windows over the LAN. A pleasant, interruptible conversation matters
more than a small isolated kernel-speed gain.

## Established facts

- CT 581 is removed from active deployment and must not be recreated or treated as a
  development prerequisite. Production Proxmox LXC provisioning remains supported
  without a fixed container ID.
- The production LXC path retains managed render-device attachment, the verified
  GID1000 mapping, the models-array bind mount, and reuse of the existing service
  account. Actual Proxmox acceptance remains a separate target gate.
- Historical owner-supplied RX 5700 XT measurements remain in
  `docs/VERIFIED-BASELINE.md` and `config/verified-baseline.json`. They include
  successful Vulkan synthesis, warm short first-PCM around 54–57 ms, and long-response
  RTF around 0.21. They are historical hardware evidence, not measurements from this
  workspace or a test VM.
- The test host is an LXC with QEMU 8.2.2, `qemu-img`, `cloud-localds`, and `/dev/kvm`.
  It has 16 effective CPUs and no observed cgroup memory or PID cap.
- An RX 5700-class Navi 10 GPU is bound to `amdgpu` and accessible to this root
  process. The test VM has no `/dev/dri` device. Do not detach or rebind the host GPU.
- An isolated Ubuntu 24.04 VM booted with 8 vCPUs and 16 GiB RAM. Its cloud image
  matched Ubuntu's published SHA-256 `04e8f2461a16a44e78a370284471f29616cdd9baf1893df25807b71f985b6c94`.
  The `pristine-cloudinit` qcow2 snapshot exists.
- No `/etc/voicechat` configuration, installed VoiceChat app, local LLM, Ollama,
  Whisper, or TTS service exists in the VM. Fresh VM installation, GPU inference,
  runtime benchmarks, M1 acceptance, and M2 implementation remain unverified.

## Delivered in this bootstrap

An executable application foundation, lifecycle tools, optional host and native runtime
provisioning, local HTTPS setup, selected legacy diagnostic helpers, and the complete
design/build handoff. The foundation provides explicit turn submission and browser
TTS streaming. It is not the continuous conversational state machine specified for
M2. See `docs/APP-FOUNDATION.md` for endpoint-level scope.

`docs/VALIDATION.md` records checks actually performed and separates them from VM
acceptance and production target gates. Unit/fixture checks do not certify a fresh VM,
real local inference, physical Radeon performance, Windows/Firefox audio, or actual
Proxmox provisioning.

## Decisions to preserve

1. Keep qwentts.cpp/Vulkan as the first expressive TTS adapter; do not replace it based
   on generic llama.cpp speed claims. Explore alternative engines only behind contracts.
2. Keep the response LLM and voice director in one generation initially. Delivery is
   free text. The foundation uses a fixed prompt and strict validation with visible
   errors. Capability-conditioned prompting and neutral fallbacks are M3 work.
3. Use one resident TTS worker, silent warm-up and explicit readiness. Memory priority
   is an optional eviction hint to benchmark, not a VRAM lock.
4. Start STT on the CPU so the TTS GPU path remains predictable. Compare recognition
   quality and total latency before moving STT onto the shared GPU.
5. Preserve immutable model caches, existing accounts/GIDs, and shared array ownership.
6. Retain separate CustomVoice and cloning capability paths. Do not promise expressive
   cloning from a checkpoint whose runtime rejects instructions.
7. Use FLAC/native originals for references and masters, Opus for listening archives,
   explicit WAV export, and reversible Trash before permanent deletion.
8. Prefer a modular native installation over adding a container engine inside the LXC.

## Active milestones

M0 implementation exists, but its isolated Ubuntu 24.04 VM install/update/rollback and
restore acceptance is pending. Production LXC provisioning and actual Proxmox device,
mount, identity, and lifecycle acceptance remain separate.

M1 is open. The VM gate can cover configured local inference where available, CPU
inference, automated browser flows with a simulated microphone, HTTPS, audio-library
operations, diagnostic self-analysis, and lifecycle recovery. These do not replace
physical Windows/Firefox/microphone/audio acceptance over the trusted LAN.

M2 remains unimplemented until source supports its continuous conversation state
machine, incremental segmentation, bounded queues, and generation-wide cancellation.
The GPU test matrix is required before GPU optimization claims; it does not make M2
complete.

## Unresolved inputs

- The real local LLM base URL, exact model ID, authentication method, structured-output
  ability and response speed have not been supplied. Configure these locally; no
  invented endpoint is embedded in the package.
- Physical Windows/Firefox trust, microphone and playback, audio quality, and actual
  Proxmox behavior remain unverified target gates.
- Physical Radeon GPU performance and GPU passthrough into an isolated VM remain
  unverified. If requested GPU access is unavailable, GPU tests must fail explicitly;
  CPU inference and hardware-independent tests can continue.
- Human voice/style ratings and preferred assistant/reference voice are not recorded.
- Cloning quality, CPU STT quality/latency, sustained browser playback, long idle tests,
  double-talk behavior and complete cancellation remain to be measured.

## Next implementation step

Use the [isolated VM workflow](docs/VM-TESTING.md), then complete feasible M0 and
M1 gates with real local services, CPU inference, and browser automation. Do not
claim Radeon performance, physical Windows/Firefox/audio acceptance, or actual
Proxmox behavior from VM evidence. Continue M2 implementation independently.
