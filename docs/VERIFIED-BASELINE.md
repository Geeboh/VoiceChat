# Verified hardware/runtime baseline

Evidence date: 2026-12-03. Consolidation date: 2026-12-09. These are measurements
supplied by the owner, not a claim that this development workspace accessed Proxmox.
The sanitized machine-readable record is `config/verified-baseline.json`.

## Hardware and successful access checks

| Item | Observed |
| --- | --- |
| GPU | AMD Radeon RX5700XT, RADV NAVI10, PCI vendor/device1002:731f |
| Dedicated VRAM | 7.984 GiB reported by amdgpu sysfs |
| Visible VRAM | 7.984 GiB; runtime reports ReBAR enabled |
| CPU | AMD EPYC7302, 16 physical cores /32 logical CPUs, AVX2/FMA |
| Host RAM snapshot | 503 GiB total,137 GiB available at that snapshot; not a guest allocation |
| Guest | Ubuntu24.04, unprivileged,4 cores,16GiB RAM,48GiB root disk,no swap |
| Driver/userspace | Host amdgpu; Mesa25.2.8; RADV Vulkan API1.4.318 |
| Device | Guest voice account opened `/dev/dri/renderD128` read/write |
| Storage | Shared models mount read/write/traverse and real write/rename/delete checks passed |
| Identity | Existing voice UID999/primaryGID22, renderGID993, sharedGID1000 |

The Radeon is also available to Jellyfin and another guest. Lack of concurrent use
is an operational expectation, not an enforced reservation. GPU memory counters in
these reports are whole-device observations. GTT capacity is not extra dedicated
VRAM or a promise that the guest can allocate hundreds of GiB.

## Exact software and model identity

| Component | Revision |
| --- | --- |
| qwentts.cpp | `2edb35f87b709a070b2d5379f77e5c52a1daa585` |
| Its GGML submodule | `ef4555b7aede4467a5de803b103615e0a5f30dd8` |
| Hugging Face model repository | `Serveurperso/Qwen3-TTS-GGUF` |
| Model revision | `b7ee2e8c7459c3bea99da23e3d178125a7d1713c` |
| Talker | `qwen-talker-1.7b-customvoice-Q8_0.gguf`,2,042,834,304 bytes |
| Codec | `qwen-tokenizer-12hz-Q8_0.gguf`,291,150,624 bytes |
| Voice | Ryan, English |
| Request output | PCM16 little-endian,24kHz,mono |
| Original CMake profile | Release, GGML_VULKAN=ON,4 build jobs |

The complete model SHA256s are in the machine-readable record and runtime preparer.
The loaded variant reports `custom_voice`, nine preset speakers, and no speaker encoder.
It must not be described as a tested cloning configuration.

## Timing observations

The uploaded bundle contains twelve completed requests and one intentional client
disconnect. Warm short neutral/style requests returned first PCM in about54–57ms,
with RTF around 0.213–0.217. A 40.8-second utterance was returned in an 8.604-second
TTS HTTP request, with first PCM at 200.422 ms and RTF 0.210881. That request duration
includes the measured client/transport path; it is not isolated engine compute time.

Three first requests in the individual suites were slower:7.930s,4.333s and3.764s
to first PCM. Runtime profiling showed expensive prompt-build/prefill portions on
some of those requests. Their cause is unresolved; the data does not prove that GPU
eviction alone caused them. A supervised worker and representative silent warm-up
are the initial response, followed by targeted investigation if slow turns recur.

The later owner-run idle sequence gave warm first-PCM times between50.31ms and59.54ms
after waits from0 to60seconds. It was one fixed-prompt sequence, not enough samples
for a population p95/p99 claim. Longer120/300/600second waits, text/voice changes,
browser playback and real LLM input were not supplied.

Typical idle whole-device VRAM was2.651GiB; the benchmark peak observed was approximately
2.686GiB. GTT usage after warm-up was small. None of this proves permanent residency
under memory pressure or cross-container GPU load.

## Cancellation evidence

The client intentionally disconnected about1.023seconds after receiving first PCM.
The runtime logged its chunk callback aborting synthesis. A subsequent request
completed successfully. This establishes useful disconnect/recovery behavior.
It does not measure exact GPU compute-stop latency, microphone interruption, or
browser playback flushing. Those are separate M2 acceptance tests.

## Vulkan memory priority: corrected interpretation

The isolated physical Radeon exposes `VK_EXT_memory_priority` and reports its
`memoryPriority` feature as supported. Earlier mixed-device output also showed a
pageable-device-local-memory extension on the software device; it was not shown on
the isolated Radeon.

In the pinned GGML source, `memoryPriority` is initialized false before the feature
query fills the chain. That initializer alone is not a missing-feature bug. The
allocation path supplies priority1.0 when `GGML_VK_ENABLE_MEMORY_PRIORITY` is enabled.
This is a driver priority hint, not a VRAM pin. Host RAM `mlock` is a different mechanism.
See the primary references in `MODEL-RUNTIME-AUDIT.md`.

The attempted priority-on and baseline launches both failed to bind8080 because an
existing worker already owned it. They therefore are **not** a completed A/B test.
The bootstrap leaves memory priority and graphics-queue overrides disabled by default.

## Bootstrap failure lessons carried forward

- Private umask inherited by `pct create` can make rootfs extraction inaccessible to
  mapped root. Scope022 to Proxmox commands; keep private logs/config separately private.
- `voice` group may already exist even when the user does not. Reuse its actual GID.
- `pct exec true` does not establish DHCP/DNS/APT-proxy readiness. Test the real operation.
- Failed creation can leave `passthrough` and `rules.seccomp` runtime entries. Their
  presence never authorizes recursive deletion or destruction of an existing volume.
- Systemd255 warnings prompted nesting/keyctl configuration; actual systemd and D-Bus
  checks subsequently passed. Diagnose runtime state instead of treating a warning
  alone as a fatal error.
- A successful server load can still fail at bind time. Check the listener before
  loading another copy of the model.
- Running as voice from `/root` causes harmless-but-noisy backend discovery failures.
  Use an accessible working directory, not broader `/root` permissions.
- A support ZIP containing only bootstrap/storage logs is incomplete evidence for
  TTS readiness. Export completeness must be explicit.

## Evidence limits

No human naturalness/emotion scores, clone similarity assessment, full conversation
latency, STT accuracy, Windows microphone acceptance or finished optimizer result was
provided. Exact speech accuracy and naturalness must be checked by listening; audio
duration, RMS levels, seed repeatability or a clean waveform are insufficient.
