#!/usr/bin/env bash
set -euo pipefail

UPSTREAM_REPO="confeden/Antigravity"
DEST_APPS="$HOME/Applications"
APP_BUNDLE="$DEST_APPS/AI Unlocker.app"
SHARE_DIR="$HOME/.local/share/agunlocker"
LAUNCH_AGENTS_DIR="$HOME/Library/LaunchAgents"
SCRIPT_DIR="$(CDPATH= cd -- "$(dirname "$0")" && pwd)"

if [ "$(uname -s)" != "Darwin" ]; then
    echo "Error: This installer is intended for macOS (Darwin) only." >&2
    exit 1
fi

if [ "$(id -u)" -eq 0 ]; then
    echo "Error: Please run this script as your normal user (without sudo)." >&2
    exit 1
fi

echo "==> [1/4] Fetching latest AI Unlocker release from github.com/$UPSTREAM_REPO..."
EFFECTIVE_URL=$(curl -fsSILo /dev/null -w '%{url_effective}' "https://github.com/$UPSTREAM_REPO/releases/latest")
TAG="${EFFECTIVE_URL##*/}"
VER="${TAG#[vV]}"

if [ -z "$VER" ]; then
    echo "Error: Could not determine latest release tag from GitHub." >&2
    exit 1
fi

TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT

ALT_VER=$(printf '%s\n' "$VER" | sed -E 's/^([0-9]+\.[0-9]+\.[0-9]+)\.([0-9]+)$/\1_\2/; t; s/_/./')
ASSET_VER=""
for cand in "$VER" "$ALT_VER"; do
    if curl -fsIL "https://github.com/$UPSTREAM_REPO/releases/download/$TAG/AG_${cand}_macos.tar.gz" >/dev/null 2>&1; then
        ASSET_VER="$cand"
        break
    fi
done

if [ -z "$ASSET_VER" ]; then
    echo "Error: Could not find macOS archive in release $TAG." >&2
    exit 1
fi

ARCHIVE_URL="https://github.com/$UPSTREAM_REPO/releases/download/$TAG/AG_${ASSET_VER}_macos.tar.gz"
echo "==> Downloading AG_${ASSET_VER}_macos.tar.gz..."
curl -fsSL "$ARCHIVE_URL" -o "$TMP_DIR/macos.tar.gz"
tar -xzf "$TMP_DIR/macos.tar.gz" -C "$TMP_DIR"
SRC_DIR="$TMP_DIR/AG_${ASSET_VER}_macos"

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
echo "    Installed: $($APP_BUNDLE/Contents/MacOS/ag_unlocker --version | head -n 3 | tr '\n' ' ')"

echo "==> [3/4] Linking Antigravity macOS log path for real-time 400 detection..."
mkdir -p "$HOME/Library/Logs/Antigravity"
mkdir -p "$HOME/Library/Application Support/Antigravity/logs"
ln -sf "$HOME/Library/Logs/Antigravity/language_server.log" \
       "$HOME/Library/Application Support/Antigravity/logs/language_server.log"

echo "==> [4/4] Installing local SNI unblocking proxy (127.0.0.1:53128) & LaunchAgent..."
mkdir -p "$SHARE_DIR" "$LAUNCH_AGENTS_DIR"
if [ -f "$SCRIPT_DIR/sni_proxy.py" ]; then
    install -m 0755 "$SCRIPT_DIR/sni_proxy.py" "$SHARE_DIR/sni_proxy.py"
else
    curl -fsSL "https://raw.githubusercontent.com/liujianbin03/antigravity-macos-helper/main/sni_proxy.py" \
        -o "$SHARE_DIR/sni_proxy.py"
    chmod +x "$SHARE_DIR/sni_proxy.py"
fi

cat << EOF > "$LAUNCH_AGENTS_DIR/com.agunlocker.sniprx.plist"
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.agunlocker.sniprx</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>$SHARE_DIR/sni_proxy.py</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>5</integer>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)/com.agunlocker.sniprx" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$LAUNCH_AGENTS_DIR/com.agunlocker.sniprx.plist"

echo "127.0.0.1:53128" > "$SHARE_DIR/upstream.txt"
python3 -c '
import json, os, time
p = os.path.expanduser("~/.local/share/agunlocker/settings.json")
d = {}
if os.path.exists(p):
    try:
        with open(p, "r") as f:
            d = json.load(f)
    except Exception:
        d = {}
d.setdefault("client_patch", True)
d.setdefault("auto_patch", True)
d.setdefault("dns", True)
d.setdefault("local_proxy", True)
d["own_proxy"] = "127.0.0.1:53128"
d["own_proxy_enabled"] = True
d["own_proxy_at"] = int(time.time())
with open(p, "w") as f:
    json.dump(d, f, indent=2)
'

if launchctl print "gui/$(id -u)/com.agunlocker.proxy" >/dev/null 2>&1; then
    launchctl kickstart -k "gui/$(id -u)/com.agunlocker.proxy" 2>/dev/null || true
fi

/usr/bin/open "$APP_BUNDLE" --args --updated || true

echo ""
echo "✅ Done! In the AI Unlocker window, click «Включить всё» (Enable All) once if this is a fresh install."
echo "   All services (client patch, watchdog, local proxy, and SNI proxy) will then run automatically at login."
