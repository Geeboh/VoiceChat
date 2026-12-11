# Optional local speech recognition

**Development policy:** build, install, execute and test this service inside the
isolated Ubuntu 24.04 VM. CT581 was removed and is not a target. See
[development and testing](DEVELOPMENT-ENVIRONMENT.md).

The foundation can record a microphone utterance, transcribe it locally, and use
that text for conversation. The optional installer here supplies a **CPU-only
whisper.cpp service** so this path can be built from scratch without spending the
Radeon budget on recognition. It does not implement continuous VAD, automatic
end-of-turn detection, or continuous full-duplex conversation.

## Install

Install the VoiceChat foundation inside the isolated Ubuntu 24.04 test VM first. Keep the host checkout, VM checkout, and `/opt/voicechat` separate. Provide a deliberately mounted, VM-owned test filesystem at `/opt/models`; this does not test a production models-array mount. The STT preparer requires an actual mount, unlike the foundation installer's directory check. Ensure `voice` has numeric GID1000 access to the intended test namespace. Do not mix disposable test files with production data. Run this command as root inside the VM:

```bash
python3 /opt/voicechat/current/scripts/prepare-stt.py --install-service
```

The same guest-side command applies to an approved production Ubuntu LXC only after its managed render-device and GID1000 model access are configured. No VM or production installation result is claimed here.
The default is the English **base.en** model and four recognition threads. This
is a practical initial profile, not a claim that it has the best accuracy. To
audition the larger English model on the same CPU:

```bash
python3 /opt/voicechat/current/scripts/prepare-stt.py \
  --model small.en --threads 4 --install-service
```

Keep threads within the VM's actual CPU allocation. Compare two and four threads when
recognition overlaps other voice work; only measurements on this guest can
settle that tradeoff. The installer defaults to four parallel build jobs as
well; `--jobs` changes the compile limit.

After a successful service start and a silent HTTP inference probe, the helper
sets `stt.base_url` to `http://127.0.0.1:8081` and language to `en` in the existing
app config. It retains a private pre-change config backup and restarts an
already running owned app service. An inactive app stays inactive. A failed app
restart restores the prior config. Model files and other settings are retained.

Omit `--install-service` to build/download without changing the app endpoint or
starting recognition. `--skip-packages` is for an already prepared build guest.

## What is pinned

| Item | Value |
| --- | --- |
| Source | `ggml-org/whisper.cpp` at `45acbbae461c975622bdb6093176b6ddabd1b9ff` |
| Model repository | `ggerganov/whisper.cpp` at `5359861c739e955e79d9a303bcbc70fb988958b1` |
| base.en | 147,964,211 bytes; SHA-256 `a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002` |
| small.en | 487,614,201 bytes; SHA-256 `c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d` |
| Listener | `127.0.0.1:8081` |
| Shared models | `/opt/models/voice-chat/stt/whisper/<model revision>/` |
| Runtime | `/opt/voicechat-runtimes/whisper/<source revision>/whisper-server` |
| Manifest | `/etc/voicechat/stt-runtime.json` |
| Service | `voicechat-stt.service` |

Source compiles as the unprivileged account with CPU execution, static private
libraries, and optional download/FFmpeg integrations disabled. The promoted
executable is root-owned, and both executable and model checksums are verified
at startup. A port collision with another process is reported without stopping
it. Re-running with `--install-service` can restart the exact owned worker.

## API details that matter

The adapter uses `POST /inference`, multipart field `file`, and
`response_format=json`, expecting a JSON `text` field. The app converts browser
recordings to 16 kHz mono PCM16 WAV before sending them. Upstream shell-based
`--convert` is intentionally disabled, and the recognizer remains on loopback
behind the authenticated application.

The pinned server source defaults to independent audio contexts. Its README
still lists `--no-context`, but the pinned argument parser does not accept that
option. The launcher therefore omits it. `--no-gpu` is explicit, and no Vulkan
or CUDA backend is built for this profile.

## Native verification in the VM

```bash
systemctl status voicechat-stt.service --no-pager
journalctl -u voicechat-stt.service -n 80 --no-pager
cat /var/lib/voicechat/stt-ready.json
```

The readiness report proves that the process answered health checks and decoded a small silent WAV through the expected protocol. It does not certify recognition quality. Test known speech recordings through the native recognizer and retain expected transcript, observed transcript, and timing. A fixture recognizer that returns a prepared string does not satisfy this gate.

Run automated browser integration against the native service in the VM. Record whether microphone input is synthetic or physical and whether the other backends are real or fixtures. Keep Windows/Firefox physical-device testing separate. Silence can make speech recognizers invent words; the conversation pipeline needs VAD and explicit empty/no-speech handling.

For target acceptance, use Windows with Firefox, trust the LAN HTTPS certificate,
and test the physical microphone. Check accent, names, technical terms, background
noise, and pauses. A trusted secure context is required for microphone access.
Silence can make speech recognizers invent words; the later conversation pipeline
needs VAD and explicit empty/no-speech handling.

Measure capture-end to transcript latency separately from LLM and TTS timing. Keep
failed transcripts editable before sending during this first milestone. Compare
base.en against small.en using the same recordings and measure word accuracy and
latency before promoting a default.

The normal VoiceChat uninstall removes its owned STT unit with the app services and
preserves the model cache, configuration, reference audio, and runtime build files.
It never removes a shared array or unrelated recognizer.

## Evidence and limitations

Reviewed **2026-12-09**. Earlier source/API review and fixture results are historical evidence; they do not establish a native build or transcription run in the current VM. Record a fresh CPU build/service and known-recording results separately from browser fixtures, physical microphone tests, and machine-specific performance. CPU STT work can proceed without Radeon access. All new execution and tests follow the VM-only policy.

- [Pinned server implementation](https://github.com/ggml-org/whisper.cpp/blob/45acbbae461c975622bdb6093176b6ddabd1b9ff/examples/server/server.cpp)
- [Pinned build configuration](https://github.com/ggml-org/whisper.cpp/blob/45acbbae461c975622bdb6093176b6ddabd1b9ff/CMakeLists.txt)
- [Pinned server target](https://github.com/ggml-org/whisper.cpp/blob/45acbbae461c975622bdb6093176b6ddabd1b9ff/examples/server/CMakeLists.txt)
- [whisper.cpp MIT license](https://github.com/ggml-org/whisper.cpp/blob/45acbbae461c975622bdb6093176b6ddabd1b9ff/LICENSE)
- [Pinned base.en artifact metadata](https://huggingface.co/ggerganov/whisper.cpp/blob/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.en.bin)
- [Pinned small.en artifact metadata](https://huggingface.co/ggerganov/whisper.cpp/blob/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-small.en.bin)
