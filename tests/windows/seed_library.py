"""Create the single-book Windows container smoke fixture."""

import json
import sys
from importlib.util import find_spec
from pathlib import Path

from calibre import constants
from calibre.db.legacy import LibraryDatabase
from calibre.ebooks.metadata.book.base import Metadata


if getattr(constants, "cli_only", False):
    if find_spec("qt") is not None or find_spec("PyQt6") is not None:
        raise RuntimeError("The Calibre CLI contains Qt bindings")
    manifest = Path(sys.executable).with_name("calibre-cli.json")
    pinned_version = json.loads(manifest.read_bytes())["version"]
    if constants.__version__ != pinned_version:
        raise RuntimeError(f"Expected Calibre CLI {pinned_version}, got {constants.__version__}")
    runtime = f"{pinned_version} Qt-free Windows CLI"
else:
    from qt.core import QT_VERSION_STR, QApplication

    app = QApplication([])
    if app.platformName() != "windows":
        raise RuntimeError(f"Expected native Windows Qt, got {app.platformName()}")
    runtime = f"Qt {QT_VERSION_STR} platform={app.platformName()}"

data = Path("C:/talebook-data")
sample = data / "sample.txt"
sample.write_bytes(b"TB-569 Windows container smoke test.\n")
db = LibraryDatabase(str(data / "library"))
try:
    ids, duplicates = db.new_api.add_books([(Metadata("Windows Container Sample", ["Talebook QA"]), {"TXT": str(sample)})])
    if set(ids) != {1} or duplicates:
        raise RuntimeError("Failed to create the smoke test book")
finally:
    db.close()
print(f"Calibre {runtime}, sample book created")
