#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Reversible global tag rename/merge with preview and per-book undo snapshots."""

import datetime
import logging

from webserver.i18n import _
from webserver.models import TagRenameSnapshot
from webserver.services.external_index import rename_items_preserving_external_paths


MAX_TAG_LENGTH = 200
PREVIEW_SAMPLE_LIMIT = 20


class TagGovernanceError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def normalize_tag_name(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > MAX_TAG_LENGTH:
        return None
    if any(ord(char) < 32 for char in value):
        return None
    return value


def _search_quote(value):
    return value.replace("\\", "\\\\").replace('"', '\\"')


def books_with_tag(cache, tag):
    ids = cache.search('tags:"=%s"' % _search_quote(tag))
    return sorted({int(book_id) for book_id in (ids or ())})


def _tag_item_id(cache, tag):
    getter = getattr(cache, "get_item_id", None)
    if not callable(getter):
        return None
    try:
        value = getter("tags", tag)
    except Exception:
        return None
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _rename_map(cache, old_tag, new_tag):
    tag_id = _tag_item_id(cache, old_tag)
    if tag_id is not None:
        return {tag_id: new_tag}
    return {old_tag: new_tag}


def _book_summary(cache, book_id):
    return {
        "id": int(book_id),
        "title": cache.field_for("title", book_id) or "",
        "authors": list(cache.field_for("authors", book_id) or ()),
    }


def preview(cache, old_name, new_name, sample_limit=PREVIEW_SAMPLE_LIMIT):
    old_tag = normalize_tag_name(old_name)
    new_tag = normalize_tag_name(new_name)
    if old_tag is None or new_tag is None:
        raise TagGovernanceError("params.tag.invalid", _("标签名称无效"))
    if old_tag == new_tag:
        raise TagGovernanceError("params.tag.noop", _("新旧标签名称相同"))
    affected_ids = books_with_tag(cache, old_tag)
    target_ids = books_with_tag(cache, new_tag)
    return {
        "err": "ok",
        "old_name": old_tag,
        "new_name": new_tag,
        "affected_count": len(affected_ids),
        "target_exists": bool(target_ids),
        "merge": bool(target_ids),
        "affected_books": [_book_summary(cache, book_id) for book_id in affected_ids[:sample_limit]],
        "sample_limit": sample_limit,
    }


def apply_rename(session, cache, db, admin_id, old_name, new_name):
    old_tag = normalize_tag_name(old_name)
    new_tag = normalize_tag_name(new_name)
    if old_tag is None or new_tag is None:
        raise TagGovernanceError("params.tag.invalid", _("标签名称无效"))
    if old_tag == new_tag:
        raise TagGovernanceError("params.tag.noop", _("新旧标签名称相同"))
    affected_ids = books_with_tag(cache, old_tag)
    if not affected_ids:
        raise TagGovernanceError("tag.not_found", _("未找到包含该标签的书籍"))
    affected = {str(book_id): list(cache.field_for("tags", book_id) or ()) for book_id in affected_ids}
    try:
        rename_items_preserving_external_paths(db, session, "tags", _rename_map(cache, old_tag, new_tag), set(affected_ids))
    except Exception:
        session.rollback()
        logging.exception("Failed to rename tag %s -> %s", old_tag, new_tag)
        raise TagGovernanceError("tag.rename.failed", _("标签重命名失败，请查看服务器日志"))
    snapshot = TagRenameSnapshot(
        admin_id=admin_id,
        old_name=old_tag,
        new_name=new_tag,
        affected=affected,
        affected_count=len(affected_ids),
        create_time=datetime.datetime.now(),
    )
    session.add(snapshot)
    session.commit()
    return snapshot


def serialize_snapshot(row):
    return {
        "id": row.id,
        "old_name": row.old_name,
        "new_name": row.new_name,
        "affected_count": row.affected_count,
        "create_time": row.create_time.isoformat() if row.create_time else None,
        "undone_time": row.undone_time.isoformat() if row.undone_time else None,
        "undone_by": row.undone_by,
        "can_undo": row.undone_time is None,
    }


def history(session, limit=50):
    rows = session.query(TagRenameSnapshot).order_by(TagRenameSnapshot.id.desc()).limit(limit).all()
    return [serialize_snapshot(row) for row in rows]


def undo_rename(session, cache, db, snapshot_id, admin_id):
    snapshot = session.get(TagRenameSnapshot, int(snapshot_id))
    if snapshot is None:
        raise TagGovernanceError("tag.snapshot.not_found", _("标签重命名记录不存在"))
    if snapshot.undone_time is not None:
        raise TagGovernanceError("tag.snapshot.undone", _("该标签重命名已撤销"))
    restored = 0
    skipped = []
    affected = dict(snapshot.affected or {})
    for raw_book_id, tags in affected.items():
        try:
            book_id = int(raw_book_id)
        except (TypeError, ValueError):
            continue
        try:
            exists = cache.has_id(book_id)
        except Exception:
            exists = False
        if not exists:
            skipped.append(book_id)
            continue
        db.set_tags(book_id, [str(tag) for tag in (tags or [])])
        restored += 1
    snapshot.undone_time = datetime.datetime.now()
    snapshot.undone_by = admin_id
    session.commit()
    return {"snapshot": serialize_snapshot(snapshot), "restored": restored, "skipped": skipped}
