# Review a VoiceChat milestone

Review the diff against its requirement IDs and acceptance gates. Read the actual
code paths, source pins, configuration changes and tests. Focus on correctness,
capability mismatches, cancellation/backpressure, user data, native installation,
upstream API assumptions and product-visible behavior.

For each finding, state the concrete failure, affected path, impact and smallest
useful correction. Distinguish an observed bug from a hypothetical enhancement.
Pay special attention to port ownership, existing account/GID reuse, symlink/manifest
boundaries, atomic updates, stale audio, instruction leakage into speech and cleanup
scope. Check that models cannot issue commands or choose arbitrary URLs/files.

Verify whether claimed tests actually ran. Mocked endpoints do not prove GPU or
Firefox behavior. Listening quality needs human evidence. Do not approve the milestone
just because its documentation is complete or the application's health route returns200.

Return blockers, accepted tradeoffs, passed evidence and remaining manual gates.
Fix review findings when authorized and practical, with meaningful regression tests.
