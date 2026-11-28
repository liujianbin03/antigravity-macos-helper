#!/usr/bin/env bash
set -euo pipefail

echo "==> Stopping and removing com.agunlocker.sniprx LaunchAgent..."
launchctl bootout "gui/$(id -u)/com.agunlocker.sniprx" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/com.agunlocker.sniprx.plist"
rm -f "$HOME/.local/share/agunlocker/sni_proxy.py"
rm -f "$HOME/.local/share/agunlocker/upstream.txt"

if [ -f "$HOME/.local/share/agunlocker/settings.json" ]; then
    python3 -c '
import json, os
p = os.path.expanduser("~/.local/share/agunlocker/settings.json")
try:
    with open(p, "r") as f:
        d = json.load(f)
    if d.get("own_proxy") == "127.0.0.1:53128":
        d["own_proxy"] = ""
        d["own_proxy_enabled"] = False
        with open(p, "w") as f:
            json.dump(d, f, indent=2)
except Exception:
    pass
'
fi

if launchctl print "gui/$(id -u)/com.agunlocker.proxy" >/dev/null 2>&1; then
    launchctl kickstart -k "gui/$(id -u)/com.agunlocker.proxy" 2>/dev/null || true
fi

echo "==> Uninstalled SNI proxy helper successfully."
echo "Note: To completely remove AI Unlocker itself, turn off switches in 'AI Unlocker.app' and delete '~/Applications/AI Unlocker.app'."
