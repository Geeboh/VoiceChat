# VoiceChat voice-tools implementation kickoff

Read `AGENTS.md`, `PROJECT_STATE.md`, `docs/DEVELOPMENT-ENVIRONMENT.md`,
`docs/VOICE-TOOLS.md`, `docs/VOICE-TOOLS-MANUAL.md`, `config/voice-tools.json`,
`config/voice-tools-roadmap.json`, and the existing application sources first.

The catalog is a contract, not an implementation. The offline helper only retrieves
schemas/manuals. Do not advertise all catalog entries to the conversational LLM as
executable. Do not claim the full voice toolset is installed after merging documents.

## Reconcile before editing

The owner reported an active OMP checkout containing `fe3af5dc81` and later browser
checkpoint commits `90484be`, `7d84de9` and `aca8127`. Preserve and inspect that work.
Follow `prompts/RECONCILE-M1-VM.md` to integrate the current published feature branch
without resetting local state to the older public bootstrap. Resolve manifest/doc
conflicts intentionally and publish to the already authorized Geeboh/VoiceChat target.
Keep existing M IDs; VT tasks are a parallel feature track, not a renaming of M2.

CT 581 no longer exists. All builds and tests run inside the isolated test VM. Source
authoring may occur in the checkout. Attempt real GPU tests using observed access;
nesting alone is not evidence of physical GPU passthrough. Do not use an external LXC
or production service as a prerequisite for independent implementation.

## First complete slice

Implement VT1 and the session part of VT2: a real local LLM discovers permitted tools,
lists actual runtime voices, reads capabilities, selects an existing compatible voice
for the session, renders an audition, and restores the previous state.

1. Reuse existing backend/asset utilities. Introduce one validated internal operation
   broker shared by the UI and model tools, not parallel implementations.
2. Add authoritative session state with revisions, immutable generation voice snapshots,
   server-bound user/grant context and idempotent mutation receipts.
3. Add a bounded native tool loop to the actual configured local LLM adapter; qualify
   a strict JSON action fallback only where needed. Preserve provider call/result IDs.
4. Keep the current `spoken_text`/`delivery` contract as the final speech phase. Do not
   feed function-call JSON, analysis, metadata or tool errors to TTS as speech.
5. Advertise only implemented, granted, compatible operations. Return structured
   unsupported/unready states. Do not silently map an ignored speed field to success.
6. Bind every synthesis and playback request to the resulting immutable snapshot and
   generation. Define safe switch points, reject stale output and preserve undo.
7. Verify the slice in the VM using real local LLM/TTS where possible and adversarial
   fixtures for faults. Record what was actually executed and what remains unaccepted.

Then implement the remaining VT slices in dependency order. Do not pause all work
because an unrelated physical listening or target-GPU gate is unavailable.

## Completion criteria

Keep the catalog, manual, schemas, UI, model adapters and implementation-status fields
aligned. Test same-operation behavior through every interface. Capture structured
diagnostics without raw private content by default. Save actual user ratings, not
model-authored claims that it listened. Track each requested control as native,
best-effort instruction, DSP, conversion or unsupported.

Preserve original references and clones, truthful codec provenance, authorization and
retention scope. Add the reference dependency graph before purge automation. Model
preparation uses a dedicated approved runtime broker, never general shell access.

Run source, protocol and integration checks in the VM; regenerate and verify the full
manifest after reviewed edits. Update status based on evidence, not percentages that
claim completion while mandatory gates remain blocked. Finish with concrete changed
behavior, exact tests/environment, unresolved gates and the next independent task.
