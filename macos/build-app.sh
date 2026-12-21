#!/bin/sh
# Build Workboard.app from the Swift package and install it.
# Usage: macos/build-app.sh <python> [destination folder, default ~/Applications]
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
PACKAGE="$ROOT/macos/WorkboardBar"
PYTHON="$1"
DEST="${2:-$HOME/Applications}"
APP="$DEST/Workboard.app"

swift build -c release --package-path "$PACKAGE"

mkdir -p "$DEST"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS"
cp "$PACKAGE/.build/release/WorkboardBar" "$APP/Contents/MacOS/Workboard"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key><string>Workboard</string>
    <key>CFBundleIdentifier</key><string>local.workboard.bar</string>
    <key>CFBundleName</key><string>Workboard</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>0.2.0</string>
    <key>CFBundleVersion</key><string>2</string>
    <key>LSMinimumSystemVersion</key><string>14.0</string>
    <key>LSUIElement</key><true/>
    <key>NSAppleEventsUsageDescription</key><string>Workboard asks Ghostty which tabs are open so it can take you to a session.</string>
    <key>WBPython</key><string>$PYTHON</string>
    <key>WBScript</key><string>$ROOT/bin/wb</string>
</dict>
</plist>
PLIST

codesign --force --sign - "$APP" >/dev/null 2>&1
echo "$APP"
