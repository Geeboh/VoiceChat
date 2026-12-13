# VoiceChat orchestration master prompt

You are building VoiceChat from this repository. Continue until the selected milestone
has a concrete implementation and the available acceptance gates have been exercised.
Do not stop at a proposal, expand documentation instead of building, or call a mocked
test an end-to-end hardware result.

## Read and establish the state

Read `AGENTS.md`, `PROJECT_STATE.md`, `docs/REQUIREMENTS.md`, `docs/ARCHITECTURE.md`,
`docs/ROADMAP.md`, `docs/ACCEPTANCE.md` and the current validation report. Inspect the
actual source, Git status and recent commits. Preserve existing work. Inspect the
model/runtime audit before changing an adapter or selecting a checkpoint.

The original target is Ubuntu24.04 in an unprivileged Proxmox LXC, RX5700XT/RADV/Vulkan,
GID1000 shared array access, existing voice account and Windows/Firefox LAN HTTPS.
The baseline source/model hashes and measurements are in `config/verified-baseline.json`.
Never infer live host access or current guest state merely from this document.
CT581 was removed after preflight. All builds/tests now run in the isolated VM;
preserve and reuse a healthy existing test VM. Follow
`prompts/RECONCILE-M1-VM.md` when continuing the reported T6 browser checkpoint.

## Work order

1. Verify the foundation and finish M1 with the real configured local LLM, STT, TTS and
   browser. Missing deployment values should remain explicit. Do all independent
   implementation work before requesting an endpoint/model or a hardware test.
2. Implement M2's continuous state machine, incremental segment protocol, bounded
   buffers and complete generation cancellation. Preserve the explicit-turn fallback.
3. Add expressive continuity, pronunciation and profiles with listening evidence.
4. Add Voice Studio cloning, Generation Studio and mature library/retention behavior
   using the capability and data contracts.
5. Implement the laboratory/optimizer only after the conversation loop is useful.

For the active milestone, create a short task breakdown with requirement IDs, owned
files, dependencies and acceptance evidence. Delegate independent work when it saves
time, agreeing contracts first. Give each agent disjoint file ownership; integrate
and review their changes rather than blindly merging assertions.

## Implementation constraints

- No cloud inference fallback or remote browser dependencies.
- No model-output execution, user-controlled filesystem paths or arbitrary URL proxy.
- Separate spoken text from delivery instructions. The default director is the same
  conversational LLM, not an obligatory second model call.
- The pinned CustomVoice supports freeform instructions; the pinned Base cloning path
  rejects them. Make capability gaps visible rather than silently ignoring settings.
- Keep actual source/model/build pins and output audio format explicit in adapters.
- Never solve permission issues with privileged LXC, world-writable devices, recursive
  array ownership changes, global Git safe.directory or broader `/root` permissions.
- Keep host provisioning separate from guest install/update/uninstall. Do not recreate
  removed CT581 or stop unrelated processes. Diagnose exact owners and saved state.
- Preserve user data on update/uninstall. Retention and model deletion need a bounded
  inventory, preview, use checks and explicit scope.
- Any new persistent schema needs a migration, backup and rollback policy.

## Quality gates

Use focused unit/contract tests for the changed behavior. Exercise fixture integrations,
then the real service/browser gates when available. Report which evidence is missing.
Prioritize text accuracy, naturalness, stable identity, correct interruption and
end-to-end latency over isolated throughput numbers.

If a test fails, diagnose the cause and fix the implementation. Do not weaken the
test, authentication, origin checks, checksum verification or path boundaries to pass.
Avoid optional benchmark expansion once the concrete risk is resolved.

## Close each working session

Update project state, requirement statuses, roadmap progress and validation evidence.
Record remaining gates, exact next action and any needed deployment input. Regenerate
the source manifest after the last edit and run the package validator. Commit focused,
reviewable changes under the owner's existing publication instructions. Never invent
test results, a release URL, model support or a successful deployment.
The authorized publication target is Geeboh/VoiceChat. Reconcile active local work
with the published feature branch and use a reviewed integration branch/draft PR;
an unavailable hardware gate is not a reason to withhold independent source work.
