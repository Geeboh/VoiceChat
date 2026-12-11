#!/usr/bin/env bash
# VoiceChat: Proxmox host launcher for the explicitly authorized GPU test LXC.
# Downloads one immutable, manifest-verified repository revision. Automatic client
# keys are created inside the OMP client CT; only the public key reaches Proxmox.
set -Eeuo pipefail
umask 077

usage() {
    cat <<'EOF'
Usage: bash create-voicechat-gpu-lxc.sh [options]

Run as root on Proxmox. Preview is the default; --apply creates a NEW guest.

  --omp-client-ctid ID   Running OMP client LXC, root account (default 580).
                        A dedicated key is created there automatically on --apply.
  --ssh-public-key FILE  Optional existing PUBLIC key, or export path if missing.
                        Omit for automatic managed client-key preparation.
  --ssh-user NAME        Guest login account (default omp); guest sudo included.
  --ctid ID              New, unused cluster ID; omit for an interactive prompt.
                        Enter accepts Proxmox's next free VM/LXC ID.
                        Required for noninteractive use and --resume.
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
  --upgrade-provisioner  With --apply --resume --ctid ID --ref REVIEWED_REF, repair
                        an early saved plan using the reviewed newer provisioner.
                        Source changes stop once guest installation has begun.
                        An already-applied upgrade can be retried unchanged.
  --help                Show this help.

Creates Ubuntu 24.04 unprivileged, nesting/keyctl, swap=0, onboot=1, managed
render dev0, direct GID1000 mapping and /opt/models array mount. Installs the
VoiceChat foundation, key-only SSH for the named operator, guest-only passwordless
sudo and Vulkan diagnostics. TTS models/inference remain an OMP follow-up.

The shared GPU stays on host amdgpu. No VFIO rebinding or existing-target changes.
Automatic mode creates only its dedicated key directory in the running OMP client.
Preview never creates client keys. Existing unrelated SSH keys/config are preserved.
An occupied ID, residual volume/scaffold or changed resume plan is refused.
Partial creation, private logs and models are retained for inspection.
EOF
}

ctid=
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
key_explicit=0
omp_client_ctid=580
apt_proxy=
source_ref=feature/gpu-test-lxc
ref_explicit=0
apply=0
resume=0
upgrade_provisioner=0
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

valid_ctid() {
    [[ "$1" =~ ^[1-9][0-9]{2,8}$ ]]
}

select_target_ctid() {
    # This is a suggestion, not a reservation. The provisioner still checks the
    # complete cluster/storage/configuration state immediately before creation.
    local requested=$1 is_resume=$2 suggested reply tty_fd
    if [[ -n "$requested" ]]; then
        valid_ctid "$requested" || fail 'CTID must be an integer from 100 to 999999999'
        printf '%s\n' "$requested"
        return
    fi
    (( !is_resume )) || fail '--resume requires --ctid ID for the existing saved plan; no new ID will be selected'
    if ! { exec {tty_fd}<>/dev/tty; } 2>/dev/null; then
        fail 'No interactive terminal is available. Supply --ctid ID explicitly; no guest was selected'
    fi
    printf 'Looking up the next available Proxmox guest ID...\n' >&"$tty_fd"
    if ! suggested=$(python3 - <<'PY'
import json
import re
import subprocess
import sys

try:
    result = subprocess.run(["pvesh", "get", "/cluster/nextid", "--output-format", "json"],
                            capture_output=True, text=True, timeout=30, check=True)
except subprocess.TimeoutExpired:
    sys.exit("Next-ID lookup timed out after 30 seconds; inspect Proxmox or supply --ctid ID")
except (OSError, subprocess.CalledProcessError):
    sys.exit("Next-ID lookup failed; inspect 'pvesh get /cluster/nextid --output-format json' or supply --ctid ID")
try:
    if len(result.stdout) > 1024:
        raise ValueError("oversized response")
    value = json.loads(result.stdout)
    # Older pvesh versions encode the integer as a decimal JSON string.
    if type(value) not in (int, str) or not re.fullmatch(r"[1-9][0-9]{2,8}", str(value)):
        raise ValueError("invalid ID")
except (TypeError, ValueError):
    sys.exit("Proxmox returned an invalid next guest ID; supply --ctid ID after inspecting the cluster")
print(value)
PY
); then
        exec {tty_fd}>&-
        fail 'Could not discover a valid default container number; no guest was selected'
    fi
    while :; do
        printf 'New LXC container number [%s]: ' "$suggested" >&"$tty_fd"
        if ! read -r -u "$tty_fd" reply; then
            exec {tty_fd}>&-
            fail 'Container selection cancelled; no guest was selected'
        fi
        reply=${reply:-$suggested}
        if valid_ctid "$reply"; then
            exec {tty_fd}>&-
            printf '%s\n' "$reply"
            return
        fi
        printf 'Enter an integer from 100 to 999999999, or press Enter for %s.\n' "$suggested" >&"$tty_fd"
    done
}

while (($#)); do
    case "$1" in
        --help|-h) usage; exit 0 ;;
        --apply) apply=1; shift ;;
        --resume) resume=1; shift ;;
        --upgrade-provisioner) upgrade_provisioner=1; shift ;;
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
        --ssh-public-key) need_value "$@"; ssh_public_key=$2; key_explicit=1; shift 2 ;;
        --omp-client-ctid) need_value "$@"; omp_client_ctid=$2; shift 2 ;;
        --apt-proxy) need_value "$@"; apt_proxy=$2; shift 2 ;;
        --ref) need_value "$@"; source_ref=$2; ref_explicit=1; shift 2 ;;
        *) fail "Unknown option: $1 (use --help)" ;;
    esac
done

[[ "$omp_client_ctid" =~ ^[1-9][0-9]{2,8}$ ]] || fail 'OMP client CTID must be an integer from 100 to 999999999'
(( !resume || apply )) || fail '--resume requires --apply'
if ((upgrade_provisioner)); then
    ((apply && resume && ref_explicit)) && [[ -n "$ctid" ]] || fail '--upgrade-provisioner requires --apply --resume --ctid ID --ref REVIEWED_REF'
fi
[[ $EUID -eq 0 && -d /etc/pve/lxc ]] || fail 'Run this launcher as root on the Proxmox host'
for executable in python3 curl tee mktemp date ssh-keygen pct pveam pvesm pvesh; do
    command -v "$executable" >/dev/null || fail "Required command is missing: $executable"
done
ctid=$(select_target_ctid "$ctid" "$resume")
[[ "$omp_client_ctid" != "$ctid" ]] || fail 'The existing OMP client CT and the new target CT must be different'
if [[ -z "$ssh_public_key" ]]; then
    ssh_public_key="/var/lib/voicechat-provision/${ctid}-omp-client-${omp_client_ctid}.pub"
fi
[[ "$ssh_public_key" == /* ]] || fail 'The public-key/export path must be absolute'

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
        printf 'Inspect the saved provision record. For this owned plan, retry the same arguments with --ctid %s --apply --resume.\n' "$ctid" >&2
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
      --bridge "$bridge" --models-host "$models_host" --pci "$pci")

stage=prepare-client-key
client_receipt="/var/lib/voicechat-provision/${ctid}-omp-client.json"
auto_key=0
if (( !key_explicit )) || [[ ! -e "$ssh_public_key" && ! -L "$ssh_public_key" ]]; then
    auto_key=1
elif [[ -e "$client_receipt" || -L "$client_receipt" ]]; then
    # An earlier automatic run may have filled the explicitly requested export.
    # Verify its original client pair again instead of trusting a stale host copy.
    auto_key=$(python3 - "$client_receipt" "$ssh_public_key" 2> >(tee -a "$log_file" >&2) <<'PY'
import json, os, stat, sys
from pathlib import Path
path = Path(sys.argv[1])
info = path.lstat()
if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077 or info.st_size > 65536:
    raise SystemExit('The managed client receipt must remain a private root-owned regular file')
receipt = json.loads(path.read_text())
print(1 if receipt.get('public_key_path') == sys.argv[2] else 0)
PY
)
fi

if ((auto_key)); then
    log "OMP client: root in running CT $omp_client_ctid; dedicated key /root/.ssh/voicechat/ct-${ctid}/id_ed25519"
    if ((apply)); then
        expected_digest=
        record="/var/lib/voicechat-provision/${ctid}.json"
        if ((resume)); then
            expected_digest=$(python3 - "$record" 2> >(tee -a "$log_file" >&2) <<'PY'
import json, re, stat, sys
from pathlib import Path
path = Path(sys.argv[1]); info = path.lstat()
if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077 or info.st_size > 1048576:
    raise SystemExit('Resume requires the existing private root-owned provision record')
value = json.loads(path.read_text()).get('plan', {}).get('ssh', {}).get('public_key_sha256', '')
if not re.fullmatch('[0-9a-f]{64}', value):
    raise SystemExit('Resume has no frozen SSH key identity; automatic key replacement is refused')
print(value)
PY
)
        elif [[ -e "$record" || -L "$record" || -e "/etc/pve/lxc/${ctid}.conf" ]]; then
            fail 'The target or its provision record already exists. Inspect it; use --resume only for the matching owned plan.'
        fi
        download "https://raw.githubusercontent.com/Geeboh/VoiceChat/$revision/scripts/prepare_omp_client_key.py" "$run_dir/prepare_omp_client_key.py"
        download "https://raw.githubusercontent.com/Geeboh/VoiceChat/$revision/MANIFEST.sha256" "$run_dir/MANIFEST.sha256"
        python3 - "$run_dir" 2> >(tee -a "$log_file" >&2) <<'PY'
import hashlib, re, sys
from pathlib import Path
root = Path(sys.argv[1])
entries = [line for line in (root / 'MANIFEST.sha256').read_text().splitlines()
           if line.endswith('  scripts/prepare_omp_client_key.py')]
if len(entries) != 1 or not re.fullmatch(r'[0-9a-f]{64}  scripts/prepare_omp_client_key\.py', entries[0]):
    raise SystemExit('The selected source manifest does not identify the automatic key helper')
if hashlib.sha256((root / 'prepare_omp_client_key.py').read_bytes()).hexdigest() != entries[0].split()[0]:
    raise SystemExit('Automatic client-key helper checksum differs from the selected source manifest')
PY
        key_args=(--client-ctid "$omp_client_ctid" --target-ctid "$ctid"
                  --public-key "$ssh_public_key" --receipt "$client_receipt")
        [[ -z "$expected_digest" ]] || key_args+=(--expected-sha256 "$expected_digest")
        log 'Preparing and verifying the managed client key; private key material stays inside the OMP client.'
        python3 "$run_dir/prepare_omp_client_key.py" "${key_args[@]}" 2>&1 | tee -a "$log_file"
        args+=(--ssh-client-receipt "$client_receipt")
    else
        log 'Preview only: --apply will create or verify the managed client key and export its public half.'
        log 'The client-key fingerprint is not verified in this preview; the frozen SSH plan is resolved on application.'
    fi
fi

if [[ -e "$ssh_public_key" || -L "$ssh_public_key" ]]; then
    [[ -f "$ssh_public_key" && -r "$ssh_public_key" && ! -L "$ssh_public_key" ]] || fail 'The supplied public key must be a readable regular file without a symlink'
    args+=(--ssh-public-key "$ssh_public_key" --ssh-user "$ssh_user")
elif ((apply || !auto_key)); then
    fail 'Client key preparation did not produce the required public-key export'
else
    log "Public-key export planned: $ssh_public_key; guest SSH user $ssh_user with key-only login and guest sudo."
    log 'The base preview below omits SSH because its key does not exist yet; --apply resolves it automatically.'
fi
[[ -z "$apt_proxy" ]] || args+=(--apt-proxy "$apt_proxy")
(( !apply )) || args+=(--apply)
(( !resume )) || args+=(--resume)
(( !upgrade_provisioner )) || args+=(--upgrade-provisioner)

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
    log "Use the same options plus --ctid $ctid --ref $revision --apply to create this reviewed guest."
fi
log "Finished. Complete log: $log_file"
