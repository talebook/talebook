#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""书评只读列表、读者书评写入与管理员审核接口。"""

import tornado.escape

from webserver.handlers.base import BaseHandler, auth, js
from webserver.i18n import _
from webserver.models import Annotation, Reader
from webserver.services.book_reviews import (
    MAX_COMMENT_LENGTH,
    REVIEW_STATUSES,
    BookReviewService,
    ReviewBannedError,
    serialize_review,
)


def _json_body(handler):
    try:
        data = tornado.escape.json_decode(handler.request.body or b"{}")
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _book_visible(handler, book_id):
    """书必须存在且当前访问者能按现有书籍可见性规则查看。"""
    return bool(handler.can_view_book(book_id) and handler.get_book(book_id, raise_exception=False))


class BookSocialStats(BaseHandler):
    @js
    def get(self, id):
        book_id = int(id)
        if not _book_visible(self, book_id):
            return {"err": "book.not_found", "msg": _("书籍不存在")}
        return {"err": "ok", **BookReviewService.get_stats(self.session, book_id)}


class BookReviews(BaseHandler):
    @js
    def get(self, id):
        book_id = int(id)
        if not _book_visible(self, book_id):
            return {"err": "book.not_found", "msg": _("书籍不存在")}
        viewer_id = self.user_id()
        rows, total = BookReviewService.list_for_book(self.session, book_id, viewer_id)
        readers = BookReviewService.readers_by_id(self.session, rows)
        return {
            "err": "ok",
            "total": total,
            "reviews": [serialize_review(self.site_url, row, readers.get(row.reader_id), viewer_id) for row in rows],
        }


class BookReview(BaseHandler):
    @js
    @auth
    def get(self, id):
        book_id = int(id)
        if not _book_visible(self, book_id):
            return {"err": "params.book.invalid", "msg": _("书籍不存在或无权访问")}
        row = BookReviewService.get_own(self.session, book_id, self.user_id())
        if row is None:
            return {"err": "ok", "review": None}
        return {"err": "ok", "review": serialize_review(self.site_url, row, self.current_user, self.user_id())}

    @js
    @auth
    def post(self, id):
        book_id = int(id)
        if not _book_visible(self, book_id):
            return {"err": "params.book.invalid", "msg": _("书籍不存在或无权访问")}
        reader = self.current_user
        data = _json_body(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("请求参数错误")}
        rating = data.get("rating")
        if isinstance(rating, bool) or not isinstance(rating, int) or not (0 <= rating <= 10):
            return {"err": "params.invalid", "msg": _("评分必须是 0 到 10 的整数")}
        comment = data.get("comment")
        if comment is None:
            comment = ""
        if not isinstance(comment, str):
            return {"err": "params.invalid", "msg": _("书评内容格式错误")}
        comment = comment.strip()
        if len(comment) > MAX_COMMENT_LENGTH:
            return {"err": "params.invalid", "msg": _("书评内容不能超过 5000 字")}
        try:
            row = BookReviewService.upsert(self.session, book_id, reader, rating, comment)
        except ReviewBannedError:
            return {"err": "review.banned", "msg": _("你已被禁止发表书评")}
        return {
            "err": "ok",
            "review": serialize_review(self.site_url, row, reader, self.user_id()),
            "msg": _("书评已提交"),
        }

    @js
    @auth
    def delete(self, id):
        book_id = int(id)
        if not _book_visible(self, book_id):
            return {"err": "params.book.invalid", "msg": _("书籍不存在或无权访问")}
        if not BookReviewService.soft_delete(self.session, book_id, self.user_id()):
            return {"err": "review.not_found", "msg": _("没有可删除的书评")}
        return {"err": "ok", "deleted": True, "msg": _("书评已删除")}


class AdminBookReviews(BaseHandler):
    @js
    @auth
    def get(self):
        if not self.is_admin():
            return {"err": "permission.not_admin", "msg": _("当前用户非管理员")}
        status = self.get_argument("status", None) or None
        if status is not None and status not in REVIEW_STATUSES:
            return {"err": "params.invalid", "msg": _("书评状态参数错误")}
        try:
            page = max(1, int(self.get_argument("page", "1")))
            page_size = min(100, max(1, int(self.get_argument("page_size", "20"))))
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("分页参数错误")}
        rows, total = BookReviewService.list_for_admin(self.session, status=status, page=page, page_size=page_size)
        readers = BookReviewService.readers_by_id(self.session, rows)
        return {
            "err": "ok",
            "total": total,
            "page": page,
            "page_size": page_size,
            "reviews": [
                serialize_review(self.site_url, row, readers.get(row.reader_id), self.user_id(), admin=True) for row in rows
            ],
        }

    @js
    @auth
    def post(self):
        if not self.is_admin():
            return {"err": "permission.not_admin", "msg": _("当前用户非管理员")}
        data = _json_body(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("请求参数错误")}
        try:
            review_id = int(data.get("id"))
        except (TypeError, ValueError):
            return {"err": "params.invalid", "msg": _("书评 ID 错误")}
        action = data.get("action")
        if action not in {"approve", "hide", "restore", "delete"}:
            return {"err": "params.invalid", "msg": _("审核操作错误")}
        row = (
            self.session.query(Annotation)
            .filter(
                Annotation.id == review_id,
                Annotation.annotation_type == "book_comment",
                Annotation.rating.isnot(None),
                Annotation.root_id.is_(None),
            )
            .first()
        )
        if row is None or (action != "delete" and row.deleted_at is not None):
            return {"err": "review.not_found", "msg": _("书评不存在")}
        if action == "delete":
            BookReviewService.hard_delete(self.session, row)
            return {"err": "ok", "deleted": True, "msg": _("书评已物理删除")}
        updated = BookReviewService.moderate(self.session, row, action)
        if updated is None:
            return {"err": "params.invalid", "msg": _("当前状态不支持该审核操作")}
        reader = self.session.get(Reader, updated.reader_id)
        return {
            "err": "ok",
            "review": serialize_review(self.site_url, updated, reader, self.user_id(), admin=True),
            "msg": _("审核状态已更新"),
        }


def routes():
    return [
        (r"/api/book/([0-9]+)/social-stats", BookSocialStats),
        (r"/api/book/([0-9]+)/reviews", BookReviews),
        (r"/api/book/([0-9]+)/review", BookReview),
        (r"/api/admin/book-reviews", AdminBookReviews),
    ]
