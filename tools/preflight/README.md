# Historical preflight utilities

These selected utilities come from the project's earlier Voice-LXC-Preflight0.2.3
bundle. They remain useful for comparison with the supplied measurements. They are
not the new guest installer and do not install a finished browser application.

| Tool | Purpose |
| --- | --- |
| `preflight.py` | Read-only guest hardware, permissions and cgroup observations |
| `run-tts-probe.py` | qwentts PCM timing, compressed auditions, delivery and disconnect tests |
| `probe-llm.py` | Local LLM first-answer/stream inspection |
| `audio-assets.py` | Legacy audio-format import/export/pack helper |
| `audio-archive.py` | Legacy inventory, pin, Trash, restore and scoped purge helper |
| `package-results.py` | Legacy preflight result collection; review its content before sharing |

Run each tool's `--help` before use. Historical defaults refer to
`/var/lib/voice-preflight` and `/etc/voice-preflight`, the paths used by the original
guest's archived reports. Do not treat those paths as current deployment state. Do not
run a legacy audio helper against the new application's `voicechat-assets` registry.

Example TTS smoke test using a distinct new result directory inside the guest:

```bash
runuser -u voice -- python3 /opt/voicechat/current/tools/preflight/run-tts-probe.py \
  --suite smoke --audio-format flac \
  --output-dir /var/lib/voicechat/benchmarks
```

This calls the live loopback TTS server and produces real audio. Its first PCM
timing excludes browser playback and the rest of the conversation pipeline. For
summary analysis without extracting user archives:

```bash
python3 /opt/voicechat/current/tools/analyze-benchmark.py /path/to/results.zip
```

Use the current `tools/collect-diagnostics.py` for a default metadata-only report.
No benchmark is automatically run by merely installing VoiceChat.
