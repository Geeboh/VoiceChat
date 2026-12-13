# Voice Laboratory and bounded optimization

## Why it exists

“Most lifelike” is an audition result for a particular speaker, text, style and listener.
Parameter count, a vendor demo or time-to-first-byte alone cannot decide it. The lab
combines reproducible requests, blind listening, operational metrics and honest
capability reporting. The foundation already permits manual freeform-direction
auditions; the fuller comparison/optimizer UI belongs to later milestones.

## First listening pass

Choose two promising preset voices, not every available checkpoint at once. Use the
same short text for seven deliveries: natural, serious, amused/laughing, assured,
subdued, intimate and calm/focus. Add an unseen mixed-emotion direction to check the
open-ended interface. Keep text/seed/model settings fixed initially, then repeat close
comparisons with additional seeds to expose stochastic variance.

Rate each clip1–5 for naturalness, instruction adherence, speaker consistency,
pronunciation/text accuracy and suitability for ongoing conversation. Notes should
identify concrete defects: read-out instructions, missing/extra words, distracting
breaths, forced laughter, flat endings, clicks, unnatural pauses or voice drift.

Do not average away text errors. A highly expressive but unreliable clip may be
unsuitable for an assistant that reads numbers or instructions. Include technical
terms, dates, amounts and ordinary conversational interruptions in a separate test set.

## Runtime experiment matrix

Start with the measured pinned checkpoint and four profiles:

| Profile | Override |
| --- | --- |
| Baseline | Default backend environment |
| Priority | `GGML_VK_ENABLE_MEMORY_PRIORITY=1` |
| Queue | `GGML_VK_ALLOW_GRAPHICS_QUEUE=1` |
| Combined | Both, only after single-variable results justify it |

These variables are read from the pinned source, not assumed universal flags. Priority
is an allocation hint. The graphics-queue option may help some RADV workloads; it has
not been measured as beneficial here. “0” may still count as enabled when upstream
uses `getenv`; unset a boolean experiment flag to disable it.

On an authorized Radeon guest with the pinned runtime installed, run the finite
matrix as `voice`. Its private report directory must already exist and be owned
by that account:

```bash
report=$(sudo -u voice mktemp -d /var/lib/voicechat/runtime-matrix.XXXXXXXX)
sudo -u voice python3 /opt/voicechat/current/scripts/runtime_matrix.py --report-dir "$report"
```

To exercise concurrent CPU recognition, also pass `--stt-receipt` and
`--stt-audio` with the installed CPU receipt and an authorized speech recording.
The runner starts its own loopback worker only when device-wide VRAM headroom
permits. It does not replace an installed service or listen to the outputs.
Read the per-profile status, missing counters and cleanup record before
interpreting timing. `completed` does not qualify voice quality or a CPU fallback.

For each profile, record exact process binary hash, environment allowlist, model hashes,
voice, text corpus, seed, packages/driver, cgroup limits, GPU name and competing load.
Verify the old process actually exited and the new worker owns its intended port
before warming or timing it. A bind failure is a failed setup, not a slow result.

Run cold load separately, then representative warm-up, repeated randomized short/long
requests, voice/text changes, idle intervals and cancellation/recovery. Include an
optional Jellyfin contention run only when deliberately testing sharing. Stop a run
if audio correctness or service health fails. Retain the known-good profile.

## Optimizer boundaries

The optimizer is a finite experiment runner, not an unrestricted autonomous shell
agent. It may vary declared runtime knobs, quantization candidates already present,
approved thread counts and queue/chunk parameters. It may not overclock, change host
drivers, weaken LXC isolation, alter another guest, redownload models without explicit
selection, or invent unsupported flags.

Use a fixed budget of trials/time/storage, cancellation, progress and clear restoration
of the previous service profile. Do not enable automatic “winner” selection until the
candidate passes correctness, stability and human listening gates. A Pareto comparison
of quality, latency, throughput and resource use is more useful than one opaque score.

## Additional engines

Keep alternative TTS and STT integrations behind the capability contract. The model
audit lists candidates and license constraints. Larger expressive models may be useful
for offline generation even when unsuitable for a continuously responsive chat. A
CPU fallback can preserve availability without claiming equivalent emotional control.

Evaluate a new engine in an isolated process/port and record its real format and
cancellation semantics. Do not replace the working CustomVoice path just because a
different server also exposes `/v1/audio/speech`.
