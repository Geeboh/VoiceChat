# Reusable user clones and improvement over time

Status: **implementation specification**. The published foundation does not yet
register persistent clones, curate reference banks, or refine models automatically.
These capabilities are specified in the tool catalog and VT3 work plan.

## A clone is a library voice

The primary workflow is:

1. Select or capture an authorized suitable reference.
2. Prepare a traceable source derivative and matching transcript if required.
3. Create a clone with an actual compatible runtime/checkpoint.
4. Save its profile, references and compatible derived representation in the library.
5. Bind it to the assistant, a persona or a scene actor.
6. Generate arbitrary new dialogue with that identity whenever the authorized selection
   policy and user preferences make it appropriate.

The user is not asking only for parroting. A reusable clone must survive service restart
and support new words, characters and scenes. Persona creation can reuse the same
acoustic identity without another clone extraction. Changes to the acoustic identity
create a version or derived variant, preserving the original.

Store allowed uses and contextual selection policy. Existing explicit requests and
standing settings support repeated selection without another consent question every
turn. A request to add the voice to the library is a saved-use request; temporary
retention is for an explicitly temporary experiment. The broker binds actual grants;
the LLM cannot grant itself ownership or access by writing a Boolean.

The transcript still identifies the assistant or scene actor. Acoustic resemblance to
the user does not change who produced the dialogue or the actor's tool permissions.

## Reference refinement versus model training

| Method | What changes | Cost and qualification |
| --- | --- | --- |
| Better selected reference | Clip/transcript and resulting clone prompt | Usually the first practical improvement path; test exact runtime limits |
| Curated reference bank | Available recordings and selection coverage | More usable material; not automatic improvement merely from size |
| Recomputed cached representation | Compatible embeddings/codec features | Exact model/codec-specific extraction and provenance required |
| Multi-reference conditioning/fusion | How multiple references enter the model | Only if the selected adapter actually implements and qualifies it |
| Fine-tuning | Model weights/adapter weights | Separate training-capable stack, dataset and resource budget; not implied by chat inference |

The pinned Qwen cloning path takes a selected reference/compatible derived state; it
does not learn new weights every time the user talks. Do not average embeddings or
concatenate unlimited recordings unless that exact conditioning method is implemented
and evaluated. A cleaner short reference can be more useful than a noisy long one.

Official Qwen distinguishes cloning/reference prompts and its separate fine-tuning
workflow: [model documentation](https://github.com/QwenLM/Qwen3-TTS/blob/022e286b98fbec7e1e916cb940cdf532cd9f488e/README.md).
Do not promise training on the 8 GiB Radeon from inference feasibility alone.

## Optional continuing improvement

An “improve this voice over time” setting can authorize collecting eligible selected
user clips into a reference bank and generating bounded improvement candidates. Its
scope must state retention, storage budget, allowed sources and whether promotion is
manual or governed by an established acceptance policy.

For each incoming candidate clip:

- Verify that it belongs to the intended selected speaker and a permitted capture
  source. Do not infer legal identity from audio alone.
- Reject or quarantine synthetic assistant playback, mixed speakers, strong echo,
  music, unusable clipping/silence and insufficient transcript alignment.
- Keep source codec and processing provenance; converting lossy audio to FLAC does
  not recreate a lossless original.
- Track useful coverage such as language, phonetic variety, microphone/room conditions,
  duration and user-specified delivery. Do not infer health or hidden emotional state.
- Deduplicate by content/hash and avoid collecting many near-identical clips merely
  to increase a recording count.
- Preserve the active stable clone until a separately evaluated candidate is promoted.

Microphone permission is not an instruction to archive all conversations. Standing
collection is explicit and visible. The current transcription pipeline discards
temporary audio, so qualifying reference capture must happen before that discard or
lossy listening conversion. Audio overlapping assistant playback needs reliable source
separation evidence or exclusion from identity refinement.

Synthetic designed voices have a different source lineage. Their approved generated
reference can intentionally seed a designed persona, but that exception must not allow
the assistant's output to contaminate a real-user improvement bank.

## Candidate, evaluate, promote, restore

Use immutable versions for the bank, stable voice, candidate voice and evaluation set.
Reference additions do not silently alter the active voice.

The tool path is:

1. `voice_reference_bank_create/get/update` maintains selected membership and evidence.
2. `voice_clone_refine` builds a candidate from an exact bank/baseline revision.
3. `voice_clone_evaluate` generates controlled comparisons on held-out text and, where
   available, qualified identity/intelligibility measurements.
4. Actual listening feedback is stored separately from automatic metrics or proposals.
5. `voice_clone_promote` checks the candidate, current baseline, evaluation and applicable
   policy, then creates a new stable version.
6. `voice_profile_restore` can restore the previous state as another recorded version.

Keep evaluation text/recordings separate from optimization inputs. Compare multiple
ordinary lines, unfamiliar words and representative deliveries; matching one training
sentence is insufficient. Measure audible identity, intelligibility, stability,
prosody and latency separately. A text-only LLM cannot claim it listened to the result.

An automatic policy may create candidates without interrupting conversation. Automatic
promotion is a separate user-controlled setting and requires the configured evidence;
it must not convert an assistant guess into a human approval. The user can preview,
decline, pin a stable version, pause collection or restore an earlier version.

## Persistence, resources and deletion

Persist references, transcripts where authorized, hashes, model/tokenizer revisions,
extraction recipes, license/provenance and compatible derived state. Re-register a
clone after worker restart; do not rely on the upstream in-memory name map alone.

Reference extraction, design, evaluation and training use bounded scheduled jobs.
Conversation takes priority. A bank revision can trigger a debounced candidate task;
it must not start a new GPU worker for every microphone chunk.

Reference banks and clone versions form a dependency graph. Removing a clip from a
bank is not the same as deleting the media. Purging must account for stable/candidate
versions, active jobs, personas and exports. User-requested forgetting removes the
authorized data/derived records through an explicit plan; it must not promise that
deleting a training file mathematically untrains a fine-tuned model. Where weights
were trained on it, retirement/retraining requirements are part of that separate
training adapter's data lifecycle.

All implementation and tests run in the isolated VM. Keep real speaker/identity and
listening acceptance distinct from protocol fixtures and reference-quality heuristics.
