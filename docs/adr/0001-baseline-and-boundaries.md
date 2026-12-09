# ADR0001: Keep the measured expressive path and separate product capabilities

Status: accepted for the bootstrap. Date:2026-12-09.

## Context

The owner has an8GiB RX5700XT already shared with other Proxmox LXCs, a working Vulkan
Qwen CustomVoice benchmark, and a strong preference for lifelike expressive conversation.
The desired system also includes cloning, generation and archive management. Earlier
bootstrap failures demonstrated the cost of conflating host creation, guest setup,
runtime experiments and application delivery.

## Decisions

1. Start with the measured qwentts.cpp/CustomVoice/Vulkan combination. Alternative
   llama.cpp and ik_llama.cpp claims are evaluated against exact API/model/backend
   capability, not assumed equivalent because both use GGML.
2. Separate conversation LLM, TTS, STT, application and HTTPS processes. Reuse the
   existing LLM deployment. Start STT on CPU, preserving predictable TTS GPU access.
3. Put performance direction in the conversational LLM's structured answer and use a
   deterministic capability-aware adapter. Freeform instructions avoid an exhaustive
   style YAML. A second director model is optional and requires a measured benefit.
4. Keep cloning separate until a capable model/runtime path is tested. The pinned Base
   path rejects instructions, so switching to it is not a transparent expressive-clone
   upgrade.
5. Use native guest services and managed Proxmox render attachment. The working GID1000
   mapping and bind mount remain the deployment contract. New per-mount ID-map features
   are not substituted without validating their behavior against the user's setup.
6. Ship a useful small browser foundation and an honest roadmap. A working explicit
   turn path is valuable while full-duplex turn taking and cancellation are completed.
7. Use immutable model/runtime provenance, atomic app updates and data-preserving
   uninstall. Host deletion and audio/model purge remain distinct operations.
8. Keep a warm worker; do not describe Vulkan priority hints as permanent VRAM pinning.

## Consequences and reconsideration triggers

The initial product has fewer moving parts and can reuse demonstrated performance.
It also has known limits: Qwen preset voices and cloned identities do not currently
share the same control interface; CPU STT performance remains to be measured; the
foundation server is not the final streaming orchestration architecture.

Reconsider the TTS default if blind listening and end-to-end measurements show a
compatible alternative gives a material quality/latency improvement on this hardware.
Reconsider CPU STT if recognition becomes the measured bottleneck. Reconsider the
transport/server when implementing M2's bounded streaming and interruption contract.
Every change retains the known-good profile and records compatibility and rollback.
