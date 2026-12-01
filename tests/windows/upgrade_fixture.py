"""Create disposable signed releases. Never use the keys outside the test."""

import base64
import json
import shutil
import sys
from pathlib import Path


def prepare(source, fixture):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/upgrade"))
    from package import build

    image = json.loads((source / "image.json").read_bytes())
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    fixture.mkdir(exist_ok=True)
    (fixture / "config.json").write_text(json.dumps({"keys": {"fixture": public}}), encoding="utf-8")
    application = fixture.parent / "application"
    shutil.copytree(source, application)
    server = application / "server.py"
    original = server.read_bytes()
    try:
        candidates = ("fixture-windows-good", "fixture-windows-fail", "fixture-windows-nginx-fail")
        for offset, (letter, version) in enumerate(zip("cde", candidates, strict=True), 1):
            commit = letter * 40
            if letter == "d":
                # This signed candidate intentionally fails to start its backend.
                server.write_text('raise SystemExit("Windows upgrade rollback fixture")\n', encoding="utf-8")
            else:
                server.write_bytes(original)
            candidate = dict(image, sequence=image["sequence"] + offset, commit=commit, version=version)
            build(application, candidate, fixture / f"app-{commit}", "fixture", pem, "Disposable Windows upgrade fixture")
    finally:
        shutil.rmtree(application)
    advance(fixture, "c")


def advance(fixture, commit):
    contents = (fixture / f"app-{commit * 40}/stable-windows-amd64.json").read_bytes()
    temporary = fixture / "stable.tmp"
    temporary.write_bytes(contents)
    temporary.replace(fixture / "stable-windows-amd64.json")


if __name__ == "__main__":
    fixture = Path(sys.argv[2])
    if sys.argv[1] == "prepare":
        prepare(Path(sys.argv[3]), fixture)
    else:
        advance(fixture, sys.argv[3])
