# Security and privacy boundaries

## Intended deployment

The initial target is one household/trusted LAN, one active conversation, local
inference services and authenticated browser access. Internet exposure and multi-user
tenancy require additional work; this bootstrap is not a public SaaS gateway.

Normal speech/text inference stays on configured local endpoints. Installation and
model preparation contact Ubuntu mirrors, GitHub and Hugging Face. APT HTTP may use
the supplied apt-cacher-ng; HTTPS remains direct. The UI has no remote fonts, scripts,
analytics, cloud STT fallback or hosted inference dependency.

## Network boundary

- The application and model services bind loopback. Only the HTTPS proxy is intended
  to listen on the LAN. Restrict its port to the intended LAN/VLAN in existing firewall
  policy; the installer does not change router forwarding or expose the host.
- Browser microphone access requires a trusted HTTPS origin. Correct certificate
  trust is part of setup, not an error to work around with disabled validation.
- API calls require a generated bearer token and exact configured browser origin.
  The token is kept out of URL query strings, shipped JavaScript and public logs.
- Local backend destinations are configuration-controlled. The browser/model cannot
  supply arbitrary URLs; redirects must not escape the intended local destination.
- Backend route capabilities are allowlisted. Do not proxy arbitrary qwentts/whisper
  admin or model-loading endpoints to the browser.

The foundation is a single-user token system. Per-user accounts, roles, short-lived
sessions, token rotation UX and revocation history are future enhancements. An HTTP
health response describes the app process; it does not prove that every backend is
ready or authorized.

## Filesystem and process boundary

- Guest services run as unprivileged accounts. Host provisioning runs only on Proxmox;
  guest package/runtime installation refuses the Proxmox host.
- Root-owned releases and runtime binaries are separate from mutable state and shared
  user data. An application upload can never choose an executable release path.
- Shared models/audio use explicit GID1000 permissions. The installer does not chmod
  the whole array, rewrite other guests' idmaps, or globally trust all Git directories.
- Uploads use generated IDs and bounded media subprocesses. No shell interpolation,
  arbitrary FFmpeg filter strings, executable uploads or raw filesystem browsing.
- Cleanup ignores unknown entries and links and revalidates its plan. Uninstall never
  derives a recursive deletion target from application config.
- Cancellation and concurrency limits also protect resources: requests must not spawn
  an unbounded queue of expensive synthesis jobs or leave detached GPU workers.

## Data minimization and diagnostics

Explicitly saved audio is user data. The foundation does not automatically archive
each microphone recording or response. A future conversation-recording feature needs
a visible recording state, chosen scope and retention policy.

Operational diagnostics are enabled by default, but transcript/audio capture is a
separate choice. Prefer IDs, timings, error classes, codec metadata, counts and hashes.
No environment dump, credentials, authentication headers, clone references or full
configuration file belongs in a default support ZIP. Optional service logs may contain
prompts or local paths; the exporter must explain that and let the user review them.

Reference-voice provenance, model licenses and permission notes travel with a voice
profile. The software should make authorized use easy and deletion understandable,
without claiming it can independently verify every uploaded speaker's identity.

## Supply chain and updates

The GitHub bootstrap resolves a branch/tag to an exact commit and checks every source
file against the package manifest before running its installer. The manifest and
bootstrap share the repository trust boundary; this is integrity checking, not an
independent signature or proof that upstream code is harmless. A reviewed full commit
provides a reproducible choice. Do not advertise a signed release until one exists.

Model weights are downloaded at pinned revisions and checked against pinned sizes
and SHA256s. Source builds run as the unprivileged account; promoted binaries/config
are root-owned and verified before service execution. Application updates do not
silently replace a model or grant new hardware access.

## Concrete threats to test

Wrong-origin requests; unauthenticated API/media access; forged generation IDs;
malformed/huge JSON; local backend URL redirection; audio bombs; upload path traversal;
symlink replacement; archive duplicate names; stale purge plans; port squatting;
unknown unit takeover; root-owned code mutation; half-completed update; and secrets
accidentally included in a diagnostic export. These are regression targets, not a
generic checklist to substitute for testing the real deployment.
