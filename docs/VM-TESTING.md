# Isolated Ubuntu VM testing

Use an isolated Ubuntu 24.04 VM for application builds, native compilation, installation, integration, and destructive lifecycle tests. Keep the development checkout on the host. Clone the tested revision into the VM separately from `/opt/voicechat`.

## Create and start the VM

This workflow uses QEMU with KVM acceleration. It does not fall back to software emulation. Store the cloud image, overlay, seed ISO, SSH key, and VM logs in a private directory outside the repository. The image used for the current VM had SHA-256 `04e8f2461a16a44e78a370284471f29616cdd9baf1893df25807b71f985b6c94`. Verify new downloads against the `SHA256SUMS` file from the same official Ubuntu release directory.

Run these commands on the development host:

```bash
set -euo pipefail
VM_DIR="$HOME/.local/share/voicechat-test-vm"
umask 077
mkdir -p "$VM_DIR"
ssh-keygen -q -t ed25519 -N '' -f "$VM_DIR/id_ed25519"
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
qemu-img create -f qcow2 -F qcow2 -b "$CLOUD_IMAGE" "$OVERLAY" 64G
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

Power off the VM before changing qcow2 snapshots. Create a clean base after cloud-init finishes:

```bash
ssh -i "$VM_DIR/id_ed25519" -o UserKnownHostsFile="$VM_DIR/known_hosts" \
  -p 2222 ubuntu@127.0.0.1 'sudo poweroff'
qemu-img snapshot -c pristine-cloudinit "$OVERLAY"
qemu-img snapshot -l "$OVERLAY"
```

Restore the base before each fresh-install run. Confirm the selected snapshot before booting:

```bash
qemu-img snapshot -a pristine-cloudinit "$OVERLAY"
qemu-img snapshot -l "$OVERLAY"
```

Keep separate snapshots for later lifecycle checkpoints only when they name an exact
state. Do not use a post-install snapshot as evidence of a fresh install. Keep test
recordings, models, and logs inside the VM unless a test explicitly validates export.
Do not mount the development checkout over `/opt/voicechat`.

## GPU gate

Inspect the guest's PCI, DRM, and Vulkan devices before a GPU test. A listed Vulkan device is not proof of hardware acceleration. Run a real inference workload and record the device and output. Reject llvmpipe, software Vulkan, and CPU fallback as GPU evidence.

The current nested VM has no `/dev/dri` device. Do not detach or rebind the host GPU to change that. GPU inference and Radeon benchmarks remain unavailable in this VM. Continue CPU and hardware-independent tests. A requested GPU run must report failure when no physical accelerator is available.

## Evidence boundaries

VM results cover the VM's guest, services, and automated browser only. Use simulated microphone input for repeatable browser tests. They do not establish physical Windows/Firefox microphone or speaker behavior, listening quality, Radeon performance, production model-array access, or actual Proxmox LXC behavior. Record simulated nested-Proxmox tests separately from real Proxmox acceptance.
