#!/bin/bash
# Cross-compile DaySetta Configurator.app for macOS arm64 on Linux (llvm + a macOS SDK), ad-hoc signed by the linker.
# Usage: configurator/build.sh [OUT_DIR]   (SDK: $SDK or ~/w/dvm/toolchains/sdks/MacOSX26.1.sdk)
set -euo pipefail
cd "$(dirname "$0")"
SDK=${SDK:-$HOME/w/dvm/toolchains/sdks/MacOSX26.1.sdk}; OUT=${1:-build}
CLANG=${CLANG:-/usr/lib/llvm-21/bin/clang}
APP="$OUT/DaySetta Configurator.app"
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
$CLANG -target arm64-apple-macos13 -isysroot "$SDK" -fobjc-arc -O2 -framework Cocoa -framework WebKit -fuse-ld=lld \
  -Wl,-adhoc_codesign app/main.m -o "$APP/Contents/MacOS/DaySettaConfigurator"
cat > "$APP/Contents/Info.plist" <<'PL'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>org.daysetta.configurator</string>
<key>CFBundleName</key><string>DaySetta Configurator</string>
<key>CFBundleDisplayName</key><string>DaySetta Configurator</string>
<key>CFBundleExecutable</key><string>DaySettaConfigurator</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>CFBundleVersion</key><string>1</string>
<key>LSMinimumSystemVersion</key><string>13.0</string>
<key>NSPrincipalClass</key><string>NSApplication</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/><key>NSAllowsArbitraryLoads</key><true/></dict>
</dict></plist>
PL
echo "built $APP"
