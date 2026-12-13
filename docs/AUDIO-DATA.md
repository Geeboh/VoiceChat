# Audio, references, exports and archive policy

## Asset identity and storage

The application manages only its own UUID asset directories under
`/opt/models/voice-chat/voicechat-assets`. Original filenames are display metadata,
not trusted paths. Each asset records its kind, source encoding, sample rate,
channels, duration, hash, creation time, title, provenance and applicable generation
settings. The foundation's actual layout/API is in `APP-FOUNDATION.md`.

The older preflight `/opt/models/voice-chat/audio` and `/exports` remain separate.
The legacy helpers in `tools/preflight` can inspect that format; they do not migrate it
automatically. A future importer must verify manifests, duplicate hashes and identity
references before registering an existing file. No array-wide recursive scan/deletion.

## Format policy

| Material | Canonical storage | Listening/download policy |
| --- | --- | --- |
| Integer PCM reference or generated master | FLAC when decoded sample equality can be verified | Native/FLAC by default; Opus convenience export; WAV only when requested |
| Already lossy reference upload | Preserve native original and its codec/quality provenance | Optional normalized inference derivative; never describe re-encoded FLAC as restored fidelity |
| Floating-point or unsupported-precision original | Preserve native source | An explicitly documented normalized derivative may be generated |
| Conversation listening archive | Opus, initial target48kbps mono or96kbps stereo | Retain transcript/timing and codec settings with the recording |
| Temporary inference input | Model-required PCM/rate/channels | Bounded temporary file, expires after operation; not automatically a saved asset |
| Multi-asset delivery | ZIP containing already compressed media | Metadata, text/delivery, provenance and SHA256 manifest included |

The foundation verifies sample equality for supported integer PCM-to-FLAC conversions
and uses FFmpeg argument arrays without a shell. Lossless samples do not imply every
original WAV container tag is preserved. Keep source metadata where useful.

For scale,24kHz/16-bit/mono PCM is2.88MB per minute before headers. A48kbps Opus target
is roughly0.36MB per minute before container/VBR variation. FLAC compression depends
on the signal. The bitrate figures are engineering starting points, not listening
quality guarantees. Sources: [FLAC](https://xiph.org/flac/faq.html) and
[Opus](https://opus-codec.org/).

## Upload and cloning pipeline

1. Require authenticated, same-origin submission with byte/duration limits.
2. Store under an application-generated temporary name within a controlled directory.
3. Inspect the actual media using bounded ffprobe. Reject a container that does not
   match its filename extension; an `.opus` file must also contain Opus audio.
4. Reject malformed, empty, over-limit or unsupported media with an actionable error.
5. Preserve the original or verified lossless canonical master and its checksum.
6. Generate model-specific trimmed/resampled/normalized derivatives separately.
7. Let the user listen, inspect clipping/silence and correct the reference transcript.
8. Register a voice only through a capable cloning adapter, with provenance and usage
   links. Replay registration after runtime restart if the backend registry is in memory.

Reference quality checks are recommendations, not proof of speaker ownership or
guaranteed clone similarity. Keep provenance/permission notes and give the user a
clear way to remove a reference and the derived voice. Do not reuse reference audio
for unrelated training or upload it elsewhere.

## Generated audio and packs

Saved generation metadata should include source text, spoken normalization, delivery,
voice/reference identity, engine/model/checkpoint hashes, seed/sampling settings,
language, output format, transformations, completion/cancellation state and measured
timings. A partial output must be labeled partial; a cancelled job must not masquerade
as a complete master.

The Library imports single-asset packs produced by its exporter. It verifies both
file checksums and probes the audio before publishing the asset. An existing ID
in Saved audio or Trash blocks import. A pack cannot grant reference-use permission;
the importing user must declare it separately.

Exported copies and canonical assets have separate retention state. Deleting a temporary
download must not remove its reference master, and deleting a canonical asset must
warn about dependent voices/jobs before a mature registry permits it.

## Cleanup lifecycle

```mermaid
stateDiagram-v2
    [*] --> Active
    Active --> Pinned: protect
    Pinned --> Active: unpin explicitly
    Active --> Trash: reviewed selection
    Trash --> Active: restore
    Trash --> Purged: current preview and explicit purge
```

The foundation has pinning, Trash, restore and a short-lived purge preview that is
revalidated before deletion. Mature retention adds age/size/type filters, reference
usage checks, job/export dependencies and an optional policy scheduler.

Cleanup requirements:

- Default to inventory/preview. Display asset count, bytes, selection rules and blockers.
- Exclude pinned references, active/in-progress assets and anything used by a voice/job.
- Unknown, corrupt, missing-metadata and symlink entries are inspection items, not
  deletion candidates. If the plan changes underneath the user, expire the preview.
- Trash is reversible. Permanent deletion requires a fresh explicit action and records
  the exact IDs/hashes removed. Never use a user-supplied raw path as a deletion target.
- Model deletion uses its own Model Manager workflow with in-use checks. It is not an
  audio retention operation.
- No timer is enabled by default. If a later release adds retention scheduling, the
  user opts into its scope and preview policy.

## Backup and restore

The models/audio bind mount is outside the guest's root disk and its contents are not
included in ordinary `vzdump` backups of that bind mount. Back up the array namespace
and application metadata consistently. Protect voice references and certificate keys
at least as carefully as conversation recordings. The cache can be redownloaded if
its exact model hashes remain available; user recordings cannot.

Restore first into a separate location, verify hashes and reference links, then switch
the configured asset root. A successful ZIP creation or snapshot job is not a restore
test. See `OPERATIONS.md`.
