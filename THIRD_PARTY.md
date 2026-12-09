# Third-party software and model licenses

VoiceChat's own source is MIT licensed. That does not relicense an inference runtime,
checkpoint, voice reference, generated-content restriction or codec dependency.
No model weights or third-party native binaries are bundled in this repository.

| Component | Treatment |
| --- | --- |
| Python standard library | Runtime dependency supplied by Ubuntu; retain its distribution notices |
| qwentts.cpp / GGML | Downloaded at pinned upstream revisions; inspect/retain upstream license files in build provenance |
| Qwen3-TTS CustomVoice / converted GGUF | Separate model/conversion provenance; official model Apache2.0 terms apply as documented upstream |
| whisper.cpp / GGML | Pinned native source; upstream MIT license |
| Whisper model conversion | Pinned ggerganov model repository, declared MIT; retain official model/conversion attribution |
| FFmpeg | Ubuntu-provided build; effective license depends on its enabled components, not this repository's MIT license |
| Opus / FLAC | Codec projects have their own notices and licensing; supplied through distribution packages |
| Caddy | Distribution-provided server with its upstream Apache2.0 license |
| Alternative models | Each catalog entry needs its own code/checkpoint license review before enabling download/use |

The model catalog deliberately distinguishes runtime and checkpoint licenses. For
example, Pocket TTS's current model card declares CC-BY4.0 while its code is MIT;
noncommercial model terms elsewhere are not removed by a permissively licensed runtime.
See `docs/MODEL-RUNTIME-AUDIT.md` for primary links and review dates.

Reference recordings and speaker likenesses remain user-provided assets with their
own provenance. Do not publish a private reference or recording merely because the
application source is public. Exported voice packs should carry attribution/provenance
and the exact checkpoint identity needed to interpret applicable terms.

Selected preflight utilities under `tools/preflight` originate from the earlier
assistant-generated package for this same project. They are included as project
utilities, with their historical behavior documented, rather than as third-party
model code.
