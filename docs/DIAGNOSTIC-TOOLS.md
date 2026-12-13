# Diagnostic collection and benchmark analysis tools

These two standard-library Python tools produce useful evidence without treating a
successful command, an archive file or a healthy web process as proof of a complete
voice-chat experience. They do not install packages, restart services, alter GPU
settings, remove recordings or clean up model storage.

## Collect a fresh diagnostic bundle

Inside the Ubuntu guest:

```bash
python3 /opt/voicechat/current/tools/collect-diagnostics.py \
  --output-dir /var/lib/voicechat/diagnostics
```

Running as `voice` provides application-level visibility. Running as root provides
more systemd/socket visibility. Missing permissions and absent tools are retained as
partial evidence; the collector does not escalate or silently repair them.

The command prints the exact paths of a JSON report and ZIP archive, together with
the ZIP's SHA-256. Output filenames include UTC time and a random suffix. Each file
is staged and atomically installed, with mode 0600. The ZIP contains `report.json`
and `bundle-manifest.json`; the manifest records the report's size and checksum.

Default evidence includes:

- OS identity/version, kernel, CPU, RAM and cgroup resource limits.
- Readable AMD whole-device VRAM/GTT counters, with their scope stated.
- Selected installed package versions.
- State, restart count, main PID and last exit status for the four VoiceChat units.
- Socket-owner names/PIDs for ports 8765, 8080, 8081 and 8443, without process arguments.
- Application liveness and allowlisted declared capabilities.
- Installed source-manifest hash and allowlisted runtime/model revision/checksum records.
- An explicit list of missing acceptance evidence.

The collector does **not** include raw configuration, token values, key-variable
names, environment dumps, prompts, transcripts, reference recordings, model weights
or audio assets by default. Backend URLs and model endpoint identifiers are reduced
to configured/not-configured flags. Runtime manifests are projected through a small
allowlist instead of being copied wholesale. Recorded model checksums are labelled
as provenance; the collector does not spend time rehashing model files and then
pretend that a previously recorded value was freshly verified.

### Optional Vulkan enumeration

```bash
python3 /opt/voicechat/current/tools/collect-diagnostics.py \
  --include-vulkan \
  --output-dir /var/lib/voicechat/diagnostics
```

This runs `vulkaninfo --summary` with a time/output limit. If invoked as root, it
uses `runuser -u voice` and a readable working directory. This tests enumeration
under the service account. It does not run a synthesis benchmark or establish that
the runtime chose the expected device.

### Optional service logs

```bash
python3 /opt/voicechat/current/tools/collect-diagnostics.py \
  --include-logs --include-vulkan \
  --output-dir /var/lib/voicechat/diagnostics
```

Logs are opt-in. Only the owned VoiceChat units are queried, with at most the last
200 journal lines and a 64 KiB capture limit per service. The configured application
token and common credential patterns are redacted. Arbitrary spoken text, names,
unusual credential formats and upstream errors cannot be reliably recognized by
pattern matching. The collector prints that limitation and records it in the bundle;
review an optional-log bundle before sharing it.

The JSON result always uses `acceptance_status: "NOT_EVALUATED"`. Its missing-evidence
list names browser/microphone/playback checks, audible end-to-end timing, listening
ratings, fresh model hash verification and a TTS benchmark. Web liveness is a
separate observation. If a section is unreadable, the bundle reports that fact.

## Analyze existing benchmark results

Use a preflight result ZIP directly:

```bash
python3 /opt/voicechat/current/tools/analyze-benchmark.py \
  /path/to/voice-results.zip \
  --output /var/lib/voicechat/diagnostics/benchmark-analysis.json
```

The output path must not already exist. Omitting `--output` writes the analysis JSON
to standard output. Inputs can be a single JSON/JSONL file, a dedicated directory of
JSON reports, or a ZIP. The old `run-tts-probe.py` result/summary layout is supported.
The analyzer deduplicates the same timestamped request when both its individual
JSON and the run summary contain it.

The analyzer only retains labels, statuses, numeric timings, numeric ratings and
the limited evidence fields needed to interpret them. It does not copy request
text, delivery text, arbitrary error messages, human notes or configuration content
into the analysis. It never reads or decodes the audio.

### What the summary means

| Field/group | Interpretation |
| --- | --- |
| `first_requests` | Completed requests explicitly labelled `first_request`; not automatically proven cold starts |
| `explicitly_labelled_warm` | Completed requests explicitly labelled `warm_*`; no inferred warm labels |
| `other_completed` | Other completed requests, such as delivery comparisons, long replies or recovery requests |
| `completion_unspecified` | Numeric records that did not declare completion; retained without inventing a success state |
| `whole_gpu_peak_vram_bytes`, `whole_gpu_peak_gtt_bytes` | Separate sampled peaks for dedicated VRAM and GTT across the device. A missing counter is null, not zero. Neither value measures worker allocation. |
| Cancelled count | Explicit client-disconnected/cancelled/aborted records; their partial output is excluded from completed-request RTF |
| Human rating summaries | Only supplied numeric scores from 1 to 5; missing ratings remain null with sample count zero |
| Conflicting records | Duplicate request identities with inconsistent evidence; excluded from completed aggregate statistics |

Statistics are descriptive sample count, minimum, median, mean and maximum. They
are not population latency percentiles, confidence intervals or a performance
winner. Generic `first_audio_ms` inputs retain that field's name so an unspecified
measurement method is not silently relabelled as acoustic onset. RTF is reported
only for completed, consistent requests. Whole-device GPU observations are not
attributed to one process.

A plain idle-test JSONL series with numeric fields but no completion flag is still
readable. Its metrics appear under `completion_unspecified`; the tool does not
invent a completion guarantee or assume every request after the first was warm.
For future idle probes, include `status: "completed"`, `complete: true`, an explicit
label and the exact first-audio measurement definition.

### Safe ZIP handling and completeness

ZIP files are read in place, never extracted. All member paths are checked before
selection. Absolute paths, traversal, backslash/drive paths, duplicate or ambiguous
names, symlinks, special files and encrypted members are refused. Limits are:

- 2,000 archive members.
- 256 MiB compressed and 256 MiB declared uncompressed archive size.
- 8 MiB per selected JSON document and 32 MiB selected JSON in total.
- A compression-ratio limit for selected JSON members larger than 1 MiB.
- 10,000 combined benchmark records.

When a recognized bundle manifest lists JSON files, their checksums are verified.
A missing listed JSON document is reported as incomplete evidence. Audio-file
hashes are not claimed to have been checked, because the analyzer intentionally
does not decompress or read them. For a directory, use a dedicated results folder;
symlinks are refused and the scan is bounded.

Exit codes distinguish tool outcome from product acceptance:

| Code | Meaning |
| --- | --- |
| `0` | Analysis produced and at least one explicit completed request found |
| `2` | Analysis produced, but no explicit completed TTS request found |
| `1` | Input refused, malformed, unreadable or output could not be created |

Even an exit code of zero retains `acceptance_status: "NOT_EVALUATED"`. TTS timing
cannot establish listening quality, browser playback, audible latency or immediate
backend compute cancellation.

## Validation performed

The diagnostic tools passed 15 focused tests covering secret/config projection,
bounded log capture, private archive permissions/checksums, FIFO refusal, complete
and incomplete benchmark fixtures, summary/individual-record deduplication,
cancelled-request handling, unsafe paths, duplicate ZIP names, ZIP symlinks,
compression-ratio refusal and checksum/missing-manifest evidence.

They were also run against both supplied December 3 preflight archives. The richer
archive yielded **13 distinct requests: 12 completed and one intentional client
disconnect**, with 13 duplicate summary copies removed. Its four explicitly labelled
warm requests had a first-PCM median of **54.543 ms** and mean RTF of **0.21368325**.
The earlier storage/bootstrap-only archive yielded zero benchmark requests and was
reported as missing completed TTS evidence. These are analysis of the supplied
records, not new measurements on the Proxmox host. The original archives, audio and
machine logs are not committed to this public repository.

To rerun the portable checks:

```bash
python3 -m unittest discover -s tests -p test_diagnostics.py -v
```

See [DIAGNOSTICS.md](DIAGNOSTICS.md) for the overall diagnostic policy and the
project acceptance plan for the tests that still require the actual hardware and
Windows browser.
