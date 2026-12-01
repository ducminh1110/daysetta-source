# iOS on xnulinux: what the iPhone Duo IPSW is, and what a port needs

Target: iPhone19,4 (iPhone Duo, board v68ap) iOS 27.2.1 (24B91034), 12.5 GiB, signed.
URL: https://updates.cdn-apple.com/2026FallFCS/a553d457-a2b6-4b9d-86f9-2f9d67631fd6/iPhone19,4_27.2.1_24B91034_Restore.ipsw
(read with installer/backend/rangezip.py: the zip index and single members come over HTTP Range, no 12 GB download needed.)

## What the IPSW holds (read 2026-12-01)
- 188 members, 3 build identities, all for the real board `v68ap` (Customer Erase / Upgrade / Recovery). No virtual-platform identity.
- Kernel: `kernelcache.release.v6x-pandia` (the A19-class kernel), plus `Firmware/sptm.t8160.release.im4p` and `Firmware/txm.iphoneos.release.im4p`
  (the secure page-table monitor and the trusted execution monitor that the kernel cannot run without on this silicon).
- iBoot, `sep-firmware.v68`, the root file system `141-28898-100.dmg.aea` (9 GiB), a system cryptex `141-28400-104.dmg.aea` (2.3 GiB), more cryptexes.
  The `.aea` files are encrypted: the key comes from Apple's key server for this build (as for the macOS IPSW, `ipsw fw aea --key`).

## Why it differs from the macOS port
macOS 27.2 booted here because the IPSW carries a *virtual* kernel collection (VirtualMac2,1 / vma2macosap) whose kexts are paravirtual
(AppleParavirtGPU, virtio-style storage and network), and the open XNU source (xnu-12377) was built without SPTM. The iPhone IPSW has none of that:
its kernelcache drives real silicon (AIC, PMGR, AMCC, AGX, the display pipe, SEP mailbox).

vphone-linux (the project in the request) gets around this with parts that are not in the iPhone IPSW:
1. **cloudOS** (Private Cloud Compute) firmware for the `vresearch101` virtual platform: its iBoot and kernel collection, which is what actually boots.
   cloudOS 26.4 beta (23E5207q), https://updates.cdn-apple.com/private-cloud-compute/c0ecdb4b310cf5239ab2b248dd3098eec297dc5aa3bbe6ada27273262b0b8b64 (1.2 GB);
   it is the newest cloudOS that still has the firmware the VM needs.
2. **iOS userland** (the iPhone IPSW's root file system and cryptexes) restored on top, with vphone-cli's custom firmware patches (CFW).
3. A machine that supplies **SPTM/TXM** (GXF/SPRR guarded levels), an emulated **SEP** (OpenSEP) with the encrypted Data volume, a USB touchscreen, a
   paravirtual GPU (reims-vgpu) and Metal-to-Vulkan (metal2vulkan). It runs under QEMU TCG, or natively with KVM on Apple Silicon.

## What an xnulinux port of iOS would have to add
| Need | State here |
|---|---|
| Kernel for the virtual platform without SPTM/TXM | the open XNU source builds without SPTM (macOS did); the iOS configuration (XNU_TARGET_OS_IOS, pmap paths) has not been built |
| Virtual-platform kexts of cloudOS (vresearch101) | not fetched; cloudOS IPSW has to be read, its kernel collection split like `product.py inputs` does for macOS |
| iOS root + cryptexes as APFS volumes | the APFS builder (make-macos-disk.py) is macOS-specific (volume roles, cryptex layout) |
| Data protection / keybag without a SEP | macOS only needed a stub (`xnu-keystore.bin`); iOS needs working class keys, so the SEP side has to be emulated or faked far further |
| Springboard needs a GPU path, MobileGestalt for an iPhone, touch input, vphoned-like helper | CPU Metal plugin exists for macOS (lavapipe); touch via XnuInput would be new |
| 12 GiB IPSW + 9 GiB root + cryptexes + 64 GiB image | this machine has ~7 GB free on `/`; `sdb` holds the macOS image |

## Suggested order
1. Read the cloudOS IPSW (1.2 GB): is there a `vresearch101` kernel collection and what kexts does it have? (hours)
2. Build XNU for the iOS target without SPTM against the cloudOS kexts, boot to launchd with an empty root. (days)
3. Restore the iPhone root + cryptexes into an APFS container (needs the AEA keys). (days)
4. Keystore, display, touch, GPU. (weeks)
Steps 1 and 2 decide whether the port is realistic at all.

## Update: what UniXNU (github.com/UniXNU/UniXNU) changes
UniXNU already runs iPadOS 26/27 on non-Apple ARM64 (Xiaomi Pad 6S Pro, SM8550) through UEFI, with profiles `ipados-17.7.11`, `-26.5.2`, `-27.0.1-24A446`.
Its route is not the vphone one (no cloudOS, no SPTM emulation):
- the kernel is the open xnu-12377 source built for the BCM2837 machine config (the same `DEVELOPMENT_ARM64_BCM2837` this repo's XNU uses), with a
  patch series that adds the Darwin 26/27 system calls, KPIs and shared-region changes (`profiles/os/*/patches/xnu/series`);
- the iPad's own kexts come from the IPSW's kernelcache (fetch: KernelCache, DeviceTree, StaticTrustCache, Cryptex1,SystemTrustCache) and are
  prelinked against that kernel (kits/XnuPrelink), only the `roots` list of the profile (AMFI, IOStorageFamily, apfs, IOSurface, corecrypto, ...) plus our own drivers;
- the device tree is rewritten (`adt` section of profile.toml: model, target-type, chosen/* security flags such as `amfi-only-platform-code`);
- drivers: ArmDTPlatform, ArmCpu, AppleKeyStoreState (the data-protection side without a SEP), DarwinBoot, SoftwareAES, RamBlock, Virtio*.
So SPTM/TXM do not have to be emulated: the kexts do not call them, only the iOS kernel's pmap does and that kernel is replaced.
This is the same structure as the macOS 27.2 port here (xnu-12377 + 27.x userland patches), so an iOS profile is a variation, not a new architecture.

## Inputs of iPhone19,4 24B91034 read on 2026-12-01 (in ~/w/ios-inputs, 28 MB)
- `kernelcache.release.v6x-pandia`: FILESET, ARM64e_X1, **Darwin 27.2.0, xnu-13432.52.2~7 / RELEASE_ARM64_T8160**, 304 bundle entries (24 MB compressed, 79 MB as Mach-O).
  The kernel source has to stay 12377 plus the Darwin 27 patches (as for macOS 27.2).
- `DeviceTree.v68ap.im4p` (74 KB), board id 0x0E, chip id 0x8160.
- StaticTrustCache for the root (`141-28898-100.dmg.aea.trustcache`, 94 KB) and the system cryptex (3 KB).
- The AEA key of the system cryptex comes from the first 4 MiB of the member alone (`ipsw fw aea --key`), so the 9 GiB root and the 2.3 GiB cryptex can be
  decrypted without a full download first; the full members still have to be downloaded to be decrypted (12 GiB; free disk needed).

## Next
1. Diff the 304 kexts against the iPad profile's `roots` and against what the macOS 27.2 kernel collection builder (scripts/kc-build.py) already links.
2. Port the ADT: take DeviceTree.v68ap, drop the real-silicon nodes, add our platform nodes (as the macOS ADT generator does).
3. Download root + cryptexes, build the APFS container (iOS volume roles: System, Data, Preboot, xART, Update, Hardware ... differ from macOS).
4. Boot to launchd; then keystore, display, touch.

## First kernel-collection attempt (2026-12-01)
`scripts/kc-build.py ~/w/ios-inputs/kc.macho out/k27/kernel-k27.macho OUT --keep <7 kexts>` reads the iOS kernelcache but stops in
`kc_reloc.Unresolvable: 0xfffffe000b473aa4: no old kernel symbol below`: the kexts' calls into the kernel are retargeted to the new kernel by symbol,
and the iOS RELEASE_ARM64_T8160 kernel (xnu-13432.52.2) is stripped (the macOS vma2 collection the builder was written for is not).
- Needed first: a symbol map for the old kernel. UniXNU's answer is `--fileset-reference` = a symbol-bearing RELEASE build of the same XNU source,
  matched against the stripped kernel (kits/XnuPrelink/emit_prelink.py, `--allow-missing`, unmatched calls go to a reporting stub).
  Ours would need a 13432 source or the 12377 one matched by signature (blacktop/ipsw `kernel` tooling can symbolicate by signatures).
- Also macOS-specific in k27/kc-build27.py and must be redone for iOS: the segment layout (k27/segaddrs.json), the AMFI GOT rebind address
  (`0xfffffe0007b4bbc8`), and the kept-kext list (macOS keeps AppleVirtualPlatform, AppleVPKeyStore, hfs, IOGraphicsFamily, ...; none of those is in the iOS
  collection: it has AppleSEPKeyStore, ApplePMGR, IODARTFamily, AGXG19P, ... for real silicon). The key store in particular needs a stand-in.
- Kext inventory: iOS 304 bundles, macOS vma2 216; 18 of macOS's 25 kept kexts exist in iOS, 7 do not (quarantine, AppleSystemPolicy, hfs, IOBluetoothFamily,
  AppleVPCredentialManager, IOGraphicsFamily, AppleVirtualPlatform/AppleVPKeyStore, driverkit.serial, AppleFSCompressionTypeDataless).
