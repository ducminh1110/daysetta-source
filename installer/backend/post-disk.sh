#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# After Droid-VM's make-macos-disk.py (APFS container built on Linux from the IPSW): make it a disk xnu.ko can boot
# (kexts/XnuDisk wants a GUID partition table around the APFS container) and add xnulinux's Data-volume settings
# (what scripts/mk-macvm-disk.sh does on a Mac: local user, console shell job, disabled daemons, keyboard type, sysctl.conf).
#   [DS_USER=name DS_PASSWORD=pw DS_REALNAME='Full Name' DS_AUTOLOGIN=0|1 DVM=path-to-Droid-VM-tree] post-disk.sh DISKDIR OUT_IMG      DISKDIR = artifacts/27.2/disk (data-store.img, disk.json)
# The container sits at disk.json window_offset inside data-store.img; the bytes before it (the store's header, no use here)
# become the partition table, so the file is used in place: no second 20 GB copy.
set -euo pipefail
DISKDIR=$(realpath "$1"); OUT=$2
POC=${POC:-$HOME/macos/xnulinux}
J=$DISKDIR/disk.json
OFF=$(python3 -c "import json;print(json.load(open('$J'))['window_offset'])")
BYTES=$(python3 -c "import json;print(json.load(open('$J'))['bytes'])")
ROOT_UUID=$(python3 -c "import json;print(json.load(open('$J'))['system']['uuid'])")
DATA_UUID=$(python3 -c "import json;print(json.load(open('$J'))['data']['uuid'])")
DATA_IDX=$(python3 -c "import json;print(json.load(open('$J'))['data']['index'])")
STORE=$DISKDIR/data-store.img
SECT=512
[ $((OFF % 4096)) = 0 ] || { echo "window offset $OFF is not 4 KiB aligned"; exit 1; }
if [ ! -e "$DISKDIR/store-header.bin" ]; then head -c "$OFF" "$STORE" > "$DISKDIR/store-header.bin"; fi
if ! grep -q '^apfs ' /proc/modules; then sudo insmod "${DVM:-$HOME/w/dvm}/sources/linux-apfs-rw/apfs.ko"; fi

# 0. the System volume's User Template (one volume mounted at a time: the apfs-rw driver crashed the host with several)
SYS_IDX=$(python3 -c "import json;print(json.load(open('$J'))['system']['index'])")
USER_TEMPLATE=$(mktemp -d)/UserTemplate
LOOP=$(sudo losetup --find --show --read-only --offset "$OFF" --sizelimit "$BYTES" "$STORE")
M=$(mktemp -d)
sudo mount -t apfs -o "ro,vol=$SYS_IDX" "$LOOP" "$M"
sudo cp -a "$M/System/Library/User Template" "$USER_TEMPLATE"
mkdir -p "$(dirname "$USER_TEMPLATE")/CoreServices"
sudo cp "$M/System/Library/CoreServices/SystemVersion.plist" "$(dirname "$USER_TEMPLATE")/CoreServices/"
sync; sudo umount "$M"; sudo losetup -d "$LOOP"; rmdir "$M"

# 1. Data volume: xnulinux's settings
LOOP=$(sudo losetup --find --show --offset "$OFF" --sizelimit "$BYTES" "$STORE")
M=$(mktemp -d)
cleanup() { sudo umount "$M" 2>/dev/null || true; sudo losetup -d "$LOOP" 2>/dev/null || true; rmdir "$M" 2>/dev/null || true; }
trap cleanup EXIT
sudo mount -t apfs -o "readwrite,vol=$DATA_IDX" "$LOOP" "$M"
D=$M
DISABLE="com.apple.watchdogd com.apple.iomfb_bics_daemon com.apple.audiomxd com.apple.audio.coreaudiod com.apple.PerfPowerServices
 com.apple.PerfPowerServicesExtended com.apple.oahd com.apple.oahd-root-helper com.apple.apsd com.apple.AppSSODaemon
 com.apple.filesystems.fskitd com.apple.fairplayd ${DISABLE:-}"
sudo mkdir -p "$D/Library/GPUBundles" "$D/Library/LaunchDaemons" "$D/private/var/db/com.apple.xpc.launchd"
if [ -d "$POC/gpu/xnu-cpu-metal/dist/XnuCpuMetal.bundle" ]; then
  sudo rm -rf "$D/Library/GPUBundles/XnuCpuMetal.bundle"
  sudo cp -a "$POC/gpu/xnu-cpu-metal/dist/XnuCpuMetal.bundle" "$D/Library/GPUBundles/"
  sudo rm -f "$D/Library/GPUBundles/XnuCpuMetal.bundle/Contents/Frameworks/libvulkan_virtio.dylib"	# the Venus driver: no GPU bridge here
  sudo chown -R 0:0 "$D/Library/GPUBundles"
else
  echo "WARNING: no CPU Metal plugin in this installer: macOS will not get a desktop" >&2
fi
# the guest's tuning: shared shader cache, and the background warm-up of the cache for Safari and Chrome (tools/guest)
if [ -d "$POC/tools/guest" ]; then
  sudo mkdir -p "$D/Library/LaunchAgents" "$D/usr/local/bin" "$D/usr/local/share/xnulinux"
  for f in org.xnulinux.metalcache.plist org.xnulinux.warmcache.plist; do [ -f "$POC/tools/guest/$f" ] && sudo cp "$POC/tools/guest/$f" "$D/Library/LaunchAgents/" && sudo chmod 644 "$D/Library/LaunchAgents/$f"; done
  [ -f "$POC/tools/guest/xnu-warmcache.sh" ] && sudo cp "$POC/tools/guest/xnu-warmcache.sh" "$D/usr/local/bin/" && sudo chmod 755 "$D/usr/local/bin/xnu-warmcache.sh"
  [ -f "$POC/tools/guest/wk-warm.html" ] && sudo cp "$POC/tools/guest/wk-warm.html" "$D/usr/local/share/xnulinux/"
  sudo chown -R 0:0 "$D/Library/LaunchAgents" "$D/usr/local/bin" "$D/usr/local/share/xnulinux"
  true
fi
if [ -d "$POC/configurator/build/DaySetta Configurator.app" ]; then sudo mkdir -p "$D/Applications"; sudo rm -rf "$D/Applications/DaySetta Configurator.app"; sudo cp -a "$POC/configurator/build/DaySetta Configurator.app" "$D/Applications/"; sudo chown -R 0:80 "$D/Applications/DaySetta Configurator.app"; fi
sudo D="$D" DISABLE="$DISABLE" python3 - <<'PY'
import os, plistlib
D = os.environ["D"]
def dump(p, obj):
    plistlib.dump(obj, open(p, "wb")); os.chown(p, 0, 0); os.chmod(p, 0o644)
dump(D + "/Library/LaunchDaemons/xnulinux.shell.plist",
     {"Label": "xnulinux.shell", "ProgramArguments": ["/bin/bash", "-i"], "RunAtLoad": True,
      "StandardInPath": "/dev/console", "StandardOutPath": "/dev/console", "StandardErrorPath": "/dev/console",
      "EnvironmentVariables": {"HOME": "/var/root", "LOGNAME": "root", "USER": "root", "SHELL": "/bin/bash", "TERM": "dumb",
                               "PATH": "/bin:/usr/bin:/sbin:/usr/sbin", "PS1": "xnulinux# "}})
dump(D + "/Library/LaunchDaemons/xnulinux.awake.plist",
     {"Label": "xnulinux.awake", "RunAtLoad": True,
      "ProgramArguments": ["/usr/bin/pmset", "-a", "displaysleep", "0", "sleep", "0", "disksleep", "0"]})
os.makedirs(D + "/Library/LaunchAgents", exist_ok=True)
dump(D + "/Library/LaunchAgents/xnulinux.nosaver.plist",
     {"Label": "xnulinux.nosaver", "RunAtLoad": True, "LimitLoadToSessionType": "Aqua",
      "ProgramArguments": ["/usr/bin/defaults", "-currentHost", "write", "com.apple.screensaver", "idleTime", "-int", "0"]})
p = D + "/private/var/db/com.apple.xpc.launchd/disabled.plist"
disabled = plistlib.load(open(p, "rb")) if os.path.exists(p) else {}
disabled.update({label: True for label in os.environ["DISABLE"].split()})
dump(p, disabled)
os.makedirs(D + "/Library/Preferences", exist_ok=True)
dump(D + "/Library/Preferences/com.apple.keyboardtype.plist", {"keyboardtype": {"22529-4617-0": 40}})
p = D + "/private/etc/sysctl.conf"
os.makedirs(os.path.dirname(p), exist_ok=True)
open(p, "w").write("kern.memorystatus_highwater_enabled=0\n"); os.chown(p, 0, 0); os.chmod(p, 0o644)
print("console shell job, no screen saver, %d daemons disabled, keyboard type, sysctl.conf" % len(disabled))
PY
# the desktop that boots fast: launchd jobs of hardware this machine has not (and of services nobody uses here) disabled, Spotlight and the rest
sudo python3 "$POC/tools/hosted/boot-trim.py" "$D"
# the local user, automatic login, Setup Assistant done (needs the System volume's User Template: read-only mount of the
# system volume of this same container is not possible beside the Data mount, so the template comes from the OS member)
if [ -d "${USER_TEMPLATE:-}" ]; then sudo env GUI_AUTOLOGIN="${DS_AUTOLOGIN:-1}" GUI_REALNAME="${DS_REALNAME:-}" python3 "$POC/tools/hosted/gui-user.py" "$D" "$USER_TEMPLATE" "${DS_USER:-xnu}" "${DS_PASSWORD:-xnulinux}"; fi
sync; cleanup; trap - EXIT

# 2. the GUID partition table around the container (the store's header area becomes the table)
LAST=$((OFF + BYTES))
truncate -s $((LAST + 1048576)) "$STORE"
python3 - "$STORE" "$OFF" <<'PY'
import sys
f = open(sys.argv[1], "r+b"); n = int(sys.argv[2])
f.seek(0)
chunk = bytes(1 << 20)
left = n
while left:
    k = min(left, len(chunk)); f.write(chunk[:k]); left -= k
PY
sgdisk -o "$STORE" >/dev/null
sgdisk -a 1 -n "1:$((OFF / SECT)):$(((OFF + BYTES) / SECT - 1))" -t 1:69646961-6700-11AA-AA11-00306543ECAC -c 1:"Container" "$STORE" >/dev/null
sgdisk -p "$STORE"
# the trust cache of this OS (Apple's static trust cache bundle of the IPSW) and what xnulinux-boot.sh reads
cat > "$OUT.conf" <<EOF
ROOT_UUID=$ROOT_UUID
BOOT_UUID=$DATA_UUID
CONTAINER_OFFSET=$OFF
CONTAINER_BYTES=$BYTES
EOF
mv "$STORE" "$OUT"
echo "disk: $OUT  (conf: $OUT.conf)"
