"""Generate an image attestation from the actually installed runtime, never a version guess."""

import hashlib
import importlib.metadata
import json
import platform
import subprocess
import sys
from pathlib import Path

from protocol import atomic_json, digest, stamp_frontend


def database_fingerprint(root):
    return hashlib.sha256(
        b"".join(
            (root / p).read_bytes()
            for p in (
                "webserver/models.py",
                "webserver/migrate_db.py",
            )
        )
    ).hexdigest()


def voicebook_fingerprint(package):
    """Hash installed sources and assets even if the package version did not change."""
    files = {
        p.relative_to(package).as_posix(): digest(p)
        for p in sorted(package.rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo")
    }
    if "__init__.py" not in files:
        raise ValueError("Missing installed Voicebook package")
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def main():
    import book2audio

    root, output, arch, version, sequence, commit = sys.argv[1:]
    root = Path(root)
    runtime = {
        "protocol": 1,
        "voicebook": voicebook_fingerprint(Path(book2audio.__file__).parent),
        "python": sys.version,
        "machine": platform.machine(),
        "packages": sorted((d.metadata["Name"], d.version) for d in importlib.metadata.distributions()),
        "system": subprocess.check_output(["dpkg-query", "-W", "-f=${Package}=${Version}\\n"]).decode(),
        "calibre_bootstrap": digest("/usr/lib/calibre/sitecustomize.py"),
        "calibre": subprocess.check_output(["calibredb", "--version"]).decode(),
        "loader": {str(p.name): digest(p) for p in sorted(Path(__file__).parent.glob("*.py"))},
        "layout": {
            p: digest(root / p)
            for p in (
                "Dockerfile",
                "requirements.txt",
                "docker/start.sh",
                "docker/prepare-nginx-permissions.sh",
                "docker/prepare-nginx-capability.sh",
                "docker/nginx.sh",
                "conf/supervisor/talebook.conf",
                "conf/nginx/talebook.conf",
                "webserver/self_check.py",
            )
        },
    }
    atomic_json(
        output,
        {
            "runtime": hashlib.sha256(json.dumps(runtime, sort_keys=True).encode()).hexdigest(),
            "database": database_fingerprint(root),
            "arch": arch,
            "mode": "spa",
            "version": version,
            "sequence": int(sequence),
            "commit": commit,
        },
    )
    frontend = Path("/var/www/talebook/app/dist")
    if (frontend / "index.html").exists():
        stamp_frontend(frontend, version)


if __name__ == "__main__":
    main()
