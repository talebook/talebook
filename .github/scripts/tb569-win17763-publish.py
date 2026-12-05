"""Publish the tested Windows Server 2019 image and extend the existing version index."""

import hashlib
import json
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path


REPO = "docker.io/talebook/talebook"
VERSION = f"{REPO}:v26.12.04"
WIN_TAG = f"{REPO}:windows-spa-ltsc2019-v26.12.04"
ORIGINAL = "sha256:b6a3d641f8b91c035684dbdeb75b319bb6b2df236592a64a6ec563097ac3bfc4"
MCR = "mcr.microsoft.com/windows"
BASE = "sha256:512cb12f6e6398e97744211416e3b956dd61de837db8ad8e61a8da34b0548d6b"
INDEX = "application/vnd.oci.image.index.v1+json"
MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"


def sha256(payload):
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def check_file(file, digest):
    with file.open("rb") as stream:
        actual = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != digest:
        raise ValueError(f"Checksum mismatch for {file.name}")


def regctl(*args, **kwargs):
    return subprocess.run(["regctl", *args], check=True, **kwargs)


def mcr_manifest():
    req = urllib.request.Request(
        f"https://mcr.microsoft.com/v2/windows/manifests/{BASE}", headers={"Accept": MANIFEST}
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        raw = response.read()
    if sha256(raw) != BASE:
        raise ValueError("Base manifest digest mismatch")
    return json.loads(raw)


def public_manifest(ref):
    token_url = "https://auth.docker.io/token?service=registry.docker.io&scope=repository:talebook/talebook:pull"
    with urllib.request.urlopen(token_url, timeout=30) as response:
        token = json.load(response)["token"]
    url = f"https://registry-1.docker.io/v2/talebook/talebook/manifests/{ref}"
    req = urllib.request.Request(url, headers={"Accept": f"{INDEX}, {MANIFEST}", "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as response:
        return response.read()


def put_blob(file, digest):
    check_file(file, digest)
    with file.open("rb") as stream:
        regctl("blob", "put", REPO, "--digest", digest, stdin=stream)


def have_blob(digest):
    result = subprocess.run(["regctl", "blob", "head", REPO, digest], capture_output=True)
    return result.returncode == 0


def main():
    root = Path(sys.argv[1])
    plan = json.loads((root / "plan.json").read_bytes())
    raw_win = (root / "manifest.win.json").read_bytes()
    win = json.loads(raw_win)
    config = json.loads((root / "config.json").read_bytes())
    if plan["base"] != BASE or sha256(raw_win) != plan["manifest_digest"]:
        raise ValueError("Invalid signed-off native image bundle")
    if win["config"]["digest"] != plan["image_id"] or win["mediaType"] != MANIFEST:
        raise ValueError("Unexpected native image config or manifest type")
    if (config.get("os"), config.get("architecture"), config.get("os.version")) != ("windows", "amd64", "10.0.17763.8276"):
        raise ValueError("Expected the tested 17763 amd64 image")
    base_layers = mcr_manifest()["layers"]
    if win["layers"][:len(base_layers)] != base_layers:
        raise ValueError("The native image does not extend the pinned Microsoft base")
    needed = {win["config"]["digest"], *(layer["digest"] for layer in win["layers"][len(base_layers):])}
    if needed != set(plan["files"].values()):
        raise ValueError("Unexpected list of app blobs")
    for name, digest in plan["files"].items():
        if Path(name).name != name:
            raise ValueError("Unexpected app blob path")
        check_file(root / name, digest)

    raw_original = public_manifest(ORIGINAL)
    if sha256(raw_original) != ORIGINAL:
        raise ValueError("The original GitHub-verified Docker Hub index is missing")
    index = json.loads(raw_original)
    existing = index["manifests"]
    if index["mediaType"] != INDEX or len(existing) != 4:
        raise ValueError("Expected the published four-platform index")
    added = {
        "mediaType": MANIFEST,
        "digest": plan["manifest_digest"],
        "size": len(raw_win),
        "platform": {"os": "windows", "architecture": "amd64", "os.version": "10.0.17763.8276"},
    }
    index["manifests"] = [*existing, added]
    raw_index = json.dumps(index, separators=(",", ":")).encode()
    initial = sha256(public_manifest("v26.12.04"))
    if initial not in {ORIGINAL, sha256(raw_index)}:
        raise ValueError("Version tag changed outside this release job")

    with tempfile.TemporaryDirectory(dir=root) as temp:
        for layer in base_layers:
            digest = layer["digest"]
            if have_blob(digest):
                continue
            base_file = Path(temp) / "microsoft-layer.tgz"
            with base_file.open("wb") as stream:
                regctl("blob", "get", MCR, digest, stdout=stream)
            put_blob(base_file, digest)
            base_file.unlink()
    for name, digest in plan["files"].items():
        if not have_blob(digest):
            put_blob(root / name, digest)
    regctl("manifest", "put", WIN_TAG, "--content-type", MANIFEST, input=raw_win)
    if sha256(public_manifest("windows-spa-ltsc2019-v26.12.04")) != plan["manifest_digest"]:
        raise ValueError("Public 17763 tag did not retain the native manifest")
    if sha256(public_manifest("v26.12.04")) != initial:
        raise ValueError("Version tag changed during blob upload")
    if initial != sha256(raw_index):
        regctl("manifest", "put", VERSION, "--content-type", INDEX, input=raw_index)
    actual = public_manifest("v26.12.04")
    if sha256(actual) != sha256(raw_index) or json.loads(actual)["manifests"] != [*existing, added]:
        raise ValueError("Published index does not retain all four original descriptors")
    print(json.dumps({"index": sha256(actual), "windows_17763_config": plan["image_id"], "descriptors": index["manifests"]}, indent=2))


if __name__ == "__main__":
    main()
