"""Test image entry point. Production HTTPS transport is replaced with fixture files."""

import shutil
from pathlib import Path
from urllib.parse import urlsplit

from windows_runtime import executor, main


def download(url, output, limit, timeout=180):
    parts = urlsplit(url).path.split("/")[-2:]
    folder, asset = parts
    if folder == "app-stable" and asset == "stable-windows-amd64.json":
        path = Path("C:/talebook-upgrade-config") / asset
    elif folder in {"app-" + "c" * 40, "app-" + "d" * 40} and asset == "package-windows-amd64.tar.gz":
        path = Path("C:/talebook-upgrade-config") / folder / asset
    else:
        raise ValueError("Unexpected fixture download URL")
    size = path.stat().st_size
    if size > limit:
        raise ValueError("Fixture download exceeds the requested size")
    with path.open("rb") as stream:
        shutil.copyfileobj(stream, output)
    return size


executor.download = download
main()
