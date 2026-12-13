# Resume VoiceChat

Read `AGENTS.md`, `PROJECT_STATE.md`, `docs/ROADMAP.md`, `docs/VALIDATION.md`, Git status
and recent commits. Determine the last completed milestone from code and evidence,
not from optimistic prose. Preserve current user work, the test VM and model cache.
CT581 was removed; all builds/tests run in the isolated VM. Do not repeat a completed
bootstrap or download unchanged weights.

For the reported Chromium/T6 checkpoint at local commit `aca8127`, use
`prompts/RECONCILE-M1-VM.md`. Reconcile the active checkout with the published
voice-tools branch before further acceptance. Publication to Geeboh/VoiceChat is
already authorized; preserve local work and publish a reviewed integration branch.

State briefly what is implemented, the next concrete milestone gate and any missing
deployment input. Continue the authorized work. Use the same response-LLM performance
direction design, capability boundaries and data-preservation rules unless evidence
justifies a documented decision change.

Implement, test, review and update the handoff documents. Keep target-machine/browser
gates pending if they cannot be run, while completing independent CPU, VM lifecycle
and implementation work. Regenerate and verify the manifest in the VM after the
final reviewed source change. Report the exact revision and evidence scope.
