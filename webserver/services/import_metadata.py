"""Metadata and conservative duplicate matching for imported documents."""

import logging
import os
import subprocess

from webserver.i18n import _
from webserver.services.media_analysis import MANAGED_DOCUMENT_FORMATS


def filename_metadata(path):
    from calibre.ebooks.metadata.book.base import Metadata

    return Metadata(os.path.splitext(os.path.basename(path))[0], [_("佚名")])


def _ensure_pdf_cover(path, mi):
    if (mi.cover_data and mi.cover_data[1]) or mi.cover:
        return

    # The slim Calibre runtime ships Poppler but has no calibre-parallel worker
    # for its built-in PDF cover extraction.
    try:
        with open(path, "rb") as pdf:
            result = subprocess.run(
                ["pdftoppm", "-f", "1", "-l", "1", "-singlefile", "-cropbox", "-scale-to", "1200", "-jpeg", "-"],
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


def import_book_file(db, mi, path, fmt):
    if fmt == "pdf":
        _ensure_pdf_cover(path, mi)
    return db.import_book(mi, [path])


def matching_import_books(mi, fmt, books):
    books = list(books)
    if fmt in MANAGED_DOCUMENT_FORMATS:
        # These files have no trustworthy author metadata. A unique title is
        # sufficient, but multiple editions must never be merged arbitrarily.
        return books if len(books) == 1 else []
    return [book for book in books if set(book.get("authors", [])) == set(mi.authors)]
