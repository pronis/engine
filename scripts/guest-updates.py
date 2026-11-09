#!/usr/bin/env python3
"""The guest app's build config and update manifest, shared by the Windows and Linux builds.

  guest-updates.py config VERSION UPDATES KEY SRC=DEST...
      The JSON given to `tauri build --config`: the version, the bundled resources, and the
      updater. With UPDATES (the endpoint URL) and KEY (the private key's path, its public key
      at KEY.pub) the updater is on, pointed only at that endpoint and trusting only that key;
      with UPDATES empty it is off and nothing is signed.

  guest-updates.py manifest VERSION DOOR PLATFORM ARTIFACT OUT
      Copies ARTIFACT and its .sig into OUT and adds PLATFORM (windows-x86_64, linux-x86_64)
      to OUT/latest.json, which Tauri's updater reads. A manifest for another version is
      replaced, so OUT holds one version for every platform built for it.
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import sys
import tempfile


def config(version: str, updates: str, key: str, resources: list[str]) -> str:
    updater: dict = {"active": False}
    if updates:
        with open(key + ".pub") as pub:
            updater = {"active": True, "endpoints": [updates], "pubkey": pub.read().strip(),
                       "windows": {"installMode": "passive"}}  # fmt: skip
    return json.dumps({
        "version": version,
        "bundle": {"createUpdaterArtifacts": bool(updates),
                   "resources": dict(r.split("=", 1) for r in resources)},
        "plugins": {"updater": updater},
    })  # fmt: skip


def manifest(version: str, door: str, platform: str, artifact: str, out: str) -> dict:
    os.makedirs(out, exist_ok=True)
    name = os.path.basename(artifact)
    with open(artifact + ".sig") as sig:
        signature = sig.read().strip()
    shutil.copyfile(artifact, os.path.join(out, name))
    path = os.path.join(out, "latest.json")
    try:
        with open(path) as f:
            current = json.load(f)
    except FileNotFoundError:
        current = {}
    if current.get("version") != version:
        current = {"version": version, "platforms": {}}
    current["pub_date"] = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    current["platforms"][platform] = {"signature": signature, "url": f"{door}/updates/{name}"}
    # Written whole then renamed: the door may serve this folder while it is written.
    with tempfile.NamedTemporaryFile("w", dir=out, delete=False, suffix=".tmp") as tmp:
        json.dump(current, tmp, indent=2)
    os.replace(tmp.name, path)
    return current


def _selfcheck() -> None:
    with tempfile.TemporaryDirectory() as d:
        exe, out = os.path.join(d, "App_1.0.6_x64-setup.exe"), os.path.join(d, "out")
        for p, text in ((exe, "MZ"), (exe + ".sig", "sig-w\n")):
            with open(p, "w") as f:
                f.write(text)
        manifest("1.0.6", "https://door:1", "windows-x86_64", exe, out)
        both = manifest("1.0.6", "https://door:1", "linux-x86_64", exe, out)
        assert set(both["platforms"]) == {"windows-x86_64", "linux-x86_64"}, both
        assert both["platforms"]["windows-x86_64"] == {
            "signature": "sig-w", "url": "https://door:1/updates/App_1.0.6_x64-setup.exe"}
        newer = manifest("1.0.7", "https://door:1", "linux-x86_64", exe, out)
        assert set(newer["platforms"]) == {"linux-x86_64"}, newer
        with open(d + "/k.pub", "w") as f:
            f.write("PUB\n")
        on = json.loads(config("1.0.6", "https://door:1/updates/latest.json", d + "/k", ["a=b"]))
        assert on["plugins"]["updater"]["pubkey"] == "PUB" and on["bundle"]["createUpdaterArtifacts"]
        assert on["bundle"]["resources"] == {"a": "b"}
        off = json.loads(config("1.0.6", "", "", ["a=b"]))
        assert off["plugins"]["updater"] == {"active": False}
        assert not off["bundle"]["createUpdaterArtifacts"]
    print("guest-updates selfcheck ok")


if __name__ == "__main__":
    cmd, *args = sys.argv[1:] or ["selfcheck"]
    if cmd == "config":
        print(config(args[0], args[1], args[2], args[3:]))
    elif cmd == "manifest":
        manifest(*args)
    elif cmd == "selfcheck":
        _selfcheck()
    else:
        sys.exit(__doc__)
