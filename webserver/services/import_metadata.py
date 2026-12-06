"""Metadata and conservative duplicate matching for imported documents."""

import datetime
import io
import logging
import os
import subprocess
import sys
from pathlib import Path

from PIL import Image

from webserver.i18n import _
from webserver.services.media_analysis import MANAGED_DOCUMENT_FORMATS


def render_cli_cover(path, width, height, root=""):
    """Render Calibre's HTML cover fallback without QtWebEngine."""
    source = Path(path).resolve()
    if root and not source.is_relative_to(Path(root).resolve()):
        return None
    try:
        with source.open("rb") as stream:
            html = stream.read(2 * 1024 * 1024 + 1)
        if len(html) > 2 * 1024 * 1024:
            return None
        style = f"<style>@page {{ size: {int(width)}px {int(height)}px; margin: 0 }}</style>"
        # Calibre handles ordinary local raster covers first. Embedded cover markup may
        # contain remote or absolute URLs, so the fallback only accepts embedded assets.
        pdf = subprocess.run(
            ["weasyprint", "--allowed-protocols", "data", "-", "-"],
            input=style.encode("ascii") + html,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
            timeout=15,
        ).stdout
        cover = subprocess.run(
            [
                str(Path(sys.executables_location) / "pdftoppm.exe"),
                "-f",
                "1",
                "-l",
                "1",
                "-singlefile",
                "-scale-to",
                str(max(width, height)),
                "-jpeg",
                "-",
            ],
            input=pdf,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=15,
        ).stdout
    except (OSError, subprocess.SubprocessError) as err:
        logging.warning("Could not render an HTML cover with the Calibre CLI: %s", err)
        return None
    return cover if cover.startswith(b"\xff\xd8") else None


def filename_metadata(path):
    from calibre.ebooks.metadata.book.base import Metadata

    return Metadata(os.path.splitext(os.path.basename(path))[0], [_("佚名")])


def materialize_metadata_cover(mi):
    """Retain cover bytes before Calibre's temporary cover path disappears."""
    if mi.cover_data and mi.cover_data[1]:
        mi.cover = None
        return True
    if not mi.cover:
        return False
    max_bytes = 8 * 1024 * 1024
    try:
        with open(mi.cover, "rb") as cover:
            data = cover.read(max_bytes + 1)
        if not data or len(data) > max_bytes:
            return False
        with Image.open(io.BytesIO(data)) as image:
            fmt = image.format.lower()
            image.verify()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False
    mi.cover_data = (fmt, data)
    mi.cover = None
    return True


def ensure_pdf_cover(path, mi):
    if materialize_metadata_cover(mi):
        return

    # The slim Calibre runtime ships Poppler but has no calibre-parallel worker
    # for its built-in PDF cover extraction.
    try:
        renderer = "pdftoppm"
        if os.name == "nt":
            # Resolve the renderer through Calibre on Windows. The Linux container uses Poppler on PATH.
            from calibre.ebooks.metadata.pdf import get_tools

            _, renderer = get_tools()
        with open(path, "rb") as pdf:
            result = subprocess.run(
                [renderer, "-f", "1", "-l", "1", "-singlefile", "-cropbox", "-scale-to", "1200", "-jpeg", "-"],
                stdin=pdf,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=15,
            )
    except (OSError, subprocess.SubprocessError) as err:
        logging.warning("could not render PDF cover for %s: %s", path, err)
        return
    if result.stdout:
        mi.cover_data = ("jpeg", result.stdout)
        mi.cover = None


def import_book_file(db, mi, path, fmt):
    if fmt == "pdf":
        ensure_pdf_cover(path, mi)
    return db.import_book(mi, [path])


def read_pdf_upload_metadata(path):
    from calibre.ebooks.metadata.meta import get_metadata

    with open(path, "rb") as stream:
        mi = get_metadata(stream, stream_type="pdf", use_libprs_metadata=True)
    ensure_pdf_cover(path, mi)
    return mi


def add_book_format(db, book_id, mi, path, fmt, *, replace=True):
    added = db.add_format(book_id, fmt.upper(), path, True, replace=replace)
    if not added or fmt != "pdf" or not (mi.cover_data and mi.cover_data[1]):
        return added
    cache = db.new_api
    # 仅为没有封面的现有书籍补图。在写锁内检查再写入，保留其他请求刚保存的封面。
    with cache.write_lock:
        if not cache.field_for("cover", book_id):
            db.set_cover(book_id, mi.cover_data[1])
            cache.set_field("timestamp", {book_id: datetime.datetime.now(datetime.timezone.utc)})
    return added


def matching_import_books(mi, fmt, books):
    books = list(books)
    if fmt in MANAGED_DOCUMENT_FORMATS:
        # These files have no trustworthy author metadata. A unique title is
        # sufficient, but multiple editions must never be merged arbitrarily.
        return books if len(books) == 1 else []
    return [book for book in books if set(book.get("authors", [])) == set(mi.authors)]
