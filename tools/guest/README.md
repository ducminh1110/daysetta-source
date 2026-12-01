Guest-side (macOS) helpers, installed into the Data volume of the hosted system:

- `xnu-warmcache.sh` + `org.xnulinux.warmcache.plist` (LaunchAgent) + `wk-warm.html`: build the shared Metal shader cache for Safari
  and Chrome once per fingerprint (CPU count, bundle mtime, macOS build). Install: `/usr/local/bin/xnu-warmcache.sh`,
  `/usr/local/share/xnulinux/wk-warm.html`, `/Library/LaunchAgents/org.xnulinux.warmcache.plist`. Flag: `~/Library/Application Support/xnulinux/warm.<fingerprint>`.
- `org.xnulinux.metalcache.plist`: sets XNU_CPU_METAL_CACHE_DIR, MESA_SHADER_CACHE_MAX_SIZE, LP_NUM_THREADS = min(ncpu, 4).
- `chrome-wrapper.sh`: Chrome launcher flags (`--disable-gpu-sandbox --use-mock-keychain`).
- `launchbench.sh`: app launch timing.
Login window restore is off: `defaults -currentHost write com.apple.loginwindow TALLogoutSavesState -bool false` and `LoginwindowLaunchesRelaunchApps -bool false`.
