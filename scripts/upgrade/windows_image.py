"""Stamp a staged Windows SPA image with the exact packaged runtime inputs."""

import hashlib
import json
import re
import sys
from pathlib import Path


def main():
    repo, context, base_id, calibre, nginx, version, sequence, commit = sys.argv[1:]
    repo, context = Path(repo), Path(context)
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(context / "dependencies")]
    from fingerprint import database_fingerprint, voicebook_fingerprint
    from protocol import atomic_json, canonical, digest, stamp_frontend

    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", version) or not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("A valid version and full commit SHA are required.")
    sequence = int(sequence)
    if sequence <= 0:
        raise ValueError("A positive release sequence is required.")
    # These image-owned inputs pin each package to the exact runtime it was built for.
    inputs = [
        "docker/windows/requirements.lock",
        "docker/windows/Dockerfile",
        "docker/windows/build.ps1",
        "docker/windows/start.ps1",
        "docker/windows/start.py",
        "docker/windows/voicebook.py",
        "docker/windows/start-upgrade.ps1",
        "docker/windows/nginx.conf",
        "docker/windows/AppService.cs",
        "scripts/upgrade/executor.py",
        "scripts/upgrade/protocol.py",
        "scripts/upgrade/windows_runtime.py",
        "scripts/upgrade/check_database.py",
    ]
    runtime = {
        "base": base_id,
        "calibre_msi": calibre,
        "nginx_zip": nginx,
        "voicebook": voicebook_fingerprint(context / "dependencies/book2audio"),
        "files": {name: digest(repo / name) for name in inputs},
    }
    cli_lock = context / "calibre/calibre-cli.json"
    if cli_lock.is_file():
        # Include the renderer and CLI provenance in compatibility checks for signed SPA updates.
        runtime["calibre_cli"] = json.loads(cli_lock.read_bytes())
        stage_script = "docker/windows/stage-calibre-cli.ps1"
        runtime["files"][stage_script] = digest(repo / stage_script)
        del runtime["calibre_msi"]
    image = {
        "arch": "windows-amd64",
        "mode": "spa",
        "version": version,
        "sequence": sequence,
        "commit": commit,
        "database": database_fingerprint(context),
        "runtime": hashlib.sha256(canonical(runtime)).hexdigest(),
    }
    atomic_json(context / "upgrade/image.json", image)
    (context / "webserver/version.py").write_text(f"VERSION = {version!r}\nARCH = 'windows-amd64'\n", encoding="utf-8")
    stamp_frontend(context / "frontend/public", version)
    print(json.dumps(image, sort_keys=True))


if __name__ == "__main__":
    main()
