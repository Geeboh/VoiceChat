#!/usr/bin/env bash
# VoiceChat GitHub entry point. Download first when you want to inspect before running.
set -Eeuo pipefail
umask 077

usage() {
    cat <<'EOF'
Usage: bash bootstrap.sh {install|update|uninstall|rollback|doctor|proxmox} [options]
  --ref REF          GitHub commit, tag, or branch (default main).
  --apt-proxy URL    Optional HTTP APT proxy; HTTPS APT traffic stays direct.
  --skip-packages    Do not install Ubuntu packages (verify prerequisites yourself).
  --no-start         Install without starting/enabling the application service.
  --help            Show help. See docs/LIFECYCLE.md for command-specific options.

Install/update download one immutable Geeboh/VoiceChat commit and verify every
packaged file against its manifest. The manifest shares the repository trust
boundary; it is an integrity check, not an independent signature.
Uninstall preserves config, state, models, audio, and the service account.
The proxmox command previews by default; --apply explicitly creates a new LXC.
EOF
}

action=${1:-help}
case "$action" in
    -h|--help|help) usage; exit 0 ;;
    install|update|uninstall|rollback|doctor|proxmox) shift ;;
    *) usage >&2; exit 2 ;;
esac
revision_ref=main
forward=()
while (($#)); do
    case "$1" in
        --ref) (($# >= 2)) || { echo '--ref requires a value' >&2; exit 2; }; revision_ref=$2; shift 2 ;;
        --help|-h) usage; exit 0 ;;
        *) forward+=("$1"); shift ;;
    esac
done
command -v python3 >/dev/null || { echo 'Python 3 is required (Ubuntu 24.04 / Proxmox host).' >&2; exit 1; }

# An installed copy supports local maintenance without contacting GitHub.
if [[ "$action" =~ ^(doctor|uninstall|rollback)$ ]] && [[ -f /opt/voicechat/current/scripts/lifecycle.py ]]; then
    exec python3 /opt/voicechat/current/scripts/lifecycle.py "$action" "${forward[@]}"
fi

command -v curl >/dev/null || { echo 'curl is required to fetch the bootstrap archive.' >&2; exit 1; }
scratch=$(mktemp -d -t voicechat-bootstrap.XXXXXXXX)
trap 'rm -rf -- "$scratch"' EXIT
download() {
    curl --proto '=https' --tlsv1.2 --fail --silent --show-error --location \
        --connect-timeout 15 --max-time 180 --max-filesize 67108864 --retry 3 --retry-delay 2 \
        --retry-max-time 240 --output "$2" "$1"
}
if [[ "$revision_ref" =~ ^[0-9a-fA-F]{40}$ ]]; then
    revision=${revision_ref,,}
else
    encoded_ref=$(python3 - "$revision_ref" <<'PY'
import re, sys, urllib.parse
value = sys.argv[1]
if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,180}', value) or '..' in value:
    raise SystemExit('Invalid ref; use a commit SHA, ordinary tag, or branch name.')
print(urllib.parse.quote(value, safe=''))
PY
)
    download "https://api.github.com/repos/Geeboh/VoiceChat/commits/$encoded_ref" "$scratch/ref.json"
    revision=$(python3 - "$scratch/ref.json" <<'PY'
import json, re, sys
sha = json.load(open(sys.argv[1], encoding='utf-8')).get('sha', '')
if not re.fullmatch('[0-9a-f]{40}', sha):
    raise SystemExit('GitHub did not return an immutable commit SHA.')
print(sha)
PY
)
fi
printf 'VoiceChat source: Geeboh/VoiceChat@%s\n' "$revision"
download "https://codeload.github.com/Geeboh/VoiceChat/tar.gz/$revision" "$scratch/source.tar.gz"
python3 - "$scratch/source.tar.gz" "$scratch/source" "$revision" <<'PY'
import hashlib, pathlib, re, sys, tarfile
archive, destination, revision = sys.argv[1:]
dest = pathlib.Path(destination)
dest.mkdir(mode=0o755)
total = 0
seen = set()
with tarfile.open(archive, 'r|gz') as bundle:
    for count, item in enumerate(bundle, 1):
        if count > 20000:
            raise SystemExit('Archive has too many entries.')
        path = pathlib.PurePosixPath(item.name)
        if path.is_absolute() or '..' in path.parts or not path.parts or path.parts[0] != 'VoiceChat-' + revision:
            raise SystemExit('Unsafe or unexpected archive path.')
        relative = pathlib.PurePosixPath(*path.parts[1:])
        if not relative.parts:
            if not item.isdir():
                raise SystemExit('Archive root must be a directory.')
            continue
        if str(relative) in seen:
            raise SystemExit('Duplicate archive entry.')
        seen.add(str(relative))
        target = dest.joinpath(*relative.parts)
        if item.isdir():
            target.mkdir(parents=True, exist_ok=True, mode=0o755)
        elif item.isfile():
            total += item.size
            if item.size > 32 * 1024 * 1024 or total > 128 * 1024 * 1024:
                raise SystemExit('Archive exceeds the source-package size limit.')
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
            source = bundle.extractfile(item)
            if source is None:
                raise SystemExit('Missing archive member body.')
            content = source.read(item.size + 1)
            if len(content) != item.size:
                raise SystemExit('Truncated archive member.')
            target.write_bytes(content)
            target.chmod(0o755 if item.mode & 0o111 else 0o644)
        else:
            raise SystemExit('Source archives must not contain links or special files.')
manifest = dest / 'MANIFEST.sha256'
if not manifest.is_file():
    raise SystemExit('Source archive has no MANIFEST.sha256.')
expected = set()
for line in manifest.read_text(encoding='utf-8').splitlines():
    match = re.fullmatch(r'([0-9a-f]{64})  (.+)', line)
    if not match:
        raise SystemExit('Malformed manifest entry.')
    digest, name = match.groups()
    rel = pathlib.PurePosixPath(name)
    if rel.is_absolute() or '..' in rel.parts or name in expected or name == 'MANIFEST.sha256':
        raise SystemExit('Unsafe or duplicate manifest entry.')
    expected.add(name)
    target = dest.joinpath(*rel.parts)
    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
        raise SystemExit('Manifest mismatch: ' + name)
actual = {str(p.relative_to(dest)) for p in dest.rglob('*') if p.is_file()}
if actual != expected | {'MANIFEST.sha256'}:
    raise SystemExit('Manifest does not cover every source file.')
for required in ('scripts/lifecycle.py', 'bootstrap.sh', 'src/voicechat/__main__.py', 'config/config.example.json'):
    if required not in expected:
        raise SystemExit('Required package file is missing: ' + required)
(dest / '.voicechat-source-revision').write_text(revision + '\n', encoding='ascii')
print('Source archive and complete manifest verified.')
PY
if [[ "$action" == proxmox ]]; then
    bash "$scratch/source/scripts/proxmox-create.sh" --source-root "$scratch/source" "${forward[@]}"
else
    python3 "$scratch/source/scripts/lifecycle.py" "$action" \
        --source-root "$scratch/source" --revision "$revision" "${forward[@]}"
fi
