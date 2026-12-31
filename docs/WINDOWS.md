# Native Windows integrated backend pilot

**Candidate, not a qualified Windows release.** The Windows deployment runs the
same integrated Python application, web UI and model-specific adapters as Ubuntu.
Source basis: `integration/voicechat-native-acceptance` at
`3d1a6a3d9b694554843145250f7b09d0fa70405f` (published source). This supersedes the
older Windows foundation pilot; unpublished OMP changes are not included. It builds
native MSVC x64 executables; it needs neither WSL nor Docker. It does not replace
the existing Proxmox installation or claim native Windows listening, cloning quality or GPU acceptance.

## Target profile and prerequisites

Windows 10/11 x64 (confirm actual Windows edition/version locally), 64-bit Python
3.10 or newer, Git for Windows, CMake, Visual Studio **2022** Build Tools with
Desktop development with C++, x64 compiler and Windows SDK, native FFmpeg and
ffprobe on PATH, and (for Vulkan) the x64 Vulkan SDK with glslc.
Existing AMD drivers remain untouched. The PowerShell launcher selects a single
working x64 Python (3.10+), ignoring Microsoft Store Python aliases and
discovering already-installed Python via PATH and PEP 514 registrations.
No Python reinstall is attempted when an existing interpreter works.

**Install automatically acquires missing prerequisites** through Windows
Package Manager (WinGet) from its standard `winget` source using exact package
IDs and the manager's installer integrity checks. It checks actual executables,
compiler/SDK files and Vulkan shader compiler capability, not just whether a
package appears on a list. The installer re-reads the current user/machine PATH
and SDK variables into its own process, preserves existing PATH entries, and
rechecks each acquired dependency before proceeding.

| Prerequisite | WinGet package if missing |
| --- | --- |
| Python (x64, 3.10+) | `Python.Python.3.13` (user scope) |
| FFmpeg and ffprobe | `Gyan.FFmpeg` |
| Git | `Git.Git` |
| CMake with VS 2022 generator | `Kitware.CMake` |
| MSVC x64 and Windows SDK | `Microsoft.VisualStudio.2022.BuildTools`, C++ workload and recommended components |
| Vulkan SDK with glslc | `KhronosGroup.VulkanSDK` (only if Vulkan requested) |

An existing incomplete VS 2022 Build Tools instance is modified to add the
C++ workload using the Visual Studio Installer; no unrelated workloads are
removed. App-only installs need only Python and FFmpeg; CPU-native profiles
skip Vulkan. Installed, working tools are reused. No automatic upgrades,
forced reinstalls, hash-check bypasses, driver changes, policy changes,
firewall changes, or automatic restarts. The vendor installers may ask for
UAC approval and use system-drive space; the launcher itself stays
**non-elevated**. Running Install or explicit prerequisite acquisition accepts
the package/source agreements for the listed required packages. If WinGet
is missing, install or update Microsoft's App Installer and rerun; the launcher
does not bootstrap a package manager from arbitrary URLs. If installation
fails or a restart is required, rerun the same command after resolving the
reported blocker; an existing VoiceChat release is not switched.

See [WinGet install documentation](https://learn.microsoft.com/en-us/windows/package-manager/winget/install)
and [Visual Studio installer command-line options](https://learn.microsoft.com/en-us/visualstudio/install/use-command-line-parameters-to-install-visual-studio).


The initial profile is AMD RDNA2 / RX 6800 XT (16 GiB VRAM), 6 CPU cores/12 logical
threads and 32 GiB RAM. Defaults: app/builds/logs on an SSD at
`H:\VoiceChatWindows`, retained verified weights and private asset library on
`X:\VoiceChatVault`. Override both for other computers. Both roots must be new or
owned by this installer, private, local fixed NTFS directories. The installer
requires 12 GiB free on the application drive and 4 GiB free on the vault for a
native install (16 GiB app drive if separate CPU/Vulkan builds, 6 GiB vault with cloning); check available capacity after other AI installations. Windows
toolchains themselves may still consume system-disk space.

The Qwen 1.7B CustomVoice Q8 and codec total ~2.18 GiB; Whisper base.en is ~141 MiB.
Optional Qwen Base Q8 adds ~1.94 GiB; the same codec is shared. Total model
weights with cloning are ~4.25 GiB. Model files are retained by exact revision and verified SHA-256, and downloads can
resume when the upstream server honors the exact range. Models are loaded from the
vault. Do not remove or modify a partial automatically if digest or size fails.

## Install and start

From the reviewed source ZIP (extract before running) or branch checkout,
open PowerShell in the source root. If the normal script policy blocks the script,
review it and unblock only that downloaded script, or use an appropriately scoped
process execution policy per your organisation. Do not switch the global policy.

```powershell
.\windows\voicechat.ps1 -Action Preflight -EnableCloning
.\windows\voicechat.ps1 -Action Install -Backend Vulkan -EnableCloning -CloneBackend CPU
.\windows\voicechat.ps1 -Action Token
.\windows\voicechat.ps1 -Action Start
```

Preflight alone remains check-only (no prerequisite installation).
To install missing prerequisites without downloading any model/building VoiceChat:

```powershell
.\windows\voicechat.ps1 -Action Preflight -EnableCloning -InstallPrerequisites
```

The normal Install command automatically acquires them; use
`-NoInstallPrerequisites` to make Install fail rather than change system tools.
SelfTest never installs packages; if Python is absent, use Install or explicit
prerequisite acquisition. `-Python C:\Path\To\python.exe` selects an exact
compatible interpreter and is never silently replaced. Source, models and
application roots remain separate. The helper's package checks are repeated on
every install, so a retry does not reacquire healthy tools.

The installer verifies the complete source manifest, stages the shared app, fetches
the exact pinned Qwen/Whisper source commits, checks the Qwen GGML submodule, builds
the two native static-runtime executables, verifies retained model weights, and
runs owned loopback readiness checks including a real silent TTS PCM, Whisper
protocol warmup and authenticated shared backend stores. The optional Base worker
must expose the pinned model and voice registry and reconnect consented references.
No test reference is fabricated. This does not qualify real clone synthesis. It only selects the candidate after the checks succeed. No
inference-related package download or network access is required by normal Start;
normal backend calls use configured local/private endpoints.

An interrupted native build or post-build probe can be retried with the same
Install command. The existing CMake build directory is checked incrementally,
not wiped; an identical content-addressed executable is reused, and models are
checksum-verified rather than reacquired. The pinned Qwen server prints usage
to stderr and returns 1 for `--help`; Whisper prints usage and returns 0.
Both the expected exit and the matching usage signature are required. Real
loader/CLI failures report combined stdout/stderr and never receive a runtime
receipt. This probe alone does not qualify inference or activate a release.

Start opens `http://127.0.0.1:8765`; use the separately displayed bearer token
in the login field (not the URL). Firefox localhost is a potentially trustworthy
origin for microphone APIs; confirm `window.isSecureContext` and microphone
permission on the actual desktop. The app stays bound to IPv4 loopback. There
is no Windows LAN TLS proxy or background service in this pilot. Ctrl+C stops
only the processes launched by that foreground run. If a Windows port is still in
TCP teardown immediately after a probe or shutdown, wait briefly and retry; the
launcher will not relax exclusive listener checks or take over a live port. Existing PolyStrata or
other processes are never stopped.

Native workers: Qwen CustomVoice on Vulkan0 (CPU via explicit
`-Backend CPU`), Whisper base.en on CPU (4 threads), each on loopback 8080/8081.
Optional Qwen Base cloning uses a separate managed loopback service on 8082.
CloneBackend CPU is the default and avoids a second large GPU model; explicit
CloneBackend Vulkan reuses the same native runtime binary when TTS is Vulkan.
Omit EnableCloning only for a new preset-only install; updates refuse to silently
disable an existing clone profile. No silent fallback if Vulkan fails. A non-default GPU index is not yet supported.
Build jobs default to 6. The first measured Windows cold/warm timings must come
from the desktop; Linux 5700 XT measurements do **not** transfer automatically.

For a temporary CPU-only TTS profile:
```powershell
.\windows\voicechat.ps1 -Action Install -Backend CPU -EnableCloning -CloneBackend CPU
```

For an app-only profile with existing **compatible** local Qwen/Whisper servers:
```powershell
.\windows\voicechat.ps1 -Action Install -AppOnly -TtsUrl http://127.0.0.1:8080 -SttUrl http://127.0.0.1:8081
```
AppOnly does not build or download voice models or test external backends during
installation. Its app-protocol readiness is not speech readiness.

## PolyStrata integration

The existing PolyStrata Windows pilot defaults to `http://127.0.0.1:8095/v1`.
Start PolyStrata separately and use:
```powershell
.\windows\voicechat.ps1 -Action Configure -PolyStrata
```
This reads its actual model list and refuses to guess if the API returns more
than one model. Alternatively:
```powershell
.\windows\voicechat.ps1 -Action Configure -LlmUrl http://127.0.0.1:8095/v1 -LlmModel YOUR-EXACT-MODEL-ID
```

Optional `-StrictJsonSchema` enables the structured-response mode after the
selected LLM proves compatible; `-VoiceTools` enables the existing read-only
voice tools. Neither switch grants autonomous write permission.

A protected process-local key environment variable can be named with
`-LlmKeyEnv`; the key itself is never written into the configuration. A separate
LAN LLM can also be configured. No LLM weights are duplicated by VoiceChat.

Qwen warm Linux measurements used ~2.65 GiB GPU memory on the RX 5700 XT.
For the RX 6800 XT shared with a large LLM, **start with at least 4 GiB of
reported available VRAM before launching GPU TTS**; this is a conservative
initial experiment, not a measured Windows minimum. PolyStrata's default 2 GiB
reserve may be insufficient. Use an explicit CPU voice profile or separate
LAN inference if both workloads cannot fit. Do not change PolyStrata settings
automatically. Measure free VRAM, thermal stability, paging and real turn latency.

## Lifecycle and safeguards

```powershell
.\windows\voicechat.ps1 -Action Doctor
.\windows\voicechat.ps1 -Action Verify
.\windows\voicechat.ps1 -Action Rollback
.\windows\voicechat.ps1 -Action Uninstall
```

Install and update use the same command against a reviewed source. Install and
Rollback test the candidate's actual owned processes before switching its
active receipt. Release source, immutable executable copies, previous config
revisions, model cache, logs and audio persist. Uninstall only deactivates the
managed release; it never deletes data. Close the foreground process before
updating, configuring, verifying or rolling back. A controller lock prevents
concurrent managed operations. The Windows Job Object supervises owned child
processes; actual crash/console-close behavior is a target-machine gate.
A failed candidate leaves the preceding active receipt untouched.

Configuration paths are versioned under the private app root's `configs` folder.
The active receipt names the current config ID. Never commit a live config/token.
Root ACLs are restricted to the current account, SYSTEM and local Administrators.
The application rejects reparse-point paths including junctions and refuses
final-component reparse files by opening native handles without following them.
As in the Linux foundation, do not give other applications write access to the
managed asset namespace. Permanent deletion from Trash and destructive Generation Studio job removal are
deliberately disabled on Windows until the corresponding handle-relative
destructive implementations are qualified. Unreferenced clone files are retained
rather than automatically deleted. Trash/restore and non-destructive asset
imports/exports remain available. NTFS ACL checks replace POSIX mode checks;
private file writes flush data then use write-through rename. The Windows API
does not provide the same documented directory-fsync durability contract as Linux.

## Acceptance checklist

- Actual Win10/11 x64, non-elevated install on NTFS, toolchain detection.
- Both Vulkan and explicitly selected CPU builds; owned runtime and model identity.
- Opt-in cloning: use an original or consented reference; verify registration,
  restart/reconnect, synthesis, saved voice identity, and cancellation.
- Profiles, personas, pronunciation, conversation history, Generation Studio,
  Vocal Palette, retention previews and model qualification stores after restart.
- End-to-end microphone -> Whisper -> real configured local LLM -> expressive PCM
  -> Firefox speakers/headphones. Exercise Stop and stale generation behavior.
- First PCM, audible onset, STT/LLM latency, peak VRAM/RAM, thermal stability.
- Offline repeat after installed models/configuration; verify no cloud egress.
- Port collisions, failed readiness, interrupted download, rollback, non-destructive
  uninstall, and owned process death; preserve existing files and PolyStrata.
- Reparse/junction, NTFS ACL and pinned audio/Trash/restore checks.
- Follow the general [acceptance gates](ACCEPTANCE.md) and listen to the actual voice.

A passing Linux fixture suite, source-only Windows check, or synthetic response is
not native GPU, microphone, recognition quality or listening acceptance.
