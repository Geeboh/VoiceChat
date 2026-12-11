# Application foundation

This repository includes a usable application foundation, not just an architecture
proposal. It deliberately labels its current scope. The continuous, conversational
client described in the roadmap still requires the hardware and browser acceptance
work in the project plan.

## What is implemented

| Area | Current behavior | Limit of the claim |
| --- | --- | --- |
| Conversation | `/api/chat` sends a complete validated reply to TTS; `/api/chat/segments` validates incremental LLM segments before serial TTS playback | No continuous VAD, automatic turn completion, echo handling, or reconnect state machine |
| Delivery | The same conversational LLM chooses a freeform natural-language direction | The TTS model's actual interpretation still needs listening evaluation |
| Speech | The pinned qwentts HTTP adapter relays streamed PCM to Web Audio | PCM transport timing is not measured acoustic onset at the listener |
| Stop | Browser cancels the fetch, stops scheduled audio nodes and requests upstream socket cancellation | This is an explicit Stop action, not automatic barge-in or full duplex |
| Recording | Explicit start/finish recording, local normalization, configured local transcription, editable transcript | No continuous mic capture, VAD or automatic end-of-turn inference |
| Audition | Arbitrary words, delivery direction and runtime voice ID | Preset CustomVoice speakers; no voice-cloning execution in this foundation |
| Audio library | Bounded uploads, validation, native/lossless storage, exports and audio ZIP packs | Existing legacy preflight audio directories are not imported automatically |
| Cleanup | Pin/unpin, Trash, restore, exact purge preview and explicit confirmation | No automatic retention or permanent removal without an active preview |
| Status | App liveness and configured capabilities | `configured` does not mean the endpoint has passed a health or quality test |

## Running and configuration

Use the lifecycle installer for the deployed application. For a development checkout:

```bash
PYTHONPATH=src python3 -m voicechat --self-check
PYTHONPATH=src python3 -m unittest discover -s tests -p test_app.py -v
```

The application itself uses the Python standard library. FFmpeg and ffprobe are
required for uploads, normalization and audio-format exports. There is no CDN,
browser analytics, external font request, remote speech API or implicit cloud fallback.
Backend requests are restricted to explicitly configured HTTP(S) endpoints whose DNS
answers are local/private addresses. Redirect responses are not followed.

The deployed service reads `/etc/voicechat/config.json`. The installer creates a
random `access_token`; the example intentionally has an empty placeholder. Startup
refuses an empty or short token. Do not paste the token into a URL or commit it.

The app binds to a loopback address on port 8765. Its current configuration validator
refuses a non-loopback bind. Use the documented LAN HTTPS proxy and add its exact
origin, including a non-default port, to `allowed_origins`:

```json
{
  "allowed_origins": ["https://voicechat.lan:8443"]
}
```

This is a fragment, not a replacement for the entire configuration. Do not include
a trailing slash. The proxy may preserve the public Host header. The application
does not trust forwarding headers to decide authorization. Browser API requests
require both the token and, when present, an allowed exact Origin. A command-line
request without Origin still requires the token. Cross-origin preflights are rejected.

### Conversation endpoint

Set the LLM `base_url` to the local server's OpenAI-compatible API base, normally
including `/v1`, and `model` to its exact available model ID. The adapter appends
`/chat/completions`.

```json
{
  "llm": {
    "base_url": "http://YOUR-LOCAL-LLM-HOST:PORT/v1",
    "model": "YOUR-EXACT-MODEL-ID",
    "api_key_env": "",
    "timeout_seconds": 120,
    "json_response_format": false,
    "max_tokens": 1024,
    "reasoning_effort": ""
  }
}
```

The host, port and model above are placeholders. None were established by the
preflight reports. The first app adapter speaks the OpenAI-compatible protocol;
Ollama can be used through that compatibility endpoint. A dedicated native Ollama
streaming adapter belongs to the subsequent conversation milestone.

If the backend requires a key, set `api_key_env` to the name of a service environment
variable populated through a protected systemd environment file. The key is read
only on the server and is not returned by the status API. Do not put credentials
in the base URL. `json_response_format` can be enabled when the selected backend
supports `response_format: {"type": "json_object"}`; it is off by default to avoid
assuming that every local server implements that optional request field.
`reasoning_effort` is omitted when empty. Set it only when the selected backend
supports one of `none`, `low`, `medium` or `high`. On the tested Ollama Qwen3:4b
endpoint, `none` prevents reasoning from consuming the bounded response budget.

### The Performance Director

The first implementation adds a system instruction to the conversation model.
The model returns exactly:

```json
{
  "spoken_text": "Take a moment. We can work through this together.",
  "delivery": "Calm and steady, with a gentle pause after the first sentence. Reassuring, without sounding theatrical."
}
```

There is no growing `delivery_styles` enumeration. A delivery may describe a blend,
a transition or a distinctive cadence using ordinary language. The adapter sends
the first field as `input` and the second as `instructions`. The browser displays
the direction in a collapsible note, separate from the transcript.

Malformed JSON, extra fields, missing strings and oversized output cause a visible
error. The application never speaks a malformed JSON response as plain text.
Structural separation does not prove that a model will keep stage directions or
reasoning out of an otherwise valid `spoken_text` field. Listening acceptance must
check for that failure. A prompt alone cannot guarantee valid output from every
local model. The streaming path validates complete records before speech; future
grammar-constrained generation may improve reliability further.

`POST /api/chat` returns one complete performance object. `POST /api/chat/segments`
requests SSE from the configured OpenAI-compatible backend, validates each complete
JSON object per line, then emits bounded NDJSON records. The adapter rejects more
than 32 segments or 4,000 total spoken characters. The browser validates each record
and waits for its TTS playback before reading the next. A backend without SSE uses
`/api/chat` as a single-segment fallback. Both routes share a generation ID, so Stop
cancels active LLM and TTS requests.

The current model receives the last 20 browser-held history messages. Conversation
history is not persisted to disk in this build. On interrupted or failed playback,
the UI marks the assistant turn as incomplete; subsequent LLM history describes
those words as intended and **not confirmed heard**. It does not invent an exact
word-level playback boundary. Playback acknowledgments and text/audio alignment
are required before implementing that stronger guarantee.

### TTS endpoint and PCM contract

The default adapter targets qwentts on `http://127.0.0.1:8080`. Its request contains
`input`, `instructions`, `voice`, `language`, `response_format: "pcm"`, and a bounded
`max_new_tokens`. It does not add an unsupported `stream` flag, and it does not rely
on the ignored `speed` field. The selected profile requires 24 kHz mono signed
16-bit little-endian PCM. An unexpected response MIME type is rejected.

The configured `supports_instructions` flag expresses the selected profile's
capability. Do not point the current CustomVoice configuration at Qwen Base and
claim that the same delivery control remains supported. The runtime/model audit
documents that distinction.

The service allows one active TTS request at a time. A second request returns a
busy response. The browser schedules up to roughly two seconds of audio ahead and
checks the generation identity before scheduling more samples. Requests, total
audio length and upload bodies have limits. An incomplete PCM sample or truncated
HTTP body is an error, not a completed recording. A Stop action closes the upstream
socket and invalidates queued browser playback, but backend compute-stop latency still needs a backend-specific measurement. Historical Radeon measurements and limits are in [the verified baseline](VERIFIED-BASELINE.md).

The UI reports first nonempty PCM arrival at the browser. Server logs separately
record first PCM at the gateway, transported audio duration and transport RTF.
They do not call these measurements mouth-to-ear latency. Browser scheduling,
device buffering, room acoustics, LLM planning, transcription and turn completion
are separate components of the final experience.

### Optional speech recognition

The STT adapter targets a local whisper.cpp server at its base URL and appends
`/inference`. It submits a multipart `file` with `response_format=json` and a
configured language. A browser WebM/Opus or Ogg/Opus recording is first validated
and converted locally to 16 kHz mono PCM16 WAV. FFmpeg receives an argument array
and generated local filenames; no shell is involved. The upstream `--convert`
option is unnecessary and should remain disabled.

Microphone capture requests echo cancellation, noise suppression and automatic
gain control. Those are browser requests, not proof of their effectiveness on a
particular Windows audio device. The record button is disabled until a local STT
endpoint is configured and the page is a secure context. Pressing it again ends
the recording. The resulting transcript is editable and is never automatically
submitted to the conversation model.

## Audio storage and cleanup

The new application's namespace is:

```text
/opt/models/voice-chat/voicechat-assets/
```

This deliberately avoids the earlier preflight library at
`/opt/models/voice-chat/audio`. Do not point the new app at the legacy directory
and expect an implicit migration.

The app-owned namespace has `active`, `trash` and temporary-processing directories.
Each committed asset has a generated UUID, one audio file, a manifest, checksums,
format/precision provenance, a pin state and timestamps. Filenames supplied by the
browser are metadata; they are never filesystem paths. Unknown, malformed or
symlink entries are counted for inspection and excluded from cleanup.

| Input/use | Default storage |
| --- | --- |
| Supported integer PCM reference or generated master | FLAC after equal decoded-PCM hash verification |
| Existing FLAC | Native FLAC |
| Compressed reference upload | Native source; no extra lossy conversion |
| Floating-point or unsupported-precision reference | Native source; no silent FLAC quantization |
| Listening-archive upload | Opus at a 48 kbps mono or 96 kbps stereo target |
| Temporary microphone recording | Removed after transcription; not archived automatically |
| Generated live reply | Browser memory until explicitly saved; not archived automatically |

An explicitly requested WAV export preserves floating-point format or integer
precision where the adapter can establish it. Opus is a deliberately lossy listening
format. Converting a compressed upload to another format cannot recover discarded
information. Metadata records conversions and source checksums; container metadata
is not claimed to be preserved by a new FLAC file.

Saving completed TTS from the Voice Laboratory writes its transcript, direction and
voice ID into the asset manifest. An audio pack contains the audio, manifest and
SHA-256 checksums. Individual exports use temporary files and are removed after the
HTTP transfer. Source assets remain available. Exports are not a second persistent
archive in this foundation.

Reference uploads start pinned. A pinned asset, or one whose metadata explicitly
marks it `in_use`, cannot be moved to Trash. The full voice/job dependency registry
is a later milestone; this foundation does not yet create those usage links.
Permanent removal requires selecting Trash items, generating a five-minute
preview, and submitting the exact plan ID with the confirmation `PURGE`. Before
deleting anything, the application rechecks all selected metadata, checksums and
directory contents. A changed item or unknown entry invalidates the operation.
Only the two recognized files and their empty asset directory are removed; there
is no recursive deletion of an arbitrary user-supplied path. The model cache and
legacy audio tree are outside this operation.

The service assumes its app-owned namespace is not concurrently edited by another
application. Do not grant unrelated services write access to that namespace simply
because they share the parent array. A later multi-process asset database should
add durable transactions, formal voice-reference dependency tracking and explicit
schema migrations before introducing background workers.

## HTTP interface

All `/api/*` endpoints require `Authorization: Bearer <access_token>`. JSON writes
require `Content-Type: application/json`. Uploads require a known Content-Length;
chunked request uploads are rejected. The application does not support token query
parameters or cross-origin API clients.

| Method/path | Purpose |
| --- | --- |
| `GET /health` | Web-process liveness; contains `application: voicechat`, `status: ok`, backend state `not_probed` |
| `GET /api/status` | Configured capabilities, limits and default voice; no secrets or backend URLs |
| `POST /api/chat` | `message`, bounded user/assistant `history`, UUID `generation_id` → validated performance object |
| `POST /api/chat/segments` | `message`, bounded user/assistant `history`, UUID `generation_id` → chunked NDJSON segments |
| `POST /api/speak` | `spoken_text`, `delivery`, optional `voice`, UUID `generation_id` → chunked PCM |
| `POST /api/cancel` | UUID `generation_id` → whether any active request was found |
| `POST /api/transcribe` | Raw browser audio; `X-Filename`, `X-Generation-ID` headers → editable text |
| `GET /api/assets` | Known active/Trash manifests and an unknown-entry count |
| `POST /api/assets` | Raw bounded audio; `X-Filename`, `X-Asset-Kind`, optional `X-Consent-Declared` headers |
| `POST /api/assets/{id}/metadata` | Bounded transcript, delivery and voice annotations |
| `GET /api/assets/{id}/export?format=native\|flac\|opus\|wav\|pack` | Explicit audio/export pack |
| `POST /api/assets/{id}/pin` | Boolean `pinned` |
| `POST /api/assets/{id}/trash` | Move an unpinned, unreferenced asset to Trash |
| `POST /api/assets/{id}/restore` | Restore a Trash item |
| `POST /api/archive/preview` | Exact list of Trash IDs → expiring removal plan |
| `POST /api/archive/purge` | `plan_id` and `confirmation: PURGE`; revalidate before removal |


`POST /api/chat/segments` accepts the same JSON fields as `/api/chat` and returns
chunked NDJSON. Each `segment` record contains validated `spoken_text` and `delivery`.
The stream ends with `done`; a failure after the first record uses `error`. The
browser plays each segment before it reads the next one. It caps streams at 32
segments, 4,000 spoken characters, 32 KiB per record, and 294,944 total bytes.

The server parses OpenAI-compatible SSE records that each contain one complete
JSONL performance object. It caps the upstream response at 1 MiB, each JSONL record
at 8 KiB, and the reply at 32 segments and 4,000 spoken characters. If the backend
returns a non-streaming response before the first segment, the server makes one
explicit-turn request and sends its validated result as a segment. `/api/chat`
remains available for explicit turns. `/api/cancel` cancels every active LLM and TTS
request that shares the generation ID.

Saved streamed audio keeps its per-segment delivery notes in one annotation, capped
at 32,031 characters.

## Validation actually performed

An earlier foundation validation passed 30 Python contract/regression tests, including
HTTP calls through a fixture LLM/TTS backend; malformed-performance rejection;
strict local endpoint behavior; incomplete PCM transport; safe asset identifiers;
real FFmpeg integer-PCM→FLAC verification; pinned-reference protection; restore;
unknown/symlink preservation; and a changed-metadata purge-plan refusal. Additional
checks cover DNS rebinding avoidance, trickled-header deadlines, playlist rejection,
FIFO rejection, namespace symlinks and decoded speech-recognition duration limits.
A deterministic Node harness verifies cancellation during microphone permission and
stale recorder callbacks; this is a JavaScript logic test, not a browser test.
JavaScript also passed `node --check`. `python3 -m voicechat --self-check` passed
without network or filesystem writes.

The VM browser suite now runs in Firefox through a dedicated test virtual environment.
It exercises the current source checkout with fixture LLM, STT and TTS responses.
The suite does not establish real model inference or physical audio quality.

### Streamed-segment verification, 2026-12-11

The isolated Ubuntu 24.04 VM `voicechat-test` passed 43 `test_app.py` tests and the
complete 9-test Firefox browser suite in 291.507 seconds. Two separate continuous-turn
Firefox tests passed for interruption, stop cleanup, restart, and callback handoff.
The suite covers Clone Studio status, incremental speech before LLM completion,
ordered segment playback, aggregate audio saving, transcript editing, cancellation,
and the 4,000-code-point Unicode limit. The static script `/static/continuous-turn.js`
now has an explicit public route, and its regression test verifies access before login.
Firefox requested first-segment speech while the fixture LLM stream remained open,
consumed later segments in order, and enabled combined-audio saving after completion.
Stop canceled the shared generation and prevented later speech requests. Exact
commands, durations, and log paths are in `docs/VALIDATION.md`.

## Primary references

- [Pinned qwentts request parsing and streaming HTTP contract](https://github.com/ServeurpersoCom/qwentts.cpp/blob/2edb35f87b709a070b2d5379f77e5c52a1daa585/src/tts-server.h)
- [Pinned qwentts model/API mapping](https://github.com/ServeurpersoCom/qwentts.cpp/blob/2edb35f87b709a070b2d5379f77e5c52a1daa585/tools/tts-server.cpp)
- [Qwen3-TTS official model and usage documentation](https://github.com/QwenLM/Qwen3-TTS)
- [MDN: microphone capture and secure-context requirements](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia)
- [MDN: AudioBufferSourceNode](https://developer.mozilla.org/en-US/docs/Web/API/AudioBufferSourceNode)
- [FFmpeg formats and protocol documentation](https://ffmpeg.org/ffmpeg-protocols.html)

See the model/runtime audit and project acceptance plan for evidence classification
and the next implementation milestones.
