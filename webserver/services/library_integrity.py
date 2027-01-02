#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Read-only Calibre library integrity scan and hash baseline capture."""

import datetime
import hashlib
import logging
import os

from webserver import loader
from webserver.models import LibraryFileBaseline


CONF = loader.get_settings()
ISSUE_TYPES = ("missing_file", "missing_format", "missing_cover", "orphan_file", "hash_drift")
MAX_PAGE_SIZE = 200
STANDARD_BOOK_FILES = ("cover.jpg", "metadata.opf", "annotations.json")
TOP_LEVEL_EXCLUDED = {"metadata.db", "metadata_db_prefs_backup.json"}
HASH_CHUNK_SIZE = 1024 * 1024


def _library_path(cache, library_path=None):
    if library_path:
        return os.path.realpath(str(library_path))
    backend = getattr(cache, "backend", None)
    candidate = getattr(backend, "library_path", None) if backend is not None else None
    if not candidate:
        candidate = CONF.get("with_library")
    return os.path.realpath(str(candidate)) if candidate else None


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while True:
            chunk = stream.read(HASH_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _format_path(cache, book_id, fmt):
    try:
        return cache.format_abspath(book_id, fmt) or None
    except Exception:
        return None


def baseline_map(session):
    rows = session.query(LibraryFileBaseline).all()
    return {(int(row.book_id), str(row.format).upper()): row for row in rows}


def capture_baseline(session, cache):
    """Record current SHA-256 hashes of existing format files for later drift checks."""
    existing = baseline_map(session)
    now = datetime.datetime.now()
    captured = 0
    skipped = 0
    for book_id in sorted(int(item) for item in cache.all_book_ids()):
        formats = sorted({str(fmt).upper() for fmt in (cache.field_for("formats", book_id) or ())})
        for fmt in formats:
            path = _format_path(cache, book_id, fmt)
            if not path or not os.path.isfile(path):
                skipped += 1
                continue
            try:
                digest = _sha256(path)
                size = os.path.getsize(path)
            except OSError:
                logging.exception("Failed to hash %s for baseline", path)
                skipped += 1
                continue
            row = existing.get((book_id, fmt))
            if row is None:
                row = LibraryFileBaseline(book_id=book_id, format=fmt, sha256=digest, size=size, update_time=now)
                session.add(row)
                existing[(book_id, fmt)] = row
            else:
                row.sha256 = digest
                row.size = size
                row.update_time = now
            captured += 1
    session.commit()
    return {"captured": captured, "skipped": skipped, "baseline_entries": len(existing)}


def _iter_library_files(library_path, book_dirs, referenced_abs):
    if not library_path or not os.path.isdir(library_path):
        return
    for root, dirs, files in os.walk(library_path):
        rel_root = os.path.relpath(root, library_path)
        rel_root_posix = "" if rel_root == "." else rel_root.replace(os.sep, "/")
        top_level = rel_root_posix.split("/", 1)[0]
        if top_level == ".caltrash" or top_level.startswith(".talebook-"):
            dirs[:] = []
            continue
        dirs[:] = [
            name
            for name in sorted(dirs)
            if not (not rel_root_posix and (name == ".caltrash" or name.startswith(".talebook-")))
        ]
        for name in sorted(files):
            full_path = os.path.join(root, name)
            rel_path = os.path.join(rel_root_posix, name).replace(os.sep, "/") if rel_root_posix else name
            if not rel_root_posix and name in TOP_LEVEL_EXCLUDED:
                continue
            real = os.path.realpath(full_path)
            if real in referenced_abs:
                continue
            yield {"path": rel_path, "real": real}


def scan(cache, session, library_path=None, page=1, page_size=50, hash_check=True):
    """Scan metadata records against physical files without modifying the library."""
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), MAX_PAGE_SIZE))
    library = _library_path(cache, library_path)
    baselines = baseline_map(session)
    issues = []
    referenced_abs = set()
    books_scanned = 0
    files_scanned = 0
    book_ids = sorted(int(item) for item in cache.all_book_ids())
    for book_id in book_ids:
        books_scanned += 1
        formats = sorted({str(fmt).upper() for fmt in (cache.field_for("formats", book_id) or ())})
        if not formats:
            issues.append(
                {
                    "type": "missing_format",
                    "book_id": book_id,
                    "format": "",
                    "message": "书籍没有登记任何格式",
                }
            )
        try:
            has_cover = bool(cache.field_for("cover", book_id))
        except Exception:
            has_cover = False
        if not has_cover:
            issues.append(
                {
                    "type": "missing_cover",
                    "book_id": book_id,
                    "format": "",
                    "message": "书籍没有封面",
                }
            )
        relative_dir = cache.field_for("path", book_id) or ""
        if library and relative_dir:
            book_dir = os.path.realpath(os.path.join(library, str(relative_dir)))
            for name in STANDARD_BOOK_FILES:
                referenced_abs.add(os.path.realpath(os.path.join(book_dir, name)))
        for fmt in formats:
            path = _format_path(cache, book_id, fmt)
            if not path or not os.path.isfile(path):
                issues.append(
                    {
                        "type": "missing_file",
                        "book_id": book_id,
                        "format": fmt,
                        "message": "登记了 %s 格式但文件不存在" % fmt,
                    }
                )
                continue
            files_scanned += 1
            real = os.path.realpath(path)
            referenced_abs.add(real)
            baseline = baselines.get((book_id, fmt))
            if hash_check and baseline is not None:
                try:
                    actual = _sha256(real)
                except OSError:
                    logging.exception("Failed to hash %s for integrity scan", real)
                    actual = None
                if actual is not None and actual != baseline.sha256:
                    issues.append(
                        {
                            "type": "hash_drift",
                            "book_id": book_id,
                            "format": fmt,
                            "message": "文件内容与基线哈希不一致",
                            "expected_sha256": baseline.sha256,
                            "actual_sha256": actual,
                        }
                    )
    for item in _iter_library_files(library, None, referenced_abs):
        issues.append(
            {
                "type": "orphan_file",
                "book_id": 0,
                "format": "",
                "path": item["path"],
                "message": "书库中存在未被任何书目引用的文件：%s" % item["path"],
            }
        )
    issues.sort(key=lambda item: (item["type"], item.get("book_id", 0), item.get("format", ""), item.get("path", "")))
    counts = {name: 0 for name in ISSUE_TYPES}
    for item in issues:
        counts[item["type"]] = counts.get(item["type"], 0) + 1
    summary = {
        "books_scanned": books_scanned,
        "files_scanned": files_scanned,
        "baseline_entries": len(baselines),
        "issue_counts": counts,
        "total_issues": len(issues),
    }
    start = (page - 1) * page_size
    return {
        "err": "ok",
        "summary": summary,
        "page": page,
        "page_size": page_size,
        "total": len(issues),
        "has_more": start + page_size < len(issues),
        "items": issues[start : start + page_size],
    }
