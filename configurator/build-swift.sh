#!/bin/bash
# Build the native (SwiftUI) Configurator on a Mac (Xcode command line tools): configurator/build-swift.sh [OUT_DIR]
# (CI: .github/workflows/configurator.yml on a macOS runner; there is no Swift toolchain for macOS targets on Linux.)
set -euo pipefail
cd "$(dirname "$0")"
OUT=${1:-build}; APP="$OUT/DaySetta Configurator.app"
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS"
swiftc -parse-as-library -O -target arm64-apple-macos14 -o "$APP/Contents/MacOS/DaySettaConfigurator" swift/*.swift
cp Info.plist "$APP/Contents/Info.plist"
codesign --force --sign - "$APP" 2>/dev/null || true
echo "built $APP"
