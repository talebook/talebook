"""Test image entry point. Production HTTPS transport is replaced with fixture files."""

import shutil
import socket
from pathlib import Path
from urllib.parse import urlsplit

from windows_runtime import NGINX, executor, main, subprocess


def download(url, output, limit, timeout=180):
    parts = urlsplit(url).path.split("/")[-2:]
    folder, asset = parts
    if folder == "app-stable" and asset == "stable-windows-amd64.json":
        path = Path("C:/talebook-upgrade-config") / asset
    elif folder in {"app-" + letter * 40 for letter in "cde"} and asset == "package-windows-amd64.tar.gz":
        path = Path("C:/talebook-upgrade-config") / folder / asset
    else:
        raise ValueError("Unexpected fixture download URL")
    size = path.stat().st_size
    if size > limit:
        raise ValueError("Fixture download exceeds the requested size")
    with path.open("rb") as stream:
        shutil.copyfileobj(stream, output)
    return size


def occupy_frontend_port(args, **kwargs):
    if args[0] == str(NGINX) and "-t" not in args and executor.current_target().name == "e" * 40:
        config = Path(args[-1])
        source = config.read_text(encoding="utf-8")
        if source.count("listen 8080;") != 1:
            raise RuntimeError("Expected one Windows frontend listener.")
        config.write_text(source.replace("listen 8080;", f"listen 127.0.0.1:{occupied.getsockname()[1]};"), encoding="utf-8")
    return spawn(args, **kwargs)


executor.download = download
spawn = subprocess.Popen
with socket.socket() as occupied:
    occupied.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    occupied.bind(("127.0.0.1", 0))
    occupied.listen()
    subprocess.Popen = occupy_frontend_port
    main()
