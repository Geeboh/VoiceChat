# Isolated Ubuntu VM testing

Use an isolated Ubuntu 24.04 VM for general application builds, package checks and destructive lifecycle tests. Keep the development checkout on the host. Clone the tested revision into the VM separately from `/opt/voicechat`. The owner's 2026-12-10 request also authorizes native runtime preparation and GPU inference/integration tests in a new shared-Radeon LXC with OMP SSH access; use [GPU-TEST-LXC.md](GPU-TEST-LXC.md) for that target. This exception does not turn historical or fixture results into GPU evidence.

## Create and start the VM

This workflow uses QEMU with KVM acceleration. It does not fall back to software emulation. Store the cloud image, overlay, seed ISO, SSH key, and VM logs in a private directory outside the repository. The image used for the current VM had SHA-256 `04e8f2461a16a44e78a370284471f29616cdd9baf1893df25807b71f985b6c94`. Verify new downloads against the `SHA256SUMS` file from the same official Ubuntu release directory.

Run these commands on the development host:

```bash
set -euo pipefail
VM_DIR="$HOME/.local/share/voicechat-test-vm"
if [[ -e "$VM_DIR/id_ed25519" || -e "$VM_DIR/id_ed25519.pub" ]]; then
  [[ -s "$VM_DIR/id_ed25519" && -s "$VM_DIR/id_ed25519.pub" ]] || {
    echo "Incomplete SSH key pair in $VM_DIR" >&2
    exit 1
  }
else
  ssh-keygen -q -t ed25519 -N '' -f "$VM_DIR/id_ed25519"
fi
CLOUD_IMAGE="$VM_DIR/ubuntu-24.04-server-cloudimg-amd64.img"
CHECKSUMS="$VM_DIR/SHA256SUMS"
curl -fsSLo "$CHECKSUMS" https://cloud-images.ubuntu.com/releases/noble/release/SHA256SUMS
curl -fsSLo "$CLOUD_IMAGE" https://cloud-images.ubuntu.com/releases/noble/release/ubuntu-24.04-server-cloudimg-amd64.img
grep 'ubuntu-24.04-server-cloudimg-amd64.img$' "$CHECKSUMS" | sed "s#  ubuntu-24.04-server-cloudimg-amd64.img#  $CLOUD_IMAGE#" | sha256sum -c -
```

The example hash above is evidence for one downloaded image, not a permanent hash for the moving `release` directory. Use the checksum file that matches the image you downloaded.

Create the seed files. Replace `INSTANCE_ID` with a unique value when you create a new VM.

```bash
cat > "$VM_DIR/user-data" <<EOF
#cloud-config
hostname: voicechat-test
users:
  - default
ssh_authorized_keys:
  - $(cat "$VM_DIR/id_ed25519.pub")
ssh_pwauth: false
disable_root: true
package_update: true
packages:
  - build-essential
  - ca-certificates
  - cmake
  - curl
  - ffmpeg
  - git
  - libasound2-dev
  - libcurl4-openssl-dev
  - libssl-dev
  - ninja-build
  - pkg-config
  - python3-venv
  - python3-pip
  - libnss3-tools
  - xz-utils
  - vulkan-tools
  - libvulkan-dev
  - mesa-vulkan-drivers
EOF
cat > "$VM_DIR/meta-data" <<'EOF'
instance-id: iid-voicechat-test-INSTANCE_ID
local-hostname: voicechat-test
EOF
sed -i "s/INSTANCE_ID/$(date +%s)/" "$VM_DIR/meta-data"
cloud-localds -f iso "$VM_DIR/seed.iso" "$VM_DIR/user-data" "$VM_DIR/meta-data"
OVERLAY="$VM_DIR/test.qcow2"
if [[ ! -e "$OVERLAY" ]]; then
  qemu-img create -f qcow2 -F qcow2 -b "$CLOUD_IMAGE" "$OVERLAY" 64G
else
  qemu-img info "$OVERLAY"
fi
```

Start a private VM with 8 vCPUs, 16 GiB RAM, a 64 GiB overlay, and outbound QEMU user networking. SSH binds to host loopback only.

```bash
qemu-system-x86_64 \
  -name voicechat-test \
  -machine q35,accel=kvm -cpu host -smp 8 -m 16G \
  -drive "file=$OVERLAY,if=virtio,format=qcow2" \
  -drive "file=$VM_DIR/seed.iso,media=cdrom,readonly=on" \
  -netdev user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22 \
  -device virtio-net-pci,netdev=net0 \
  -display none -serial "file:$VM_DIR/serial.log" \
  -daemonize -pidfile "$VM_DIR/qemu.pid"
```

Wait for cloud-init and record guest facts:

```bash
ssh -i "$VM_DIR/id_ed25519" -o StrictHostKeyChecking=accept-new \
  -o UserKnownHostsFile="$VM_DIR/known_hosts" -p 2222 ubuntu@127.0.0.1 \
  'sudo cloud-init status --wait; . /etc/os-release; printf "%s %s\\n" "$ID" "$VERSION_ID"; nproc; free -h; ls -l /dev/dri 2>&1 || true'
```

The current VM has 8 vCPUs and 16 GiB RAM. It runs Ubuntu 24.04. QEMU 8.2.2,
`qemu-img`, `cloud-localds`, and `/dev/kvm` were available on the host.

Create a VM-local model directory before installing VoiceChat. Run this command in
the VM. It does not test the production models-array mount:

```bash
sudo install -d -o root -g root -m 0755 /opt/models
```

## Snapshot and restore

Power off the VM and confirm that QEMU has exited before changing qcow2 snapshots.
Use the QEMU PID file created by the start command:

```bash
if [[ -s "$VM_DIR/qemu.pid" ]]; then
  QEMU_PID="$(<"$VM_DIR/qemu.pid")"
  if kill -0 "$QEMU_PID" 2>/dev/null; then
    ssh -i "$VM_DIR/id_ed25519" -o UserKnownHostsFile="$VM_DIR/known_hosts" \
      -p 2222 ubuntu@127.0.0.1 'sudo poweroff'
    for _ in {1..60}; do
      kill -0 "$QEMU_PID" 2>/dev/null || break
      sleep 1
    done
    if kill -0 "$QEMU_PID" 2>/dev/null; then
      echo "QEMU is still running; do not edit the qcow2 image." >&2
      exit 1
    fi
  fi
fi
```

Create a clean base after cloud-init finishes. Keep an existing snapshot:

```bash
qemu-img snapshot -l "$OVERLAY"
if qemu-img snapshot -l "$OVERLAY" | grep -Fq 'pristine-cloudinit'; then
  echo "Keeping existing pristine-cloudinit snapshot"
else
  qemu-img snapshot -c pristine-cloudinit "$OVERLAY"
fi
qemu-img snapshot -l "$OVERLAY"
```

Restore the base before each fresh-install run. Confirm the selected snapshot before
booting. Restore changes the VM disk state:

```bash
qemu-img snapshot -l "$OVERLAY"
qemu-img snapshot -a pristine-cloudinit "$OVERLAY"
qemu-img snapshot -l "$OVERLAY"
```

Keep separate snapshots for later lifecycle checkpoints only when they name an exact
state. Do not use a post-install snapshot as evidence of a fresh install. Keep test
recordings, models, and logs inside the VM unless a test explicitly validates export.
Do not mount the development checkout over `/opt/voicechat`.

## GPU gate

Inspect the guest's PCI, DRM, and Vulkan devices before a GPU test. A listed Vulkan device is not proof of hardware acceleration. Run a real inference workload and record the device and output. Reject llvmpipe, software Vulkan, and CPU fallback as GPU evidence.

Bare-metal PCIe or SR-IOV passthrough requires the host GPU bound to `vfio-pci` and
explicit VFIO device access through the outer LXC. `/dev/dri` sharing is not PCIe
passthrough. Venus is paravirtualized Vulkan and must be recorded separately. Do not
change host bindings or LXC device access without explicit approval.

The current nested VM has no `/dev/dri` device; the host Navi 10 remains bound to
`amdgpu`, and no VFIO passthrough path is established. Do not detach or rebind the host
GPU to change that. GPU inference and Radeon benchmarks remain unavailable in this VM.
Continue CPU and hardware-independent tests. A requested GPU run must report failure
when no physical accelerator is available.

## Automated browser runner

Install Playwright and Chromium inside the VM, outside the source checkout:

```bash
python3 -m venv "$HOME/.venvs/voicechat-playwright"
"$HOME/.venvs/voicechat-playwright/bin/pip" install playwright
"$HOME/.venvs/voicechat-playwright/bin/python" -m playwright install chromium
```
Use `certutil` from `libnss3-tools` to trust a test CA only in the temporary browser
profile. Keep normal hostname and certificate validation enabled.

Use simulated input only for repeatable VM coverage:

```text
--use-fake-device-for-media-stream --use-fake-ui-for-media-stream
```

Serve the app on a trusted HTTPS test origin. Use a VM-local test CA and normal
certificate validation; do not ignore TLS errors or disable browser security.
Fixture STT/TTS services can exercise UI flow, but do not count as real inference
or physical microphone, speaker, or audio-quality evidence.

For the segmented-turn regression, run `python tests/browser_generation.py --browser
firefox --diagnostics-dir <private-directory>` using the VM's Playwright Python
environment. Use a working audio output; a simulated PulseAudio null sink is enough
to verify scheduling, not listening. The harness also accepts `--browser chromium`
and requires Chromium's sandbox. Do not disable the sandbox to obtain a pass.

## Evidence boundaries

VM results cover the VM's guest, services, and automated browser only. Use simulated microphone input for repeatable browser tests. They do not establish physical Windows/Firefox microphone or speaker behavior, listening quality, Radeon performance, production model-array access, or actual Proxmox LXC behavior. Record simulated nested-Proxmox tests separately from real Proxmox acceptance.
