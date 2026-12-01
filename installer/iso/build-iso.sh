#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Build the DaySetta installer ISO (arm64, UEFI) on an arm64 Ubuntu/Debian machine with the same kernel package as the one
# the modules are built for. Needs: debootstrap squashfs-tools xorriso grub-efi-arm64-bin mtools dosfstools (run as root).
#
#   installer/iso/build-iso.sh [OUT.iso]
#
# Two root file systems from one debootstrap:
#   base.squashfs  the DaySetta base that gets installed on the target disk: kernel, systemd, NetworkManager, BlueZ, the
#                  xnulinux modules (fki.ko, xnu.ko), daysetta-boot / -display / -hostd and their units. No desktop, no login.
#   the live image the base + live-boot + a kiosk (cage + WebKitGTK) showing the installer UI + the installer engine, with
#                  base.squashfs inside it (/usr/lib/daysetta/base.squashfs) for the installer to copy.
set -euo pipefail
R=$(cd "$(dirname "$0")/../.." && pwd); OUT=${1:-$(getent passwd ${SUDO_USER:-root} | cut -d: -f6)/macos/daysetta-installer.iso}
W=${WORK:-/var/tmp/dsiso}; SUITE=${SUITE:-$(. /etc/os-release; echo "${VERSION_CODENAME}")}; KVER=${KVER:-$(uname -r)}
MIRROR=${MIRROR:-http://ports.ubuntu.com/ubuntu-ports}
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
for t in debootstrap mksquashfs xorriso grub-mkstandalone mformat; do command -v $t >/dev/null || { echo "missing: $t" >&2; exit 1; }; done
for f in fki-ko/fki.ko xnu-ko/xnu.ko; do [ -e "$R/$f" ] || { echo "build $f first (scripts/xnulinux-boot.sh builds both)" >&2; exit 1; }; done
mkdir -p "$W" "$W/cache"; cd "$W"
sh_chroot() { chroot "$1" /usr/bin/env DEBIAN_FRONTEND=noninteractive bash -c "$2"; }
mounts() { for m in proc sys dev dev/pts; do mount --bind /$m "$1/$m" 2>/dev/null || true; done; }
umounts() { for m in dev/pts dev sys proc; do umount -l "$1/$m" 2>/dev/null || true; done; }

# ---- 1. the base ------------------------------------------------------------------------------------------------
if [ ! -d base/usr ]; then
  debootstrap --variant=minbase --components=main,universe --cache-dir="$W/cache" --include=dbus,systemd,systemd-sysv,udev,kmod,initramfs-tools,network-manager,bluez,iw,wpasupplicant,nftables,dnsmasq-base,python3,python3-numpy,rsync,procps,git,curl,xz-utils,pciutils,usbutils,ca-certificates,zstd,sudo,iproute2,gnupg \
    "$SUITE" base "$MIRROR"
  # the kernel is in the updates pocket, not the release one
  cat > base/etc/apt/sources.list <<SRC
deb $MIRROR $SUITE main universe
deb $MIRROR $SUITE-updates main universe
deb $MIRROR $SUITE-security main universe
SRC
  mounts base
  sh_chroot base "apt-get update -qq && apt-get install -y -qq --no-install-recommends linux-image-$KVER linux-modules-$KVER linux-firmware"
  umounts base
fi
cp "$R/fki-ko/fki.ko" "$R/xnu-ko/xnu.ko" base/usr/lib/ 2>/dev/null || true
install -d base/usr/lib/daysetta base/etc/daysetta base/etc/systemd/system
install -m755 "$R"/base/daysetta-boot "$R"/base/after-run "$R"/base/daysetta-hostd.py "$R"/base/daysetta-carve base/usr/lib/daysetta/
cp "$R/fki-ko/fki.ko" "$R/xnu-ko/xnu.ko" base/usr/lib/daysetta/
gcc -O2 -o base/usr/lib/daysetta/daysetta-display "$R/base/daysetta-display.c"
[ -x "$R/gpu/xnu-drm/xnudrmd" ] && install -m755 "$R/gpu/xnu-drm/xnudrmd" base/usr/lib/daysetta/ || true
install -m755 "$R/scripts/xnulinux-hostcaps.sh" base/usr/lib/daysetta/hostcaps
cp -r "$R/configurator/web" base/usr/lib/daysetta/configurator-web
install -m644 "$R"/base/systemd/*.service base/etc/systemd/system/
cp "$R/base/daysetta.conf.example" base/etc/daysetta/daysetta.conf
# Ubuntu's NetworkManager leaves wired Ethernet to netplan ("unmanaged-devices=*,except:type:wifi,..."), and this image has no
# netplan configuration: the wired NIC would never get an address. An empty file of the same name overrides it. xnu0 (the link
# to macOS, addressed by daysetta-boot) stays unmanaged.
# the console / display drivers of virtual machines, loaded at boot (udev does not load them in time on its own)
install -d base/etc/modules-load.d
printf 'virtio-gpu\nbochs\nqxl\ncirrus-qemu\nhyperv_drm\nvmwgfx\nast\n' > base/etc/modules-load.d/daysetta-gpu.conf
install -d base/etc/NetworkManager/conf.d
: > base/etc/NetworkManager/conf.d/10-globally-managed-devices.conf
printf '[keyfile]\nunmanaged-devices=interface-name:xnu0\n' > base/etc/NetworkManager/conf.d/20-daysetta.conf
mounts base
sh_chroot base "depmod -a $KVER; systemctl enable daysetta-fki daysetta-macos daysetta-hostd daysetta-display NetworkManager bluetooth; systemctl disable NetworkManager-wait-online || true; systemctl disable getty@tty1 || true; systemctl mask getty@tty1 || true
  echo daysetta > /etc/hostname; passwd -l root; update-initramfs -u -k $KVER; apt-get clean; rm -rf /var/lib/apt/lists/*"
umounts base
# the kernel's command line (mem= and the carve-out) is written per machine by the installer (grub.cfg), not here
rm -f base.squashfs; mksquashfs base base.squashfs -comp zstd -Xcompression-level 15 -noappend -quiet

# ---- 2. the live image ------------------------------------------------------------------------------------------
rm -rf live; cp -a base live; mounts live
sh_chroot live "apt-get update -qq; apt-get install -y -qq --no-install-recommends live-boot llvm-21 clang-21 lld-21 make git patch bison flex cmake ninja-build file bc python3-yaml gcc g++ libc6-dev \
  gdisk dosfstools e2fsprogs squashfs-tools rsync parted grub-efi-arm64-bin libfsapfs-utils; update-initramfs -u -k $KVER; apt-get clean; rm -rf /var/lib/apt/lists/*"
umounts live
systemctl --root=live disable daysetta-macos daysetta-fki daysetta-display 2>/dev/null || true
# storage drivers that are modules (virtio-blk and virtio-scsi are built into the kernel): load them at boot so every kind of disk shows up
install -d live/etc/modules-load.d
printf 'nvme\nahci\nusb_storage\nuas\nmmc_block\nmpt3sas\nmegaraid_sas\nhv_storvsc\nvmw_pvscsi\n' > live/etc/modules-load.d/daysetta-storage.conf
# the repository's own layout under /usr/lib/daysetta/xnulinux (the installer's restore stages call scripts/ relative to it)
X=live/usr/lib/daysetta/xnulinux; install -d $X
for d in installer scripts xnu-patches kexts tools/hosted tools/guest configurator/web base build/IONetworkingFamily-188; do mkdir -p $X/$(dirname $d); cp -a "$R/$d" $X/$(dirname $d)/; done
[ -d "$R/configurator/build" ] && cp -a "$R/configurator/build" $X/configurator/
[ -d "$R/gpu/xnu-cpu-metal/dist" ] && { mkdir -p $X/gpu/xnu-cpu-metal; cp -a "$R/gpu/xnu-cpu-metal/dist" $X/gpu/xnu-cpu-metal/; }
chmod 755 $X/installer/iso/dsi-start $X/installer/*.py
# the Droid-VM tree (github.com/Droid-VM/macOS-DroidVM) without what is too big or built later: the image builder, the Linux APFS driver, product.py
UH=$(getent passwd ${SUDO_USER:-root} | cut -d: -f6)	# the invoking user's home ($HOME is /root under sudo)
DVM=${DVM:-$UH/w/dvm}
if [ -d "$DVM/scripts" ]; then
  # The whole Droid-VM tree the installer needs: the image builder (scripts, apfs.ko), product.py, and the kernel build (XNU tree and objects
  # in out/k27 and out/x12377, toolchains, the macOS SDK for the kernel extensions' headers). Not copied: this machine's own inputs and
  # results (artifacts, kc27.bin and kc-k27.bin hold Apple's kexts: the installer makes them from the user's own restore image).
  # Private use only: the macOS SDK is Apple's and is not for redistribution.
  install -d live/usr/lib/daysetta/dvm
  rsync -a --exclude /.git --exclude /artifacts --exclude /research --exclude /toolchains/sdks/ios-sdks --exclude "/toolchains/sdks/*.tar.xz" --exclude "/toolchains/ipsw/ipsw.x86_64" --exclude "/toolchains/ipsw/*.tar.gz" \
    --exclude "*.pkg" --exclude "*.deb" --exclude /out/rig --exclude /out/unixnu-efi --exclude /out/linux/tmp --exclude /out/linux/cache --exclude /out/kc/kc27.bin --exclude /out/k27/kc-k27.bin "$DVM/" live/usr/lib/daysetta/dvm/
  # kc-build.py (with MACOS_PACNULL) imports pacnull_np from a path of the development machine: point it at the copy in this repository
  sed -i 's#~/macos/xnulinux-user/pacnull#~/w/poc/installer/backend/pac/pacnull#' live/usr/lib/daysetta/dvm/scripts/kc-build.py
fi
echo "127.0.1.1 daysetta" >> live/etc/hosts
printf '\nprecedence ::ffff:0:0/96  100\n' >> live/etc/gai.conf	# IPv4 first: a network without IPv6 makes every connection wait for the IPv6 try
cp base.squashfs live/usr/lib/daysetta/base.squashfs
IPSW=${IPSW_TOOL:-$UH/macos/ipsw-arm64/ipsw}; [ -x "$IPSW" ] && install -m755 "$IPSW" live/usr/local/bin/ipsw || echo "no ipsw tool: the installer's preflight will say so"
cp "$R"/installer/iso/dsi-installer.service live/etc/systemd/system/
systemctl --root=live enable dsi-installer
rm -rf iso && mkdir -p iso/live iso/boot/grub
mksquashfs live iso/live/filesystem.squashfs -comp zstd -Xcompression-level 15 -noappend -quiet
cp live/boot/vmlinuz-$KVER iso/live/vmlinuz; cp live/boot/initrd.img-$KVER iso/live/initrd
cat > iso/boot/grub/grub.cfg <<GRUB
set timeout=5
search --no-floppy --file --set=root /live/vmlinuz
menuentry "Install DaySetta" { linux /live/vmlinuz boot=live quiet loglevel=0; initrd /live/initrd }
menuentry "Auto install DaySetta (smallest suitable disk is erased after one confirmation)" { linux /live/vmlinuz boot=live quiet loglevel=0 dsi.auto; initrd /live/initrd }
menuentry "Install DaySetta (serial console)" { linux /live/vmlinuz boot=live loglevel=3 dsi.serial console=tty0 console=ttyS0,115200 console=ttyAMA0,115200; initrd /live/initrd }
GRUB
# the UEFI image: a standalone GRUB in an EFI system partition image, the whole thing also an ISO 9660 file system
grub-mkstandalone -O arm64-efi -o iso/EFI-BOOTAA64.EFI "boot/grub/grub.cfg=iso/boot/grub/grub.cfg"
dd if=/dev/zero of=iso/efi.img bs=1M count=8 status=none; mformat -i iso/efi.img ::; mmd -i iso/efi.img ::/EFI ::/EFI/BOOT
mcopy -i iso/efi.img iso/EFI-BOOTAA64.EFI ::/EFI/BOOT/BOOTAA64.EFI
xorriso -as mkisofs -iso-level 3 -full-iso9660-filenames -R -J -volid DAYSETTA -e efi.img -no-emul-boot -isohybrid-gpt-basdat -append_partition 2 0xef iso/efi.img -o "$OUT" iso
ls -la "$OUT"
