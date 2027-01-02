#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Read-only storage attribution and duplicate-file hints for the library."""

import hashlib
import os

from webserver import loader
from webserver.base.trash_manager import TrashManager


CONF = loader.get_settings()
HASH_CHUNK_SIZE = 1024 * 1024
MAX_DUP_CANDIDATE_FILES = 200
MAX_DUPLICATE_GROUPS = 50


def _library_path(cache, library_path=None):
    if library_path:
        return os.path.realpath(str(library_path))
    backend = getattr(cache, "backend", None)
    candidate = getattr(backend, "library_path", None) if backend is not None else None
    if not candidate:
        candidate = CONF.get("with_library")
    return os.path.realpath(str(candidate)) if candidate else None


def _format_path(cache, book_id, fmt):
    try:
        return cache.format_abspath(book_id, fmt) or None
    except Exception:
        return None


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while True:
            chunk = stream.read(HASH_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _file_size(path):
    try:
        return os.path.getsize(path) if path and os.path.isfile(path) else 0
    except OSError:
        return 0


def _duplicate_hints(entries):
    by_size = {}
    for entry in entries:
        if entry["size"] > 0:
            by_size.setdefault(entry["size"], []).append(entry)
    candidates = []
    for size in sorted(by_size, reverse=True):
        group = by_size[size]
        if len(group) > 1:
            candidates.extend(sorted(group, key=lambda item: (item["book_id"], item["format"])))
    truncated = len(candidates) > MAX_DUP_CANDIDATE_FILES
    candidates = candidates[:MAX_DUP_CANDIDATE_FILES]
    by_hash = {}
    for entry in candidates:
        try:
            digest = _sha256(entry["path"])
        except OSError:
            continue
        by_hash.setdefault((entry["size"], digest), []).append(entry)
    groups = []
    wasted = 0
    for (size, digest), items in by_hash.items():
        if len(items) < 2:
            continue
        wasted += size * (len(items) - 1)
        groups.append(
            {
                "size": size,
                "sha256": digest,
                "count": len(items),
                "wasted_bytes": size * (len(items) - 1),
                "files": [
                    {
                        "book_id": item["book_id"],
                        "title": item["title"],
                        "format": item["format"],
                    }
                    for item in items
                ],
            }
        )
    groups.sort(key=lambda item: (item["wasted_bytes"], item["size"]), reverse=True)
    return groups[:MAX_DUPLICATE_GROUPS], wasted, truncated


def summarize(cache, library_path=None, top=10, include_duplicates=True, trash_sizes=None, trash_books=None):
    """Aggregate format sizes, largest books/files, duplicate hints and reclaimable trash."""
    try:
        top = max(1, min(int(top), 50))
    except (TypeError, ValueError):
        top = 10
    library = _library_path(cache, library_path)
    total_bytes = 0
    files_count = 0
    missing_files = 0
    formats = {}
    book_totals = []
    file_entries = []
    for raw_book_id in sorted(int(item) for item in cache.all_book_ids()):
        book_id = int(raw_book_id)
        title = cache.field_for("title", book_id) or ""
        authors = list(cache.field_for("authors", book_id) or ())
        book_formats = sorted({str(fmt).upper() for fmt in (cache.field_for("formats", book_id) or ())})
        book_bytes = 0
        present_formats = []
        for fmt in book_formats:
            path = _format_path(cache, book_id, fmt)
            size = _file_size(path)
            if not path or not os.path.isfile(path):
                missing_files += 1
                continue
            files_count += 1
            total_bytes += size
            book_bytes += size
            present_formats.append(fmt)
            bucket = formats.setdefault(fmt, {"count": 0, "bytes": 0})
            bucket["count"] += 1
            bucket["bytes"] += size
            file_entries.append(
                {
                    "book_id": book_id,
                    "title": title,
                    "format": fmt,
                    "size": size,
                    "path": path,
                }
            )
        if book_formats:
            book_totals.append(
                {
                    "book_id": book_id,
                    "title": title,
                    "authors": authors,
                    "bytes": book_bytes,
                    "formats": present_formats,
                }
            )
    book_totals.sort(key=lambda item: (-item["bytes"], item["book_id"]))
    largest_files = sorted(
        file_entries,
        key=lambda item: (-item["size"], item["book_id"], item["format"]),
    )[:top]
    largest_files = [
        {"book_id": item["book_id"], "title": item["title"], "format": item["format"], "bytes": item["size"]}
        for item in largest_files
    ]
    duplicate_groups = []
    duplicate_wasted = 0
    duplicate_truncated = False
    if include_duplicates:
        duplicate_groups, duplicate_wasted, duplicate_truncated = _duplicate_hints(file_entries)
    if trash_sizes is None:
        try:
            trash_sizes = TrashManager.get_trash_sizes()
        except Exception:
            trash_sizes = {"trash": 0, "upload": 0}
    if trash_books is None:
        try:
            trash_books = TrashManager.list_books(cache)
        except Exception:
            trash_books = []
    trash = int(trash_sizes.get("trash") or 0)
    upload = int(trash_sizes.get("upload") or 0)
    return {
        "err": "ok",
        "library_available": bool(library and os.path.isdir(library)),
        "summary": {
            "books": len(book_totals),
            "files": files_count,
            "missing_files": missing_files,
            "total_bytes": total_bytes,
            "formats": [
                {"format": fmt, "count": data["count"], "bytes": data["bytes"]}
                for fmt, data in sorted(formats.items(), key=lambda pair: (-pair[1]["bytes"], pair[0]))
            ],
            "largest_books": book_totals[:top],
            "largest_files": largest_files,
            "duplicates": {
                "groups": duplicate_groups,
                "total_groups": len(duplicate_groups),
                "wasted_bytes": duplicate_wasted,
                "truncated": duplicate_truncated,
                "readonly_hint": True,
            },
            "reclaimable": {
                "trash_bytes": trash,
                "upload_bytes": upload,
                "total_bytes": trash + upload,
                "trash_books": len(trash_books or []),
            },
        },
    }
