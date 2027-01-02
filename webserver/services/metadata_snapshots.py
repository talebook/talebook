#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Field snapshots and single-book rollback for manual edits and metadata updates."""

import datetime
import logging

from webserver.models import MetadataSnapshot
from webserver.services.external_index import set_metadata_preserving_external_paths


SNAPSHOT_FIELDS = (
    "title",
    "authors",
    "comments",
    "tags",
    "publisher",
    "isbn",
    "series",
    "series_index",
    "rating",
    "language",
    "pubdate",
)
LIST_SOURCES = ("manual_edit", "metadata_update", "restore")


def _iso(value):
    return value.isoformat() if value else None


def _date_value(value):
    if value in (None, ""):
        return None
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    if isinstance(value, datetime.date):
        return datetime.datetime(value.year, value.month, value.day).isoformat()
    return str(value)


def _number(value):
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def snapshot_fields(mi):
    """Extract the rollback-relevant metadata fields into JSON-safe values."""
    if mi is None:
        return None
    authors = getattr(mi, "authors", None) or ()
    tags = getattr(mi, "tags", None) or ()
    rating = getattr(mi, "rating", None)
    return {
        "title": str(getattr(mi, "title", "") or ""),
        "authors": [str(item) for item in authors],
        "comments": str(getattr(mi, "comments", "") or ""),
        "tags": [str(item) for item in tags],
        "publisher": str(getattr(mi, "publisher", "") or ""),
        "isbn": str(getattr(mi, "isbn", "") or ""),
        "series": str(getattr(mi, "series", "") or ""),
        "series_index": _number(getattr(mi, "series_index", None)),
        "rating": None if rating is None else int(rating),
        "language": str(getattr(mi, "language", "") or ""),
        "pubdate": _date_value(getattr(mi, "pubdate", None)),
    }


def current_fields(db, book_id):
    try:
        mi = db.get_metadata(int(book_id), index_is_id=True)
    except Exception:
        logging.exception("Failed to read metadata for snapshot of book %s", book_id)
        return None
    return snapshot_fields(mi)


def save_snapshot(session, book_id, reader_id, source, fields, commit=True):
    if not fields:
        return None
    row = MetadataSnapshot(
        book_id=int(book_id),
        reader_id=reader_id,
        source=source if source in LIST_SOURCES else "manual_edit",
        fields=dict(fields),
        create_time=datetime.datetime.now(),
    )
    session.add(row)
    if commit:
        session.commit()
    return row


def record_change(session, book_id, reader_id, source, before, after, commit=True):
    """Persist the pre-change snapshot only when the write actually changed fields."""
    if before is None or after is None or before == after:
        return None
    try:
        return save_snapshot(session, book_id, reader_id, source, before, commit=commit)
    except Exception:
        logging.exception("Failed to save metadata snapshot for book %s", book_id)
        rollback = getattr(session, "rollback", None)
        if callable(rollback):
            try:
                rollback()
            except Exception:
                logging.exception("Failed to roll back metadata snapshot session for book %s", book_id)
        return None


def serialize_snapshot(row, include_fields=False):
    data = {
        "id": row.id,
        "book_id": row.book_id,
        "source": row.source,
        "create_time": _iso(row.create_time),
        "restored_time": _iso(row.restored_time),
        "restored_by": row.restored_by,
    }
    if include_fields:
        data["fields"] = dict(row.fields or {})
    return data


def diff_fields(snapshot, current):
    changes = []
    for field in SNAPSHOT_FIELDS:
        before = (snapshot or {}).get(field)
        after = (current or {}).get(field)
        if before != after:
            changes.append({"field": field, "before": before, "after": after})
    return changes


def _assign(mi, key, value):
    setter = getattr(mi, "set", None)
    if callable(setter):
        setter(key, value)
    else:
        setattr(mi, key, value)


def _parse_pubdate(value):
    if not value:
        return None
    text = str(value)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return parsed


def apply_fields(db, session, book_id, fields):
    """Restore one snapshot onto the Calibre record without touching cover bytes."""
    mi = db.get_metadata(int(book_id), index_is_id=True)
    if mi is None:
        raise LookupError("book metadata not found")
    original_title = getattr(mi, "title", None)
    original_authors = tuple(getattr(mi, "authors", None) or ())
    title = str(fields.get("title", "") or "")
    authors = [str(item) for item in (fields.get("authors") or [])]
    tags = [str(item) for item in (fields.get("tags") or [])]
    _assign(mi, "title", title)
    _assign(mi, "authors", authors)
    _assign(mi, "comments", str(fields.get("comments", "") or ""))
    _assign(mi, "tags", tags)
    _assign(mi, "publisher", str(fields.get("publisher", "") or ""))
    _assign(mi, "isbn", str(fields.get("isbn", "") or ""))
    _assign(mi, "series", str(fields.get("series", "") or ""))
    series_index = _number(fields.get("series_index"))
    _assign(mi, "series_index", 1.0 if series_index is None else series_index)
    _assign(mi, "rating", fields.get("rating"))
    _assign(mi, "language", str(fields.get("language", "") or ""))
    _assign(mi, "pubdate", _parse_pubdate(fields.get("pubdate")))
    if getattr(mi, "title", None) != original_title:
        try:
            mi.title_sort = None
        except Exception:
            pass
    if tuple(getattr(mi, "authors", None) or ()) != original_authors:
        try:
            mi.author_sort = None
        except Exception:
            pass
    set_metadata_preserving_external_paths(db, session, int(book_id), mi)
    if not tags:
        set_tags = getattr(db, "set_tags", None)
        if callable(set_tags):
            set_tags(int(book_id), [])
    return mi


def restore_snapshot(session, db, snapshot, reader_id):
    """Restore a snapshot and record the state being replaced as a new snapshot."""
    before = current_fields(db, snapshot.book_id)
    apply_fields(db, session, snapshot.book_id, dict(snapshot.fields or {}))
    after = current_fields(db, snapshot.book_id)
    record_change(session, snapshot.book_id, reader_id, "restore", before, after)
    snapshot.restored_time = datetime.datetime.now()
    snapshot.restored_by = reader_id
    session.commit()
    return after
