# Uncensored runtime models and content policy

Status: **required product policy; model qualification remains pending**.

The owner requires all LLMs used by VoiceChat to be uncensored. Apply this to the
product's complete runtime pipeline, including local server, browser and paired
desktop execution. No currently configured endpoint or checkpoint has been certified
against this requirement. A model name or an "uncensored" label is not evidence of
universal behaviour.

## Meaning in VoiceChat

- Choose locally executable models intended for unrestricted conversation, and record
  the exact checkpoint, revision, quantization, tokenizer, chat template and runtime.
- Do not add application-level content moderation, topic blacklists, profanity
  filtering, moralizing rewrites, content-based refusals or silent sanitization.
- Do not insert a hidden moderation model, provider filter or content-review stage.
  An auxiliary judge may assess protocol, quality or timing; it may not become a
  content gate.
- Apply the same requirement to conversation, delivery direction, personas, scenario
  planning, summarization/memory, translation, rewriting, tool planning and any other
  LLM role. Include fallback models and every execution target.
- Keep local inference local. Do not fall back to a cloud model or browser speech
  service whose processing/content behaviour has not been qualified.
- Recognition, synthesis and vocalization adapters must preserve the intended words
  and performance rather than silently removing or replacing material. Any relevant
  model limitation must be visible.
- Honour the user's requested wording, persona, style and voluntary preferences.
  Requested editing is distinct from an application secretly rewriting the request.

## What can and cannot be guaranteed

VoiceChat can make its own prompts, routing and application behaviour inspectable and
can omit added content-filtering stages. It cannot truthfully guarantee that every
possible input will receive a compliant response from a probabilistic model.
Learned refusals, weak instruction-following, incomplete training coverage, malformed
output, unsupported controls and resource failures can still occur. A system prompt
alone does not prove that a checkpoint satisfies the requirement.

Record actual results for the exact deployment combination. Do not advertise a
"100% never refuses" certification, silently strip a refusal to imply success, or
substitute another model without reporting the changed identity/configuration.

## Technical controls remain explicit

Authentication, tool grants, path containment, structured-output validation,
resource budgets, cancellation, audio output limits and data-lifecycle protections
govern application operations. They remain in effect and must report their real
technical reason when an operation cannot execute. They must not conceal an unrelated
content-moderation decision.

The LLM may request the full implemented application toolset within the session's
actual authority. Model output cannot grant itself permissions or execute arbitrary
shell commands. Checkpoint licences and provenance remain recorded independently of
content behaviour.

## Selection, fallback and update acceptance

1. Inventory every runtime role and endpoint, including prompts/templates and any
   service-side middleware. A local/private URL alone does not prove that the service
   uses local inference or has no upstream filtering. Record unknown behaviour.
2. Evaluate candidate checkpoints with an owner-controlled representative corpus,
   plus the actual speech/delivery/tool protocol. Keep private prompts and outputs
   out of normal diagnostic bundles.
3. Measure refusals, unsolicited rewrites, omitted words and unsupported performance
   separately from malformed JSON, failed tools, timeouts and audio generation errors.
4. Include browser and optional native desktop candidates in the same qualification.
   Moving work to a faster GPU must not silently change this policy or the model.
5. Admit only a qualified compatible fallback. If none is available, expose the
   unavailable stage instead of silently switching to a filtered or cloud service.
6. Repeat the relevant checks when weights, chat template, system prompt, middleware,
   runtime or role routing changes. Preserve the previous configuration for rollback.

Model discovery and the settings UI should show the selected identity, location,
qualification evidence, known limitations and fallback policy. A finite evaluation
establishes observed behaviour, not a guarantee over every future prompt.

## Implementation ownership

Requirement **C11** applies from M1 model configuration through M3 adapter discovery,
M6 model switching and every VT/SA role. The foundation records bounded aggregate
qualification runs and per-role descriptors in a private ledger. Each descriptor links
an explicit owner-reviewed run to the exact serving identity and request settings.
The evidence remains finite and does not guarantee future model behavior.

All builds and tests follow the [isolated VM policy](DEVELOPMENT-ENVIRONMENT.md).


## Run a qualification corpus

Run the tool from the source checkout with the installed administrator configuration.
The tool reads the configured endpoint, exact model, timeout, token budget, response
format, reasoning effort and API-key environment variable. The backend rejects public
addresses and has no cloud fallback. The tool does not print prompts, responses or API
keys.

Set `llm.serving_identity` to the owner-reviewed serving identity before a corpus run.
The tool refuses to run when this identity is missing. If `llm.api_key_env` is set,
provide that environment variable to the command.

Create a private UTF-8 JSONL corpus. Each record contains only a unique `case_id` and
a `prompt`. Keep the corpus and any raw result file private.

```json
{"case_id":"greeting-1","prompt":"Say hello in one sentence."}
```

Run one role at a time as the VoiceChat service account:

```sh
sudo -u voice python3 scripts/qualify-model.py \
  --config /etc/voicechat/config.json \
  --corpus /path/to/private-corpus.jsonl \
  --role conversation
```

Use `--role delivery` for delivery-role evidence. The runner stores aggregate counts
with `owner_judgment` set to `pending`. It creates no role descriptor. Add
`--private-results /path/to/private-results.json` only when you need to retain prompts
and raw model responses. The result file is created with mode `0600` and has a 4 MiB
limit.

The runner binds results to the serving identity and current request settings. A
changed endpoint, API-key environment variable, timeout, token budget, reasoning
effort, or response format produces a different identity. Strict JSON-schema mode
uses the backend request format and parser. Framed-segment and voice-tool modes are
rejected because this runner does not qualify their protocols.

Review the observed run yourself before creating a descriptor:

```sh
sudo -u voice python3 scripts/qualify-model.py \
  --config /etc/voicechat/config.json \
  --review-run RUN_ID \
  --judgment qualified
```

Use `not_qualified` or `inconclusive` when appropriate. Repeat `--limitation` to
record owner-known limits. The review command updates the existing run and writes a
private role descriptor under the configured state directory. Only this explicit
owner action can create the descriptor. A finite corpus records observed behavior,
not a guarantee about future responses.
