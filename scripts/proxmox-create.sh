#!/usr/bin/env bash
# Managed by Geeboh/VoiceChat
set -Eeuo pipefail
SCRIPT_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec python3 "$SCRIPT_ROOT/proxmox_create.py" "$@"
