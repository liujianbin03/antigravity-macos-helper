#!/usr/bin/env python3
"""Install or remove the route settings managed by the macOS helper."""

import argparse
import fcntl
import json
import os
from pathlib import Path
import tempfile
import time


ENDPOINT = "127.0.0.1:53128"
PROVIDERS = ("dns-ai.ru", "свой DNS")
FIXED = {
    "debug_route": "own",
    "vpn_detect": False,
    "local_proxy": True,
    "own_proxy": ENDPOINT,
    "own_proxy_enabled": True,
}
DEFAULT_ON = ("client_patch", "auto_patch", "dns")
OWN_FIELDS = ("own_proxy", "own_proxy_enabled", "own_proxy_at")


def read_object(path):
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def write_file(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        tmp = Path(output.name)
        try:
            output.write(content)
            output.flush()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def write_object(path, data):
    write_file(path, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode())


def providers(settings):
    values = settings.get("disabled_providers", [])
    if not isinstance(values, list) or not all(isinstance(n, str) for n in values):
        raise ValueError("disabled_providers must be a list of strings")
    return values


def capture(settings, settings_existed, upstream):
    managed = (*FIXED, *DEFAULT_ON, "own_proxy_at", "disabled_providers")
    before = {k: settings[k] for k in managed if k in settings}
    # Earlier helper versions left no snapshot. Never restore our removed
    # listener as the upstream, even when migrating an old installation.
    if before.get("own_proxy") == ENDPOINT:
        before["own_proxy"] = ""
        before["own_proxy_enabled"] = False
        before.pop("own_proxy_at", None)
        if before.get("debug_route") == "own":
            before.pop("debug_route")
    if upstream is not None and upstream.strip() == ENDPOINT:
        upstream = None
    return {
        "before": before,
        "settings_existed": settings_existed,
        "upstream": upstream,
        "installed_at": int(time.time()),
    }


def installed_fields(state):
    return {**FIXED, "own_proxy_at": state["installed_at"]}


def configure(directory, action):
    settings_file = directory / "settings.json"
    upstream_file = directory / "upstream.txt"
    snapshot = directory / "strict-proxy-state.json"
    settings = read_object(settings_file) if settings_file.exists() else {}
    upstream = upstream_file.read_bytes().decode() if upstream_file.exists() else None
    exists = snapshot.exists()
    if exists:
        state = read_object(snapshot)
    else:
        state = capture(settings, settings_file.exists(), upstream)
    before = state["before"]
    applied = installed_fields(state)

    if action == "install":
        disabled = providers(settings)
        if not exists:
            # Persist the original state before either live file changes.
            write_object(snapshot, state)
        settings.update(applied)
        for name in DEFAULT_ON:
            settings.setdefault(name, True)
        settings["disabled_providers"] = disabled + [p for p in PROVIDERS if p not in disabled]
        write_object(settings_file, settings)
        write_file(upstream_file, (ENDPOINT + "\n").encode())
        return

    if not exists and settings.get("own_proxy") != ENDPOINT and (
        upstream is None or upstream.strip() != ENDPOINT
    ):
        return

    own_changed = settings.get("own_proxy") != ENDPOINT
    if exists:
        applied.update({k: True for k in DEFAULT_ON if k not in before})
        if "disabled_providers" in settings:
            added = set(PROVIDERS) - set(providers(before))
            remaining = [n for n in providers(settings) if n not in added]
            if remaining or "disabled_providers" in before:
                settings["disabled_providers"] = remaining
            else:
                settings.pop("disabled_providers")
    else:
        # Only the local endpoint (and a route pinned to it) is known to be
        # helper-owned without a snapshot from a previous install.
        applied = {k: settings[k] for k in OWN_FIELDS if k in settings}
        if not own_changed and settings.get("debug_route") == "own":
            applied["debug_route"] = "own"

    for name, installed in applied.items():
        if name not in settings or settings[name] != installed:
            continue
        if own_changed and name in OWN_FIELDS:
            continue
        if name in before:
            settings[name] = before[name]
        else:
            settings.pop(name)

    if settings or state["settings_existed"]:
        write_object(settings_file, settings)
    else:
        settings_file.unlink(missing_ok=True)
    if upstream is not None and upstream.strip() == ENDPOINT:
        previous = state["upstream"]
        if previous is None:
            upstream_file.unlink(missing_ok=True)
        else:
            write_file(upstream_file, previous.encode())
    snapshot.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "uninstall"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.action == "uninstall" and not args.directory.exists():
        return
    args.directory.mkdir(parents=True, exist_ok=True)
    # All helper invocations serialize updates to the two shared config files.
    lock = os.open(str(args.directory), os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        configure(args.directory, args.action)
    finally:
        os.close(lock)


if __name__ == "__main__":
    main()
