#!/usr/bin/env bash
set -euo pipefail

SHARE_DIR="$HOME/.local/share/agunlocker"
manager="$SHARE_DIR/proxy_settings.py"
if [ ! -f "$manager" ]; then
    # Older releases did not install a configuration manager.
    if [ -n "${BASH_SOURCE[0]:-}" ]; then
        script_dir="$(CDPATH= cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
        manager="$script_dir/proxy_settings.py"
    fi
    if [ ! -f "$manager" ]; then
        manager=$(mktemp)
        trap 'rm -f "$manager"' EXIT
        curl -fsSL https://raw.githubusercontent.com/liujianbin03/antigravity-macos-helper/main/proxy_settings.py -o "$manager"
    fi
fi

echo "==> Restoring the previous proxy settings..."
/usr/bin/python3 "$manager" uninstall "$SHARE_DIR"

echo "==> Stopping and removing com.agunlocker.sniprx LaunchAgent..."
launchctl bootout "gui/$(id -u)/com.agunlocker.sniprx" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/com.agunlocker.sniprx.plist"
rm -f "$SHARE_DIR/sni_proxy.py" "$SHARE_DIR/proxy_settings.py"

if launchctl print "gui/$(id -u)/com.agunlocker.proxy" >/dev/null 2>&1; then
    launchctl kickstart -k "gui/$(id -u)/com.agunlocker.proxy"
fi

echo "==> Uninstalled SNI proxy helper successfully."
echo "Note: To completely remove AI Unlocker itself, turn off switches in 'AI Unlocker.app' and delete '~/Applications/AI Unlocker.app'."
