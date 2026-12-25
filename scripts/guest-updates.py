#!/usr/bin/env python3
"""The guest app's build config and update manifest, shared by the Windows and Linux builds.

  guest-updates.py config VERSION UPDATES KEY SRC=DEST...
      The JSON given to `tauri build --config`: the version, the bundled resources, and the
      updater. With UPDATES (the endpoint URL) and KEY (the private key's path, its public key
      at KEY.pub) the updater is on, pointed only at that endpoint and trusting only that key;
      with UPDATES empty it is off and nothing is signed.

  guest-updates.py endpoint DOOR [UPDATES_URL]
      The updater endpoint to write into the config: UPDATES_URL when given, else the door's
      latest.json, else empty. With DOOR empty, the manifest and android commands name files
      under the project's GitHub release app-vVERSION instead of the door's updates folder.

  guest-updates.py manifest VERSION DOOR PLATFORM ARTIFACT OUT
      Copies ARTIFACT and its .sig into OUT and adds PLATFORM (windows-x86_64, linux-x86_64)
      to OUT/latest.json, which Tauri's updater reads. A manifest for another version is
      replaced, so OUT holds one version for every platform built for it.

  guest-updates.py android VERSION DOOR APK OUT [owner]
      Copies the phone app's APK into OUT as Pronis_VERSION.apk and writes OUT/android.json
      ({version, url, size, sha256}), which the phone app reads: it downloads the APK
      itself and installs it only when the size and the SHA-256 match; with `owner` (the VITE_OWNER_TALK build) it is
      Pronis-owner_VERSION.apk and OUT/android-owner.json, so a friend's release never replaces it (Tauri's updater has no Android support, so
      the APK is not signed with the updater key; Android checks its own signature on install).

  guest-updates.py verify PUB MANIFEST PLATFORM ARTIFACT
      Checks the signature MANIFEST holds for PLATFORM against ARTIFACT and the public key file
      PUB, as the installed app's updater will, before the files are published. Needs
      `cryptography` (the texting venv has it; the engine's has it with `security-signing`).
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile


# A build with no door (the public app) updates from the project's GitHub releases.
RELEASES = "https://github.com/pronis/pronis/releases"


def endpoint(door: str, explicit: str = "") -> str:
    """The updater's manifest URL: the explicit one, else the door's, else none (updater off)."""
    if explicit:
        return explicit
    return f"{door}/updates/latest.json?current={{{{current_version}}}}" if door else ""


def asset_base(door: str, version: str) -> str:
    """Where the files a manifest names live: the door's updates folder, or a GitHub release."""
    return f"{door}/updates" if door else f"{RELEASES}/download/app-v{version}"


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


_VERSIONED = re.compile(r"(?P<head>.+?)_(?P<version>\d+(?:\.\d+)+)(?P<tail>.*)")


def prune(out: str, name: str) -> list[str]:
    """Delete OUT's older copies of NAME's file, keeping NAME and the one version before it.

    A copy is a file named like NAME with another version (App_1.0.5_amd64.AppImage beside
    App_1.0.7_amd64.AppImage); a newer one, and every other file, is left alone.
    """
    match = _VERSIONED.fullmatch(name)
    if not match:
        return []
    current = tuple(map(int, match["version"].split(".")))
    older = []
    for other in os.listdir(out):
        m = _VERSIONED.fullmatch(other)
        if m and (m["head"], m["tail"]) == (match["head"], match["tail"]):
            v = tuple(map(int, m["version"].split(".")))
            if v < current and os.path.isfile(os.path.join(out, other)):
                older.append((v, other))
    gone = [other for _, other in sorted(older)[:-1]]  # the newest older one is the way back
    for other in gone:
        os.remove(os.path.join(out, other))
    return gone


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
    current["platforms"][platform] = {"signature": signature, "url": f"{asset_base(door, version)}/{name}"}
    # Written whole then renamed: the door may serve this folder while it is written.
    with tempfile.NamedTemporaryFile("w", dir=out, delete=False, suffix=".tmp") as tmp:
        json.dump(current, tmp, indent=2)
    os.replace(tmp.name, path)
    prune(out, name)
    return current


def android(version: str, door: str, apk: str, out: str, channel: str = "") -> dict:
    if channel not in ("", "owner"):
        raise ValueError(f"unknown channel {channel!r}")
    os.makedirs(out, exist_ok=True)
    suffix = f"-{channel}" if channel else ""
    name = f"Pronis{suffix}_{version}.apk"
    shutil.copyfile(apk, os.path.join(out, name))
    with open(os.path.join(out, name), "rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    entry = {"version": version, "url": f"{asset_base(door, version)}/{name}",
             "size": os.path.getsize(os.path.join(out, name)), "sha256": digest}
    with tempfile.NamedTemporaryFile("w", dir=out, delete=False, suffix=".tmp") as tmp:
        json.dump(entry, tmp, indent=2)
    # the APK is in place before it is named
    os.replace(tmp.name, os.path.join(out, f"android{suffix}.json"))
    prune(out, name)
    return entry


def verify(pub: str, manifest_path: str, platform: str, artifact: str) -> str:
    """Raise if the signature does not hold; return the signature's trusted comment."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    # Both files are base64 of minisign text: a comment line, then the base64 key or signature.
    with open(pub) as f:
        pk = base64.b64decode(base64.b64decode(f.read().strip()).decode().splitlines()[1])
    with open(manifest_path) as f:
        signature = json.load(f)["platforms"][platform]["signature"]
    lines = base64.b64decode(signature).decode().splitlines()
    raw = base64.b64decode(lines[1])
    if pk[:2] != b"Ed" or raw[2:10] != pk[2:10]:
        raise ValueError("signed by another key")
    key = Ed25519PublicKey.from_public_bytes(pk[10:42])
    with open(artifact, "rb") as f:
        data = f.read()
    # "ED" signs the BLAKE2b-512 of the file; the global signature covers sig + trusted comment.
    key.verify(raw[10:74], hashlib.blake2b(data).digest() if raw[:2] == b"ED" else data)
    trusted = lines[2].removeprefix("trusted comment: ")
    key.verify(base64.b64decode(lines[3]), raw[10:74] + trusted.encode())
    return trusted


def _selfcheck_verify(d: str) -> None:
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ImportError:
        print("guest-updates verify not checked: no cryptography here")
        return
    from cryptography.exceptions import InvalidSignature

    def b64(b: bytes) -> str:
        return base64.b64encode(b).decode()

    priv, key_id = Ed25519PrivateKey.generate(), b"12345678"
    pk = priv.public_key().public_bytes_raw()
    with open(d + "/v.pub", "w") as f:
        f.write(b64(f"untrusted comment: k\n{b64(b'Ed' + key_id + pk)}\n".encode()))
    exe = d + "/v.exe"
    with open(exe, "wb") as f:
        f.write(b"MZ-real")
    sig = priv.sign(hashlib.blake2b(b"MZ-real").digest())
    trusted = "timestamp:1\tfile:v.exe"
    text = (f"untrusted comment: s\n{b64(b'ED' + key_id + sig)}\ntrusted comment: {trusted}\n"
            f"{b64(priv.sign(sig + trusted.encode()))}\n")
    with open(d + "/v.json", "w") as f:
        json.dump({"platforms": {"windows-x86_64": {"signature": b64(text.encode())}}}, f)
    assert verify(d + "/v.pub", d + "/v.json", "windows-x86_64", exe) == trusted
    with open(exe, "wb") as f:
        f.write(b"MZ-evil")
    try:
        verify(d + "/v.pub", d + "/v.json", "windows-x86_64", exe)
    except InvalidSignature:
        return
    raise AssertionError("a changed installer passed")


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
        apk = os.path.join(d, "app-universal-debug.apk")
        with open(apk, "wb") as f:
            f.write(b"PK-apk")
        entry = android("1.0.9", "https://door:1", apk, out)
        sha = hashlib.sha256(b"PK-apk").hexdigest()
        assert entry == {"version": "1.0.9", "url": "https://door:1/updates/Pronis_1.0.9.apk",
                         "size": 6, "sha256": sha}, entry
        with open(os.path.join(out, "android.json")) as f:
            assert json.load(f) == entry
        with open(os.path.join(out, "Pronis_1.0.9.apk"), "rb") as f:
            assert f.read() == b"PK-apk"
        assert os.path.exists(os.path.join(out, "latest.json")), "android must leave latest.json alone"
        owner = android("1.0.10", "https://door:1", apk, out, "owner")
        assert owner == {"version": "1.0.10", "url": "https://door:1/updates/Pronis-owner_1.0.10.apk",
                         "size": 6, "sha256": sha}, owner
        with open(os.path.join(out, "android.json")) as f:
            assert json.load(f) == entry, "the owner build must leave the friends' manifest alone"
        with open(os.path.join(out, "android-owner.json")) as f:
            assert json.load(f) == owner
        pub = android("2.0.0", "", apk, out)
        assert pub["url"] == "https://github.com/pronis/pronis/releases/download/app-v2.0.0/Pronis_2.0.0.apk", pub
        gh = manifest("2.0.0", "", "linux-x86_64", exe, out)
        assert gh["platforms"]["linux-x86_64"]["url"] == (
            "https://github.com/pronis/pronis/releases/download/app-v2.0.0/App_1.0.6_x64-setup.exe"), gh
        assert endpoint("https://door:1") == "https://door:1/updates/latest.json?current={{current_version}}"
        assert endpoint("https://door:1", "https://x/latest.json") == "https://x/latest.json"
        assert endpoint("") == "" and endpoint("", "https://x/l.json") == "https://x/l.json"
        for name in ("Pronis_1.0.8.apk", "Pronis_1.0.7.apk", "Pronis_1.0.10.apk", "Pronis_1.0.99.apk",
                     "Pronis-owner_1.0.2.apk", "HAI-OS_1.0.1.apk", "App_1.0.4_x64-setup.exe",
                     "App_1.0.5_x64-setup.exe"):
            with open(os.path.join(out, name), "wb") as f:
                f.write(b"old")
        os.remove(os.path.join(out, "Pronis_1.0.9.apk"))  # 1.0.8 is then the way back
        android("1.0.11", "https://door:1", apk, out)
        left = set(os.listdir(out))
        assert {"Pronis_1.0.11.apk", "Pronis_1.0.10.apk", "Pronis_1.0.99.apk"} <= left, left
        assert not {"Pronis_1.0.8.apk", "Pronis_1.0.7.apk"} & left, "older copies must go"
        assert {"Pronis-owner_1.0.2.apk", "HAI-OS_1.0.1.apk", "android-owner.json"} <= left, "other files stay"
        manifest("2.0.0", "", "windows-x86_64", exe, out)
        left = set(os.listdir(out))
        assert "App_1.0.5_x64-setup.exe" in left and "App_1.0.4_x64-setup.exe" not in left, left
        assert prune(out, "latest.json") == []
        _selfcheck_verify(d)
    print("guest-updates selfcheck ok")


if __name__ == "__main__":
    cmd, *args = sys.argv[1:] or ["selfcheck"]
    if cmd == "config":
        print(config(args[0], args[1], args[2], args[3:]))
    elif cmd == "endpoint":
        print(endpoint(*args))
    elif cmd == "manifest":
        manifest(*args)
    elif cmd == "android":
        android(*args)
    elif cmd == "verify":
        print("OK", verify(*args))
    elif cmd == "selfcheck":
        _selfcheck()
    else:
        sys.exit(__doc__)
