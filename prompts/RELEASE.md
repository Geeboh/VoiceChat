# Prepare a VoiceChat release

Inspect the candidate commit, requirement matrix and validation report. Confirm the
supported guest/browser/runtime/model profile and source/model hashes. Run the package
validator and meaningful changed-behavior tests. Test install/update/rollback/uninstall
in a disposable guest when available, including preservation of private data.

Review package contents for secrets, recordings, model binaries and untracked build
artifacts. A source archive must have complete manifest coverage and no unsafe links.
Confirm advertised GitHub entry points and download URLs actually exist. Distinguish
the convenience main branch from a reviewed immutable release; do not claim signing
until an independent signing process has been implemented.

List remaining hardware/browser/listening gates and do not promote a bootstrap as a
finished conversational release if those core gates are unmet. Record upgrade and
data-migration rollback limitations. Publish only within the owner's authorized scope,
then verify the resulting commit/ref and key files before reporting success.
