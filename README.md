# daysetta-source

The open-source part of **DaySetta**: macOS (and the groundwork for iOS) hosted on non-Apple arm64 Linux machines, installed from a small
Linux-based installer. DaySetta is [xnulinux](docs/XNULINUX.md) (XNU as a Linux kernel module, `xnu.ko` + `fki.ko`) plus an installer and a
Linux base that only loads macOS.

> **This repository does not build or install on its own.** It is the part that can be published. The rest needs Apple's proprietary
> toolchain and software, which are not here and that you must supply yourself (see *What is not here*).

## What is here
| Directory | What it is | License |
|---|---|---|
| `xnu-patches/` | patch series for Apple's open-source XNU (xnu-12377): the Linux machine layer, host devices, userland compatibility, EL0 emulation of instructions the host CPU lacks | APSL-2.0 (patches to APSL code) |
| `xnu-ko/`, `fki-ko/` | the kernel modules: `xnu.ko` hosts XNU, `fki.ko` is its interface to Linux (memory carve-out, timers, blobs) | GPL-2.0 |
| `kexts/` | native kexts for the hosted XNU: display, disk, input, ethernet, CPU, APFS visibility, sysconfig | see SPDX headers |
| `gpu/` | CPU Metal plugin (Metal to Vulkan to lavapipe), Venus patches, DRM bridge | MIT / see SPDX |
| `installer/` | the installer: CLI, backend (disk, base, IPSW fetch, APFS container, account, PAC rewrite, FIPS reseal, kernel, boot), ISO builder, resume/repair | GPL-2.0 |
| `base/` | the Linux base: boot driver `daysetta-boot`, display/pointer program `daysetta-display`, host service `daysetta-hostd`, carve-out calculator, systemd units | GPL-2.0 |
| `configurator/` | the in-macOS DaySetta Configurator (web UI and the Swift/ObjC app sources) | GPL-2.0 |
| `scripts/`, `tools/` | launcher, host capability report, kernel rebuild, guest tuning, user/account setup | GPL-2.0 |
| `docs/` | `installer.md`, `ios-port.md` (iPhone Duo 27.2.1 findings), `XNULINUX.md` | |

Every source file names its license in an `SPDX-License-Identifier` line; the texts are in `LICENSES/`.

## What is not here
- **Apple software**: the macOS/iOS restore images (IPSW), kernelcaches, kexts, trust caches, the dyld cache, SDKs (`toolchains/sdks/*`), Xcode
  command-line tools and the Darwin cross toolchain, `ipsw`-extracted files. The installer fetches the IPSW members from Apple's servers at install time.
- **The Droid-VM build tree** ([Droid-VM/macOS-DroidVM](https://github.com/Droid-VM/macOS-DroidVM), with UniXNU components): the APFS container builder,
  `kc-build.py` (kernel collection from XNU plus Apple's kexts), `product.py` and the SDK-dependent kext builds. The installer expects it at `DSI_DVM`
  or `/usr/lib/daysetta/dvm`; the ISO builder copies a tree you prepare.
- **Built artifacts**: kernel collection `kc.bin`, `kernel.macho`, `fki.ko`/`xnu.ko` binaries, the Metal plugin bundle, the Configurator app, ISO images.
- **Private operations** and screenshots.
Without those the installer's preflight stops with a list of what is missing; with them (and your own right to use Apple's software) it builds
the ISO (`installer/iso/build-iso.sh`) and installs.

## Where to start
- `docs/installer.md`: stages, resume and repair, the DAYSETTA-MACOS inputs volume.
- `docs/XNULINUX.md`: how the hosted XNU works.
- `docs/ios-port.md`: what porting the iPhone Duo (iOS 27.2.1) to this approach needs, and where it is blocked.
- `installer/iso/build-iso.sh`: the ISO builder (Ubuntu 26.04 arm64 host, kernel 7.0.0-30 modules).

## Legal
No Apple firmware, IPSW, kernelcache or binary is part of this repository. Apple's software licenses restrict where and how its operating systems
may run; you are responsible for complying with them. "Apple", "macOS", "iOS" and "Metal" are trademarks of Apple Inc.; this project is not affiliated with Apple.
