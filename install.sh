#!/usr/bin/env bash
set -euo pipefail

UPSTREAM_REPO="confeden/Antigravity"
DEST_APPS="$HOME/Applications"
APP_BUNDLE="$DEST_APPS/AI Unlocker.app"
SHARE_DIR="$HOME/.local/share/agunlocker"
LAUNCH_AGENTS_DIR="$HOME/Library/LaunchAgents"
HELPER_RAW="https://raw.githubusercontent.com/liujianbin03/antigravity-macos-helper/main"
SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ]; then
    SCRIPT_DIR="$(CDPATH= cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

if [ "$(uname -s)" != "Darwin" ]; then
    echo "Error: This installer is intended for macOS (Darwin) only." >&2
    exit 1
fi

if [ "$(id -u)" -eq 0 ]; then
    echo "Error: Please run this script as your normal user (without sudo)." >&2
    exit 1
fi

# The strict route settings and the complete built-in DNS provider list were
# verified against this release; review both before changing the version.
VER="2.36.0.1"
ARCHIVE_URL="https://github.com/$UPSTREAM_REPO/releases/download/v$VER/AG_${VER}_macos.tar.gz"
echo "==> [1/4] Fetching AI Unlocker v$VER..."
TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT
curl -fsSL "$ARCHIVE_URL" -o "$TMP_DIR/macos.tar.gz"
tar -xzf "$TMP_DIR/macos.tar.gz" -C "$TMP_DIR"
SRC_DIR="$TMP_DIR/AG_${VER}_macos"

for name in sni_proxy.py proxy_settings.py; do
    if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/sni_proxy.py" ] && [ -f "$SCRIPT_DIR/proxy_settings.py" ]; then
        cp "$SCRIPT_DIR/$name" "$TMP_DIR/$name"
    else
        curl -fsSL "$HELPER_RAW/$name" -o "$TMP_DIR/$name"
    fi
done

echo "==> [2/4] Signing and installing AI Unlocker.app into $DEST_APPS..."
mkdir -p "$DEST_APPS"
STAGE=$(mktemp -d "$DEST_APPS/.ai-unlocker.XXXXXX")
trap 'rm -rf "$TMP_DIR" "$STAGE"' EXIT

NEW_APP="$STAGE/AI Unlocker.app"
mkdir -p "$NEW_APP/Contents/MacOS"
install -m 0755 "$SRC_DIR/ag_unlocker" "$NEW_APP/Contents/MacOS/ag_unlocker"
install -m 0644 "$SRC_DIR/Info.plist" "$NEW_APP/Contents/Info.plist"

# Fix macOS Sequoia / Tahoe bundle resource seal error before verification
/usr/bin/codesign --force --deep --sign - "$NEW_APP"
/usr/bin/codesign --verify "$NEW_APP/Contents/MacOS/ag_unlocker"
/usr/bin/xattr -dr com.apple.quarantine "$NEW_APP" 2>/dev/null || true

"$NEW_APP/Contents/MacOS/ag_unlocker" --install-macos-bundle
echo "    Installed: $("$APP_BUNDLE/Contents/MacOS/ag_unlocker" --version | head -n 3 | tr '\n' ' ')"

echo "==> [3/4] Linking Antigravity macOS log path for real-time 400 detection..."
mkdir -p "$HOME/Library/Logs/Antigravity"
mkdir -p "$HOME/Library/Application Support/Antigravity/logs"
ln -sf "$HOME/Library/Logs/Antigravity/language_server.log" \
       "$HOME/Library/Application Support/Antigravity/logs/language_server.log"

echo "==> [4/4] Installing local SNI unblocking proxy (127.0.0.1:53128) & LaunchAgent..."
mkdir -p "$SHARE_DIR" "$LAUNCH_AGENTS_DIR"
install -m 0755 "$TMP_DIR/sni_proxy.py" "$SHARE_DIR/sni_proxy.py"
install -m 0644 "$TMP_DIR/proxy_settings.py" "$SHARE_DIR/proxy_settings.py"

/usr/bin/python3 - "$TMP_DIR/com.agunlocker.sniprx.plist" "$SHARE_DIR" <<'PYPLIST'
import plistlib
import sys
from pathlib import Path

plist, share = map(Path, sys.argv[1:])
with plist.open("wb") as output:
    plistlib.dump({
        "Label": "com.agunlocker.sniprx",
        "ProgramArguments": [
            "/usr/bin/python3", str(share / "sni_proxy.py"),
            "--port", "53128", "--log-file", str(share / "sni_proxy.log"),
        ],
        "EnvironmentVariables": {"AG_SNI_PROXY_HOST": "127.0.0.1", "AG_SNI_PROXY_PORT": "53128"},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 5,
    }, output)
PYPLIST
install -m 0644 "$TMP_DIR/com.agunlocker.sniprx.plist" "$LAUNCH_AGENTS_DIR/com.agunlocker.sniprx.plist"

launchctl bootout "gui/$(id -u)/com.agunlocker.sniprx" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$LAUNCH_AGENTS_DIR/com.agunlocker.sniprx.plist"

/usr/bin/python3 "$SHARE_DIR/proxy_settings.py" install "$SHARE_DIR"

if launchctl print "gui/$(id -u)/com.agunlocker.proxy" >/dev/null 2>&1; then
    launchctl kickstart -k "gui/$(id -u)/com.agunlocker.proxy"
fi

/usr/bin/open "$APP_BUNDLE" --args --updated || true

echo ""
echo "✅ Done! In the AI Unlocker window, click «Включить всё» (Enable All) once if this is a fresh install."
echo "   All services (client patch, watchdog, local proxy, and SNI proxy) will then run automatically at login."
