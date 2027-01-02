#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Read-only duplicate book candidate review built on existing metadata matching."""

import re

from webserver.services.metadata_search import simplified_search_key


MAX_PAGE_SIZE = 100
PUNCTUATION_RE = re.compile(r"[\W_]+", re.UNICODE)


def normalize_text(value):
    if not value:
        return ""
    return PUNCTUATION_RE.sub("", simplified_search_key(str(value)))


def _author_key(cache, book_id):
    authors = cache.field_for("authors", book_id) or ()
    return tuple(sorted({normalize_text(name) for name in authors if normalize_text(name)}))


def _isbns(cache, book_id):
    raw = cache.field_for("identifiers", book_id)
    values = []
    if isinstance(raw, dict):
        for key, value in raw.items():
            if str(key).casefold() in ("isbn", "isbn10", "isbn13"):
                values.append(value)
    elif isinstance(raw, str):
        values.append(raw)
    found = set()
    for value in values:
        digits = re.sub(r"[^0-9Xx]", "", str(value or "")).upper()
        if len(digits) in (10, 13):
            found.add(digits)
    return found


def _book_summary(cache, book_id):
    return {
        "id": int(book_id),
        "title": cache.field_for("title", book_id) or "",
        "authors": list(cache.field_for("authors", book_id) or ()),
        "formats": sorted({str(fmt).upper() for fmt in (cache.field_for("formats", book_id) or ())}),
        "isbns": sorted(_isbns(cache, book_id)),
    }


def review(cache, page=1, page_size=20, reason=None):
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), MAX_PAGE_SIZE))
    title_groups = {}
    isbn_groups = {}
    for raw_book_id in sorted(int(item) for item in cache.all_book_ids()):
        book_id = int(raw_book_id)
        title = normalize_text(cache.field_for("title", book_id))
        if title:
            key = (title, _author_key(cache, book_id))
            title_groups.setdefault(key, []).append(book_id)
        for isbn in _isbns(cache, book_id):
            isbn_groups.setdefault(isbn, []).append(book_id)
    candidates = {}
    for ids in title_groups.values():
        if len(ids) > 1:
            key = tuple(sorted(ids))
            candidates.setdefault(key, set()).add("title_author")
    for ids in isbn_groups.values():
        if len(ids) > 1:
            key = tuple(sorted(ids))
            candidates.setdefault(key, set()).add("isbn")
    groups = []
    for ids, reasons in candidates.items():
        if reason and reason not in reasons:
            continue
        groups.append(
            {
                "reasons": sorted(reasons),
                "count": len(ids),
                "books": [_book_summary(cache, book_id) for book_id in ids],
            }
        )
    groups.sort(key=lambda item: (-item["count"], item["books"][0]["title"].casefold(), item["books"][0]["id"]))
    total = len(groups)
    start = (page - 1) * page_size
    return {
        "err": "ok",
        "readonly": True,
        "total_groups": total,
        "page": page,
        "page_size": page_size,
        "has_more": start + page_size < total,
        "groups": groups[start : start + page_size],
    }
