# DaySetta installer and Linux base

DaySetta = xnulinux packaged as a product: a small Linux **base** that does nothing but start macOS, an **installer ISO** that
puts the base and macOS on a disk, and the **Configurator** (an app inside macOS) for what only Linux can reach.

```
 installed machine                                  installer ISO (live)
 ┌────────────────────────────────────┐            ┌──────────────────────────────────────────────┐
 │ UEFI → GRUB (hidden) → Linux base  │            │ live Linux + base.squashfs + installer engine │
 │   daysetta-fki   fki.ko + carve-out│            │   dsinstall.py  stages, progress, ETA, API    │
 │   daysetta-macos xnu.ko → macOS    │            │   installer/ui  macOS-style Setup Assistant   │
 │   daysetta-display  fb → screen,   │            │   kiosk.py      cage + WebKitGTK, full screen │
 │                     keyboard/mouse │            └──────────────────────────────────────────────┘
 │   daysetta-hostd  :8700 (xnu0)     │◄── REST ── DaySetta Configurator (macOS app)
 │ partitions: EFI | base | macOS(APFS)│            Wi-Fi, Bluetooth, drivers, graphics, power
 └────────────────────────────────────┘
```

## Directories

| path | what | verified |
|---|---|---|
| `base/daysetta-display.c` | macOS framebuffer → the machine's fbdev; every evdev keyboard/mouse/tablet → XnuInput records | yes: pixels match, input records checked with a uinput device |
| `base/daysetta-boot`, `systemd/*.service`, `after-run` | start macOS from `/etc/daysetta/daysetta.conf`; macOS shutdown → power off, panic → restart (not in a loop) | not run as units (the dev machine boots with `scripts/xnulinux-boot.sh`) |
| `base/daysetta-hostd.py` | API for the Configurator: Wi-Fi (nmcli), Bluetooth (bluetoothctl), drivers (modalias → modules), display, config, power | yes, live from macOS; Wi-Fi/Bluetooth hardware not present on the dev VM |
| `configurator/app` + `configurator/web` | native window (Objective-C, WKWebView) + the settings UI served by hostd | yes: runs in macOS, talks to the base over xnu0 |
| `configurator/swift` | the same app in SwiftUI (same API) | **not compiled**: no Swift toolchain for macOS targets runs on this host (see below) |
| `installer/backend` | probe (CPU features, PAC, GPUs, disks), IPSW list (Apple CDN via the firmware database), engine, `restore.py` (the pipeline above) | probe, feed, demo run: yes; the macOS stages: not through the installer yet |
| `installer/ui` | installer screens, progress with time estimate | yes: in Safari against the demo engine |
| `installer/iso/build-iso.sh` | ISO assembly | **not run** |

## How macOS gets onto the disk

Not from a pre-installed image: the same pipeline that built this project's own `mac.img` (macOS 27.2) runs on Linux, from Apple's
restore image (`installer/backend/restore.py` wraps it, one function per installer stage):

| stage | tool | what it does |
|---|---|---|
| download | `product.py inputs` (Droid-VM) + `ipsw` | only the members the virtual Mac needs (about 14 of the 25.6 GB: HTTP ranges, checked against Apple's manifest), AEA decryption, kernelcache, trust caches |
| restore | `make-macos-disk.py` (Droid-VM) + `apfs.ko` (Linux apfs-rw) | the APFS container: System (cryptex merged in), Data, Preboot, VM, Update, Hardware, xART |
| account | `post-disk.sh`, `tools/hosted/gui-user.py` | GUID partition table around the container, the user (login window or automatic login), console shell, disabled daemons, keyboard, sysctl, GPU plugin |
| patch | `pac/pacdisk_cache.py`, `pac/pacdisk_macho.py` | PAC instructions rewritten on the disk, only when the CPU has no pointer authentication |
| kernel | `scripts/vm-xnu-rebuild.sh`, `pac/merge-trustcache.py` | the kernel collection (our XNU + Apple's kexts from the kernelcache; `MACOS_PACNULL` only without PAC) and the trust cache |

Status: each step ran by hand on this machine to make `mac.img`. They have **not** been run in sequence through the installer, and
the installer image does not exist yet (`build-iso.sh` never ran). Open points:

- the Droid-VM tree (github.com/Droid-VM/macOS-DroidVM: `scripts/`, `sources/linux-apfs-rw`, `k27/`) and its prebuilt XNU objects
  have to be shipped in the installer image (stripped), and `apfs.ko` built for the image's kernel;
- only macOS 27.2 (26B123) can be built: that is the version Droid-VM's configuration and our kernel patches are made for;
- the builder needs about 45 GB of scratch space, root, and `kernel.apparmor_restrict_unprivileged_userns=0` while it runs;
- the apfs-rw driver must have one volume mounted at a time (it crashed the host with several).

Facts from the real 27.2 restore image (read with HTTP Range requests, 4 requests for the index): 25.6 GB in total; the virtual
Mac needs `OS` (11.3 GB, AEA), `Cryptex1,SystemOS` (2.4 GB, AEA), a 54 MB cryptex, `kernelcache.release.vma2` and the trust caches.

## Resuming and the prepared-inputs volume

**Resume.** When the chosen disk already holds a DaySetta layout (ESP `DS-BOOT`/`DAYSETTA` + ext4 `daysetta-base`), the CLI offers to continue it:
nothing is formatted, the base system is kept, and every stage skips what is done (the downloaded members, the built APFS container, the
account/Data volume, the prepared kernel). `--yes` resumes without asking.

**No IPSW download.** A volume (or disk) whose file system is labelled `DAYSETTA-MACOS` and holds `macos-27.2/` (the restore image's
members exactly as Apple serves them, plus the inventory) is used instead of the download: `fetch_inputs` copies it into the work tree
(`seed_from_volume`), decrypts, and carries on. Attach it before starting the installer (`openstack server add volume`).

Make one with `tools/openstack/make-inputs-volume.py` (root; ~13.3 GB, fits a 15 GB volume), then
`glance.py upload IMG NAME raw` and `glance.py volume IMAGE_ID NAME 15`.

The ISO's GRUB finds its medium by `/live/vmlinuz` (not by label), and the installed disk's ESP is labelled `DS-BOOT` and mounted by
partition label, so booting the installer again with a half-installed disk attached cannot pick the wrong file system.
