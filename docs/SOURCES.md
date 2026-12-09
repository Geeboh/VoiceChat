# Sources and provenance

Reviewed for the bootstrap on 2026-12-09. Model/API details are tied to the revisions
listed below; upstream default branches can change. User measurements are identified
separately from upstream capability claims.

## Measured evidence

The owner supplied a successful TTS preflight archive dated2026-12-03, earlier bootstrap
logs, LXC configuration, GPU access tests and an idle-latency sequence. The sanitized
record is `../config/verified-baseline.json`. The archive checksum is recorded there;
raw recordings, complete host logs and private files are not republished.

`tools/preflight` contains selected utilities from the assistant-generated
Voice-LXC-Preflight0.2.3 package previously supplied to the owner. Package SHA256:
`b156d43492713f41f8eb008d80c784b1e78aa3455770f1595ce311784f9b948b`.
The old creator/recreator are not the current application lifecycle implementation.

## Primary upstream references

| Subject | Primary source | Use in this package |
| --- | --- | --- |
| Qwen models and variants | [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) | CustomVoice/Base/VoiceDesign capability distinctions |
| Qwen preset model | [CustomVoice model card](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice) | Model identity, instruction/voice scope and checkpoint license |
| Tested native runtime | [qwentts.cpp pinned source](https://github.com/ServeurpersoCom/qwentts.cpp/tree/2edb35f87b709a070b2d5379f77e5c52a1daa585) | Exact CLI, HTTP instructions and PCM behavior |
| Converted weights | [Pinned GGUF repository](https://huggingface.co/Serveurperso/Qwen3-TTS-GGUF/tree/b7ee2e8c7459c3bea99da23e3d178125a7d1713c) | Exact downloaded files/revision; hashes also verified in supplied preflight |
| Mainline alternative | [llama.cpp](https://github.com/ggml-org/llama.cpp) | Current TTS adapter audit; endpoint compatibility is not assumed |
| Alternative LLM runtime | [ik_llama.cpp](https://github.com/ikawrakow/ik_llama.cpp) | Maintained backend scope and CPU/CUDA emphasis |
| Recognition runtime | [whisper.cpp pinned source](https://github.com/ggml-org/whisper.cpp/tree/45acbbae461c975622bdb6093176b6ddabd1b9ff) | CPU server build and actual CLI source |
| Recognition server | [Server documentation](https://github.com/ggml-org/whisper.cpp/blob/45acbbae461c975622bdb6093176b6ddabd1b9ff/examples/server/README.md) | `/inference` format; source is authoritative when README flags are stale |
| Recognition weights | [HF metadata](https://huggingface.co/api/models/ggerganov/whisper.cpp?blobs=true) and [base.en](https://huggingface.co/ggerganov/whisper.cpp/blob/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.en.bin) | Pinned revision, byte sizes and SHA256s |
| Proxmox managed devices | [pct.conf options](https://github.com/proxmox/pve-docs/blob/master/generated/pct.conf.5-opts.adoc) | Managed `devN`, nesting and mount parameters |
| Proxmox containers/storage | [Container guide](https://github.com/proxmox/pve-docs/blob/master/pct.adoc) | Unprivileged guests, bind mounts, backup limitations |
| Mesa selection | [Environment variables](https://docs.mesa3d.org/envvars.html) | Physical-device selection, software-device separation |
| Vulkan memory priority | [Khronos extension](https://docs.vulkan.org/refpages/latest/refpages/source/VK_EXT_memory_priority.html) | Priority hint semantics; not a residency guarantee |
| Browser microphone | [MDN getUserMedia](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia) | Secure context, permission and device constraints |
| Browser audio | [MDN AudioContext](https://developer.mozilla.org/en-US/docs/Web/API/AudioContext) | Playback context/rate/activation behavior |
| Local HTTPS | [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https), [TLS](https://caddyserver.com/docs/caddyfile/directives/tls), [running](https://caddyserver.com/docs/running) | Local CA, certificate trust and separate service |
| APT cache | [APT HTTP transport](https://manpages.debian.org/unstable/apt/apt-transport-http.1.en.html) | Per-protocol proxy configuration |
| FLAC | [FLAC FAQ](https://xiph.org/flac/faq.html) | Lossless sample-storage properties |
| Opus | [Opus project](https://opus-codec.org/) | Speech/listening codec choice |
| Media validation | [FFmpeg documentation](https://ffmpeg.org/documentation.html) | Local conversion/probing; fixed argument arrays |
| Local LLM streaming | [Ollama streaming](https://docs.ollama.com/api/streaming) | Native streaming behavior for a future adapter |

The fuller candidate-model audit, license caveats and exact alternative-runtime
revisions are in `MODEL-RUNTIME-AUDIT.md`. Performance figures from a different device,
runtime, corpus or TTFA definition are not transplanted into this hardware profile.
