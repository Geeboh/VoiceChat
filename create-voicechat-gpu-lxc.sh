#!/usr/bin/env bash
# VoiceChat: Proxmox host launcher for the explicitly authorized GPU test LXC.
# Downloads one immutable, manifest-verified repository revision. No private SSH
# key is generated, copied, read or requested by this launcher.
set -Eeuo pipefail
umask 077

usage() {
    cat <<'EOF'
Usage: bash create-voicechat-gpu-lxc.sh --ssh-public-key FILE [options]

Run as root on Proxmox. Preview is the default; --apply creates a NEW guest.

  --ssh-public-key FILE  OMP client's OpenSSH PUBLIC key file (required).
  --ssh-user NAME        Guest login account (default omp); guest sudo included.
  --ctid ID              New, unused cluster ID (default 582).
  --cores N             Guest CPU cores (default 8).
  --memory MIB          Guest RAM (default 16384).
  --disk GIB            Root disk size (default 64).
  --storage NAME        Root storage (default local-zfs).
  --template-storage N  Template storage (default local).
  --bridge NAME         LAN bridge, DHCP networking (default vmbr0).
  --models-host PATH    Existing model directory (default /chunk01/ai-workspace/models).
  --pci ADDRESS         Existing amdgpu device (default 0000:83:00.0).
  --apt-proxy URL       Optional HTTP APT cache, e.g. http://192.168.1.106:3142.
  --ref REF             Reviewed GitHub commit, tag or branch.
                        Default: feature/gpu-test-lxc, resolved once to a commit.
  --apply               Apply the printed provisioning plan.
  --resume              With --apply, resume this tool's identical saved plan.
                        If --ref is omitted, use the saved immutable revision.
  --help                Show this help.

Creates Ubuntu 24.04 unprivileged, nesting/keyctl, swap=0, onboot=1, managed
render dev0, direct GID1000 mapping and /opt/models array mount. Installs the
VoiceChat foundation, key-only SSH for the named operator, guest-only passwordless
sudo and Vulkan diagnostics. TTS models/inference remain an OMP follow-up.

The shared GPU stays on host amdgpu. No VFIO rebinding or existing-guest changes.
An occupied ID, residual volume/scaffold or changed resume plan is refused.
Partial creation, private logs and models are retained for inspection.
EOF
}

ctid=582
cores=8
memory=16384
disk=64
storage=local-zfs
template_storage=local
bridge=vmbr0
models_host=/chunk01/ai-workspace/models
pci=0000:83:00.0
ssh_user=omp
ssh_public_key=
apt_proxy=
source_ref=feature/gpu-test-lxc
ref_explicit=0
apply=0
resume=0
stage=arguments
run_dir=
log_file=

fail() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 2
}
need_value() {
    (($# >= 2)) && [[ -n "$2" ]] || fail "$1 requires a value"
}
while (($#)); do
    case "$1" in
        --help|-h) usage; exit 0 ;;
        --apply) apply=1; shift ;;
        --resume) resume=1; shift ;;
        --ctid) need_value "$@"; ctid=$2; shift 2 ;;
        --cores) need_value "$@"; cores=$2; shift 2 ;;
        --memory) need_value "$@"; memory=$2; shift 2 ;;
        --disk) need_value "$@"; disk=$2; shift 2 ;;
        --storage) need_value "$@"; storage=$2; shift 2 ;;
        --template-storage) need_value "$@"; template_storage=$2; shift 2 ;;
        --bridge) need_value "$@"; bridge=$2; shift 2 ;;
        --models-host) need_value "$@"; models_host=$2; shift 2 ;;
        --pci) need_value "$@"; pci=$2; shift 2 ;;
        --ssh-user) need_value "$@"; ssh_user=$2; shift 2 ;;
        --ssh-public-key) need_value "$@"; ssh_public_key=$2; shift 2 ;;
        --apt-proxy) need_value "$@"; apt_proxy=$2; shift 2 ;;
        --ref) need_value "$@"; source_ref=$2; ref_explicit=1; shift 2 ;;
        *) fail "Unknown option: $1 (use --help)" ;;
    esac
done

[[ "$ctid" =~ ^[1-9][0-9]{2,8}$ ]] || fail 'CTID must be an integer from 100 to 999999999'
[[ -n "$ssh_public_key" ]] || fail 'Supply --ssh-public-key with the PUBLIC key belonging to the machine running OMP'
[[ -f "$ssh_public_key" && -r "$ssh_public_key" ]] || fail 'The supplied public key file is not readable'
[[ $EUID -eq 0 && -d /etc/pve/lxc ]] || fail 'Run this launcher as root on the Proxmox host'
(( !resume || apply )) || fail '--resume requires --apply'
for executable in python3 curl tee mktemp date ssh-keygen pct pveam pvesm pvesh; do
    command -v "$executable" >/dev/null || fail "Required command is missing: $executable"
done

run_dir=$(mktemp -d "/var/tmp/voicechat-gpu-lxc-${ctid}.XXXXXXXX")
log_file="$run_dir/bootstrap.log"
touch "$log_file"
chmod 0600 "$log_file"

log() {
    printf '%s [%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$stage" "$*" | tee -a "$log_file"
}
on_error() {
    local code=$1 line=$2
    trap - ERR INT TERM
    printf '\nGPU LXC setup stopped at stage %s (line %s, exit %s).\n' "$stage" "$line" "$code" >&2
    printf 'Log: %s\nProvision record, if created: /var/lib/voicechat-provision/%s.json\n' "$log_file" "$ctid" >&2
    printf 'Partial state is retained. Do not destroy or broadly clean the guest to retry.\n' >&2
    if [[ -f "/var/lib/voicechat-provision/${ctid}.json" && ! -L "/var/lib/voicechat-provision/${ctid}.json" ]]; then
        printf 'Inspect the saved provision record. For this owned plan, retry the same arguments with --apply --resume.\n' >&2
    else
        printf 'No provision record exists. Fix the recorded failure and rerun the original arguments without --resume.\n' >&2
    fi
    printf '%s [%s] FAILED line=%s exit=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$stage" "$line" "$code" >> "$log_file" || true
    exit "$code"
}
trap 'on_error "$?" "$LINENO"' ERR
trap 'on_error 130 "$LINENO"' INT
trap 'on_error 143 "$LINENO"' TERM

download() {
    curl --proto '=https' --tlsv1.2 --fail --silent --show-error --location \
        --connect-timeout 15 --max-time 180 --max-filesize 16777216 \
        --retry 2 --retry-delay 2 --retry-max-time 240 --output "$2" "$1" \
        2> >(tee -a "$log_file" >&2)
}

stage=resolve-source
log "Host log directory: $run_dir"
log "Mode=$([[ $apply -eq 1 ]] && printf apply || printf preview); CTID=$ctid; SSH user=$ssh_user"
if ((resume && !ref_explicit)); then
    source_ref=$(python3 - "$ctid" 2> >(tee -a "$log_file" >&2) <<'PY'
import json, os, re, stat, sys
from pathlib import Path
directory = Path('/var/lib/voicechat-provision')
record = directory / (sys.argv[1] + '.json')
for path in (directory, record):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        raise SystemExit('Resume requires the existing private, root-owned provision record')
value = json.loads(record.read_text())['plan']['source_revision']
if not re.fullmatch('[0-9a-f]{40}', value):
    raise SystemExit('The saved source revision is invalid')
print(value)
PY
)
    log "Resume uses recorded source revision $source_ref"
fi

if [[ "$source_ref" =~ ^[0-9a-fA-F]{40}$ ]]; then
    revision=${source_ref,,}
else
    encoded_ref=$(python3 - "$source_ref" 2> >(tee -a "$log_file" >&2) <<'PY'
import re, sys, urllib.parse
value = sys.argv[1]
if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,180}', value) or '..' in value:
    raise SystemExit('Invalid source ref; use a reviewed commit, tag or branch')
print(urllib.parse.quote(value, safe=''))
PY
)
    download "https://api.github.com/repos/Geeboh/VoiceChat/commits/$encoded_ref" "$run_dir/ref.json"
    revision=$(python3 - "$run_dir/ref.json" 2> >(tee -a "$log_file" >&2) <<'PY'
import json, re, sys
value = json.load(open(sys.argv[1], encoding='utf-8')).get('sha', '')
if not re.fullmatch('[0-9a-f]{40}', value):
    raise SystemExit('GitHub did not return an immutable source revision')
print(value)
PY
)
fi
printf '%s\n' "$revision" > "$run_dir/source-revision"
log "Source: Geeboh/VoiceChat@$revision"
download "https://raw.githubusercontent.com/Geeboh/VoiceChat/$revision/bootstrap.sh" "$run_dir/bootstrap.sh"

args=(proxmox --ref "$revision" --ctid "$ctid" --cores "$cores" --memory "$memory"
      --disk "$disk" --storage "$storage" --template-storage "$template_storage"
      --bridge "$bridge" --models-host "$models_host" --pci "$pci"
      --ssh-public-key "$ssh_public_key" --ssh-user "$ssh_user")
[[ -z "$apt_proxy" ]] || args+=(--apt-proxy "$apt_proxy")
(( !apply )) || args+=(--apply)
(( !resume )) || args+=(--resume)

stage=provision
log 'Running the manifest-verified provisioner in the foreground; stage output follows.'
if bash "$run_dir/bootstrap.sh" "${args[@]}" 2>&1 | tee -a "$log_file"; then
    stage=complete
else
    result=$?
    on_error "$result" "$LINENO"
fi

if ((apply)); then
    handoff="/var/lib/voicechat-provision/${ctid}-handoff.md"
    [[ -s "$handoff" ]] || { log 'Provisioner returned without its required handoff report.'; on_error 1 "$LINENO"; }
    log "Created/verified owned GPU test guest $ctid. Source=$revision"
    log "OMP handoff: $handoff"
    cat "$handoff" | tee -a "$log_file"
else
    log 'Preview finished. No container was created; this private download/log directory is retained.'
    log 'Use the same options plus --apply to create the guest. Pin --ref to the printed revision for an identical plan.'
fi
log "Finished. Complete log: $log_file"
