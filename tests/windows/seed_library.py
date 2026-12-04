"""Create the single-book Windows container smoke fixture."""

from pathlib import Path

from calibre.db.legacy import LibraryDatabase
from calibre.ebooks.metadata.book.base import Metadata
from qt.core import QT_VERSION_STR, QApplication


app = QApplication([])
if app.platformName() != "windows":
    raise RuntimeError(f"Expected native Windows Qt, got {app.platformName()}")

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
print(f"Calibre Qt {QT_VERSION_STR} platform={app.platformName()}, sample book created")
