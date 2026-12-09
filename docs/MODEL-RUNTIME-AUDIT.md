# Model and runtime audit

Reviewed: **2026-12-09**. This is a source review, not a new hardware benchmark or listening test. Upstream capabilities, capabilities exposed by a particular server, and capabilities measured on the target machine are separate facts.

## Recommended starting point

Retain **Qwen3-TTS 1.7B CustomVoice Q8_0 on the pinned qwentts.cpp Vulkan runtime** as the first conversational voice. The supplied preflight evidence already establishes operation on the Radeon RX 5700 XT and useful warm generation throughput. Changing runtime before building the conversational path would discard that useful baseline without evidence of a benefit.

Keep the local conversational LLM behind an endpoint adapter. Its model and server are not identified by the container configuration. Do not download a guessed LLM, move the existing LLM service, or fit it into the voice GPU budget by assumption.

Next evaluate **Qwen Base for cloning**, then **Pocket TTS as a CPU fallback**. Treat **Fish Audio S2 Pro** as an expressive research candidate requiring a separate installation, license review and measured Vulkan test. A model's size or published demo does not establish its quality or latency on this machine.

## Exact baseline

| Component | Recorded value | Evidence status |
| --- | --- | --- |
| Runtime | `ServeurpersoCom/qwentts.cpp` at `2edb35f87b709a070b2d5379f77e5c52a1daa585` | Pinned source inspected; user ran it |
| GGML submodule | `ServeurpersoCom/ggml` at `ef4555b7aede4467a5de803b103615e0a5f30dd8` | User revision; submodule repository verified |
| Model repository | `Serveurperso/Qwen3-TTS-GGUF` at `b7ee2e8c7459c3bea99da23e3d178125a7d1713c` | User's verified preflight provenance; model bytes not re-downloaded for this audit |
| Talker | `qwen-talker-1.7b-customvoice-Q8_0.gguf` | SHA-256 in catalog |
| Codec | `qwen-tokenizer-12hz-Q8_0.gguf` | SHA-256 in catalog |
| Output | PCM16 little endian, mono, 24,000 Hz | Pinned server implementation |
| GPU | RX 5700 XT, RADV, approximately 8 GiB VRAM | User hardware and Vulkan output |
| Throughput | Warm RTF about 0.21–0.24 for supplied short tests | Observed TTS generation only |
| First audio | Warm HTTP first PCM approximately 50–60 ms in idle sweep; initial request about 3.8 s | One supplied sweep; not a browser or end-of-turn latency guarantee |

The source pins are rollback anchors, not an instruction to remain on old dependencies indefinitely. New revisions need explicit qualification against the same audio, cancellation, memory and protocol tests.

## Qwen checkpoints are different capabilities

The [official Qwen model table][qwen-readme] distinguishes these checkpoints. The [pinned runtime's mode checks][qwen-api] enforce the most important separation.

| Checkpoint | Intended role | Free-form delivery instruction | Reference voice cloning | Product treatment |
| --- | --- | --- | --- | --- |
| 1.7B CustomVoice | Nine named voices with style control | Supported | Not supported by this checkpoint | Initial conversation/default audition model |
| 0.6B CustomVoice | Lightweight named voices | Not advertised by the official feature table | Not supported | Candidate; do not inherit 1.7B instruction claims |
| 1.7B / 0.6B Base | Reference-conditioned voice cloning | Pinned runtime rejects instructions | Supported | Separate cloning profile and capability warning |
| 1.7B VoiceDesign | Generate a voice from a natural-language description | Required by pinned runtime | No direct reference-clone mode | Studio candidate; evaluate identity consistency |

Base accepts reference audio, or derived speaker/codec latents, with an optional matching transcript for in-context cloning. An embedding-only path exists but has a different fidelity tradeoff. A designed voice can become a Base reference later; that does **not** make Base acquire CustomVoice's instruction channel. Keeping the same speaker identity while also changing arbitrary emotion is an acceptance test, not an already solved capability.

### Pinned qwentts.cpp HTTP contract

Verified from [the HTTP implementation][qwen-http] and [the executable adapter][qwen-server]:

- `POST /v1/audio/speech`: `input`, `voice`, `language`, `instructions`, `response_format`, and sampling controls. `instructions` reaches the model's `instruct` field. `pcm` streams; `wav` is buffered.
- `speed` is accepted by the parser but **ignored**. Hide a native speed slider for this adapter; use a delivery instruction or an explicitly labelled post-processing effect.
- `GET /v1/audio/voices` returns built-in and registered voices. `POST /v1/audio/voices` accepts `name`, `ref_text`, and `wav_b64`, or precomputed `spk_b64` plus `rvq_b64`. Voice extraction requires a Base checkpoint with speaker encoder.
- The clone registry lives in process memory. VoiceChat must persist the reference, transcript, provenance and compatible derived state, and re-register after restart.
- Client disconnection is wired to abort the synthesis callback. Browser queue flush and measured compute-stop latency remain additional application tests.
- `/health` is a liveness response. Application readiness additionally requires model identity, capabilities and a successful warm-up generation whose audio is not played.

The pinned CLI accepts `--model`, `--codec`, `--device`, `--alias`, `--host`, `--port`, `--lang`, `--max-batch`, `--no-fa`, `--clamp-fp16`, and `--codec-chunk-dur`. It has **no `--threads` option**. Unknown options, including `--help`, print usage and exit **1** at this revision; the installer checks that expected behavior rather than treating it as a failed build. Its [CMake file][qwen-cmake] places executables and backend libraries in the **build root**. Never assume `build/bin/tts-server` or add guessed flags. The server is intended to sit behind a production reverse proxy.

The bootstrap builds with `BUILD_SHARED_LIBS=OFF` and `GGML_BACKEND_DL=OFF` so GGML is linked into the promoted, root-owned executable rather than loaded from a service-writable build tree. The Qwen core target is already static. This build profile differs from the earlier preflight provenance: source/API compatibility was inspected, but the new binary still needs the documented target-GPU qualification. Vulkan and normal operating-system shared libraries remain system dependencies.

## Would llama.cpp or ik_llama.cpp be better?

### llama.cpp: useful comparison, different adapter

At source commit `4a31d3ebe52d0c407e039e34224ac7d5c9cead70`, [native TTS documentation][llama-tts] lists Qwen3-TTS, Pocket TTS, Kokoro, Chatterbox, Fish Audio S2 Pro and other speech models. Earlier claims that native TTS does not exist would now be wrong. However:

- The documented Qwen workflow uses **Base** and reference cloning, not demonstrated CustomVoice instruction parity.
- The [OpenAI-shaped speech endpoint][llama-server] explicitly **ignores `instructions`**. Replacing the current server without checking this would lose the central expressive-control channel.
- `/v1/audio/speech` requires `stream_format: "audio"` for streamed output; `pcm` is signed PCM16 at the model's rate. The native `/tts` endpoint uses **float32** for `pcm` and PCM16 for `pcm16`. Do not reuse the same raw-audio decoder blindly.
- Mainline's model support does not establish Navi10 kernel completeness, memory fit, cancellation behaviour or a performance win. Benchmark exact model/conversion/runtime combinations.

The qwentts CMake `GGML_SOURCE_DIR` option permits an alternate GGML tree. That is a build mechanism, not compatibility certification. Preserve the working submodule and qualify a separate build before considering substitution. This audit does not assert that particular custom operators are missing from current mainline without a full symbol/build check.

### ik_llama.cpp: CPU LLM candidate, not the Radeon TTS default

Its [current README][ik-readme], reviewed at `acb18b1da8df7cbaf76203da4d7a28c0574883e7`, identifies CPU AVX2+ and CUDA as its fully functional performant backends and explicitly declines ongoing Vulkan/ROCm support without contributors. The EPYC 7302's AVX2 support makes a **CPU conversational-LLM benchmark** reasonable. It is not evidence for changing the working Vulkan TTS engine, and AVX-512 benchmark results do not transfer to this processor.

## Memory residency and GPU policy

Keep one resident, supervised TTS worker and reserve enough measured headroom for its codec, scratch buffers and KV cache. The observed idle allocation shows that the running process retains allocations; it does not prove the driver can never migrate memory.

The pinned [GGML Vulkan allocator][ggml-buffers] attaches priority `1.0` when the optional memory-priority path is enabled. The [Vulkan specification][vk-priority] describes a relative residency preference under pressure, not an unpageable VRAM lock. Therefore:

- `GGML_VK_ENABLE_MEMORY_PRIORITY=1` remains an opt-in experiment, not a default “pin model” setting.
- Do not patch `memoryPriority = VK_FALSE` merely because of that initializer: the later feature query populates the chained structure.
- Device selection must isolate the Radeon; the earlier pageable-memory feature belonged to llvmpipe.
- CPU `mlock`, the large host GTT capacity and guest RAM size do not enlarge physical VRAM.
- Fix the occupied listening port and inherited `/root` working directory before collecting an A/B comparison. The two failed launches did not measure either candidate.

Use Vulkan/Mesa for the established baseline. AMD's [Radeon ROCm compatibility matrices][amd-matrix] do not qualify this RX 5700 XT setup as a supported current PyTorch path. Do not install or replace Proxmox host drivers to pursue an unmeasured alternative.

## Corrections and candidate shortlist

| Earlier assertion | Audit result and recommendation |
| --- | --- |
| Kokoro guarantees zero hallucinations, dropped words or tone drift across a 10-hour audiobook | Unsupported guarantee. [Kokoro's model card][kokoro] confirms 82M parameters, a G2P front end and Apache-2.0 weights. Those properties do not guarantee perfect text rendering. Keep as a lightweight comparison/fallback candidate. |
| Pocket TTS is always English-only / has a universal 15-second output maximum | Stale or overbroad. [Current upstream][pocket] lists several language models and long-text handling. Limits belong to an exact model/runtime/chunking path. Its MacBook latency claims are not EPYC measurements. |
| Pocket TTS is simply MIT licensed | Code is MIT; [current published model metadata][pocket-weights] states CC-BY-4.0. Individual supplied voice assets have their own licenses. Track all three. |
| Chatterbox retirement and Nano were fabricated | They are in the [upstream README][chatterbox]: an August 2026 retirement notice, Nano at 110M, Turbo at 350M, and paralinguistic tags. Older promotional paragraphs remain in the same document; the retirement notice governs the maintenance expectation. These are optional archived research candidates, not the primary dependency. |
| Fish Audio S2 Pro is an unrestricted drop-in local default | [Its weights][fish-license] remain under the Fish Audio Research License: research/non-commercial use with conditions; commercial use needs separate terms. The [reviewed repository][fish-code] distinguishes its current Community License from S2-Pro's weight license. The 4B model and inline controls are documented, but no target-machine performance result exists. |
| Orpheus is unambiguously Apache-2.0 and needs exactly 6–8 GB | Its [model metadata][orpheus-weights] says Apache-2.0 while naming a Llama 3.2 base. Preserve that provenance and review the exact artifact's notices; do not collapse distinct terms. The [project][orpheus] has tag controls, but runtime/codec/quantization determine memory and streaming behaviour. |
| Dia2 is automatically the best assistant model | [Dia2][dia2] targets dialogue, supplies 1B/2B checkpoints, and documents English generation up to two minutes. Its recommended environment is CUDA-oriented. Evaluate separately for dialogue production. |
| F5-TTS has unrestricted weights because its code is MIT | [Upstream][f5] distinguishes MIT code from CC-BY-NC pretrained models. Keep optional and track the specific checkpoint. |

These corrections do not establish a universal quality ranking. The shortlist should remain small until the actual browser conversation is working.

Optional candidates have not been assigned downloadable artifact hashes in this catalog. Pinned source links record the reviewed code/documentation versions. The remaining `main` links for Kokoro, Pocket and Orpheus weight metadata are dated observations from 2026-12-09, not immutable weight-license pins; their selected checkpoint revisions and notices must be captured before installation.

## How automatic delivery should work

Ask the conversational LLM to emit speech segments containing **spoken text plus a short natural-language delivery direction**. Context, personality and user overrides inform that choice. Validate the schema and bounds, then translate through a capability-aware deterministic adapter. A second LLM is optional only if listening tests demonstrate that a dedicated director improves results enough to justify latency.

Do not maintain an exhaustive emotion enumeration. Suggested examples help onboarding; the field remains open text. A direction such as “warm and quietly amused; let the last phrase slow down” is more useful than a huge list of names. Numeric pauses and playback gain are application controls with clear limits, not promises that every model obeys exact pitch, rhythm, laughter or volume requests. Unsupported metadata must be visible to the user or downgraded explicitly, never silently called supported.

## Promotion gate for any candidate

Record exact source/model/codec revisions and hashes; cold and warmed timing; changing prompt and voice; 0/60/300-second idle trials; output format; per-request failure and cancellation; memory peaks; and text fidelity. Listen blind to matched pairs across ordinary conversation, technical content, questions, mixed emotions and sustained gentle cadence. Reject a speed improvement that breaks pronunciation, speaker identity or interruptibility. Hardware targets are provisional until measured. No model is auto-installed merely because it appears in the catalog.

## Primary sources

[qwen-readme]: https://github.com/QwenLM/Qwen3-TTS/blob/022e286b98fbec7e1e916cb940cdf532cd9f488e/README.md
[qwen-api]: https://github.com/ServeurpersoCom/qwentts.cpp/blob/2edb35f87b709a070b2d5379f77e5c52a1daa585/src/qwen.cpp
[qwen-http]: https://github.com/ServeurpersoCom/qwentts.cpp/blob/2edb35f87b709a070b2d5379f77e5c52a1daa585/src/tts-server.h
[qwen-server]: https://github.com/ServeurpersoCom/qwentts.cpp/blob/2edb35f87b709a070b2d5379f77e5c52a1daa585/tools/tts-server.cpp
[qwen-cmake]: https://github.com/ServeurpersoCom/qwentts.cpp/blob/2edb35f87b709a070b2d5379f77e5c52a1daa585/CMakeLists.txt
[llama-tts]: https://github.com/ggml-org/llama.cpp/blob/4a31d3ebe52d0c407e039e34224ac7d5c9cead70/docs/multimodal/tts.md
[llama-server]: https://github.com/ggml-org/llama.cpp/blob/4a31d3ebe52d0c407e039e34224ac7d5c9cead70/tools/server/README.md
[ik-readme]: https://github.com/ikawrakow/ik_llama.cpp/blob/acb18b1da8df7cbaf76203da4d7a28c0574883e7/README.md
[ggml-buffers]: https://github.com/ServeurpersoCom/ggml/blob/ef4555b7aede4467a5de803b103615e0a5f30dd8/src/ggml-vulkan/ggml-vulkan-buffers.cpp
[vk-priority]: https://docs.vulkan.org/refpages/latest/refpages/source/VkMemoryPriorityAllocateInfoEXT.html
[amd-matrix]: https://rocm.docs.amd.com/projects/radeon-ryzen/en/latest/docs/compatibility/compatibilityrad/native_linux/native_linux_compatibility.html
[kokoro]: https://huggingface.co/hexgrad/Kokoro-82M/blob/main/README.md
[pocket]: https://github.com/kyutai-labs/pocket-tts/blob/e6d97d446bb145d0f188088e8f589753354ffe09/README.md
[pocket-weights]: https://huggingface.co/kyutai/pocket-tts/blob/main/README.md
[chatterbox]: https://github.com/resemble-ai/chatterbox/blob/ab55923c27757c90cfcc407baa57dc25a7d25217/README.md
[fish-license]: https://huggingface.co/fishaudio/s2-pro/blob/1de9996b6be38b745688de084d87a5633f714e4e/LICENSE.md
[fish-code]: https://github.com/fishaudio/fish-speech/blob/0f8a12e8a651062fdee9c33a894bdccd3a8513f1/README.md
[orpheus-weights]: https://huggingface.co/canopylabs/orpheus-3b-0.1-pretrained/blob/main/README.md
[orpheus]: https://github.com/canopyai/Orpheus-TTS/blob/e64661fe6d02c414fc77c53578c9d64082614861/README.md
[dia2]: https://github.com/nari-labs/dia2/blob/8687268f4ed3ed20704638fd353b51491de3b476/README.md
[f5]: https://github.com/SWivid/F5-TTS/blob/aed054c8d7f5f2ad1d9e87901b45bb8b1edbe3ba/README.md
