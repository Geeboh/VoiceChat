#!/usr/bin/env bash
# Managed by Geeboh/VoiceChat
set -Eeuo pipefail
SOURCE_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
exec python3 "$SOURCE_ROOT/scripts/runtime_prepare.py" "$@"
