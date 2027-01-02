#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Single-book metadata snapshot listing, diff and rollback endpoints."""

from webserver.handlers.base import BaseHandler, auth, js
from webserver.i18n import _
from webserver.models import MetadataSnapshot
from webserver.services.metadata_snapshots import (
    current_fields,
    diff_fields,
    restore_snapshot,
    serialize_snapshot,
)


DEFAULT_LIMIT = 20
MAX_LIMIT = 50


class MetadataSnapshotHandler(BaseHandler):
    def prepare(self):
        self.set_header("Cache-Control", "private, no-store")
        return super().prepare()

    def book_or_error(self, book_id):
        if not self.can_view_book(book_id):
            return None, {"err": "book.not_found", "msg": _("书籍不存在")}
        book = self.get_book(book_id, raise_exception=False)
        if not book:
            return None, {"err": "book.not_found", "msg": _("书籍不存在")}
        return book, None

    def can_restore(self, book_id):
        return bool(
            self.current_user
            and self.current_user.can_edit()
            and (self.is_admin() or self.is_book_owner(book_id, self.user_id()))
        )


class BookMetadataSnapshots(MetadataSnapshotHandler):
    @js
    @auth
    def get(self, book_id):
        book_id = int(book_id)
        _book, error = self.book_or_error(book_id)
        if error:
            return error
        try:
            limit = int(self.get_argument("limit", DEFAULT_LIMIT))
        except (TypeError, ValueError):
            limit = DEFAULT_LIMIT
        limit = max(1, min(limit, MAX_LIMIT))
        rows = (
            self.session.query(MetadataSnapshot)
            .filter_by(book_id=book_id)
            .order_by(MetadataSnapshot.id.desc())
            .limit(limit)
            .all()
        )
        return {
            "err": "ok",
            "book_id": book_id,
            "can_restore": self.can_restore(book_id),
            "snapshots": [serialize_snapshot(row) for row in rows],
        }


class BookMetadataSnapshotDetail(MetadataSnapshotHandler):
    @js
    @auth
    def get(self, book_id, snapshot_id):
        book_id = int(book_id)
        _book, error = self.book_or_error(book_id)
        if error:
            return error
        snapshot = self.session.get(MetadataSnapshot, int(snapshot_id))
        if snapshot is None or snapshot.book_id != book_id:
            return {"err": "metadata_snapshot.not_found", "msg": _("元数据快照不存在")}
        current = current_fields(self.db, book_id)
        return {
            "err": "ok",
            "snapshot": serialize_snapshot(snapshot, include_fields=True),
            "current": current,
            "changes": diff_fields(dict(snapshot.fields or {}), current),
        }


class BookMetadataSnapshotRestore(MetadataSnapshotHandler):
    @js
    @auth
    def post(self, book_id, snapshot_id):
        book_id = int(book_id)
        _book, error = self.book_or_error(book_id)
        if error:
            return error
        if not self.can_restore(book_id):
            return {"err": "permission", "msg": _("无权操作")}
        snapshot = self.session.get(MetadataSnapshot, int(snapshot_id))
        if snapshot is None or snapshot.book_id != book_id:
            return {"err": "metadata_snapshot.not_found", "msg": _("元数据快照不存在")}
        try:
            current = restore_snapshot(self.session, self.db, snapshot, self.current_user.id)
        except LookupError:
            return {"err": "book.not_found", "msg": _("书籍不存在")}
        except Exception:
            self.session.rollback()
            raise
        return {
            "err": "ok",
            "msg": _("已恢复该版本元数据"),
            "snapshot": serialize_snapshot(snapshot),
            "current": current,
        }


def routes():
    return [
        (r"/api/book/([0-9]+)/metadata-snapshots", BookMetadataSnapshots),
        (r"/api/book/([0-9]+)/metadata-snapshots/([0-9]+)", BookMetadataSnapshotDetail),
        (r"/api/book/([0-9]+)/metadata-snapshots/([0-9]+)/restore", BookMetadataSnapshotRestore),
    ]
