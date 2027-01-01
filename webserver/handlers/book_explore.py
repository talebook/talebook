#!/usr/bin/python
# -*- coding: UTF-8 -*-
"""书籍探索接口：列出当前书的可探索维度，并按维度分页查询相关书籍。

两个接口都是只读的：不写元数据、不累计访问/下载计数、不触发扫描或转换任务。
"""

from webserver.handlers.base import BaseHandler, js
from webserver.i18n import _
from webserver.services.book_explore import (
    DEFAULT_PAGE_SIZE,
    DIMENSION_BY_KEY,
    MAX_PAGE_SIZE,
    MAX_VALUE_LENGTH,
    BookExploreService,
)
from webserver.utils import SimpleBookFormatter


class BookExploreBase(BaseHandler):
    def prepare(self):
        # 结果随访问者的可见性口径变化，不允许共享缓存。
        self.set_header("Cache-Control", "private, no-store")
        return super().prepare()

    def explore_service(self):
        return BookExploreService(self.cache, self.db, self._get_private_book_ids())

    def visible_book(self, book_id):
        if not self.can_view_book(book_id):
            return None
        return self.get_book(book_id, raise_exception=False)

    def pagination(self):
        try:
            start = int(self.get_argument("start", "0"))
            size = int(self.get_argument("size", str(DEFAULT_PAGE_SIZE)))
        except (TypeError, ValueError):
            return None
        if start < 0 or size <= 0:
            return None
        return start, min(size, MAX_PAGE_SIZE)


class BookExploreDimensions(BookExploreBase):
    @js
    def get(self, book_id):
        book_id = int(book_id)
        if not self.visible_book(book_id):
            return {"err": "book.not_found", "msg": _("书籍不存在")}
        return {"err": "ok", "book_id": book_id, "dimensions": self.explore_service().dimensions(book_id)}


class BookExploreBooks(BookExploreBase):
    @js
    def get(self, book_id, dimension):
        book_id = int(book_id)
        if dimension not in DIMENSION_BY_KEY:
            return {"err": "params.dimension.invalid", "msg": _("不支持的探索维度")}
        if not self.visible_book(book_id):
            return {"err": "book.not_found", "msg": _("书籍不存在")}

        value = self.get_argument("value", "")
        if not value:
            return {"err": "params.value.required", "msg": _("请选择要探索的维度值")}
        if len(value) > MAX_VALUE_LENGTH:
            return {
                "err": "params.value.too_long",
                "msg": _("维度值过长（最多 %(max)d 个字符）") % {"max": MAX_VALUE_LENGTH},
            }
        page = self.pagination()
        if page is None:
            return {
                "err": "params.pagination.invalid",
                "msg": _("分页参数无效（start 从 0 开始，size 为 1 到 %(max)d）") % {"max": MAX_PAGE_SIZE},
            }
        start, size = page

        service = self.explore_service()
        canonical = service.resolve_value(book_id, dimension, value)
        if canonical is None:
            return {"err": "params.value.invalid", "msg": _("该维度值不属于当前书籍")}

        ids = service.related_ids(book_id, dimension, canonical)
        page_ids = ids[start : start + size]
        books = self.get_books(ids=page_ids, check_permission=False) if page_ids else []
        by_id = {book["id"]: book for book in books}
        ordered = [by_id[book_id] for book_id in page_ids if book_id in by_id]
        formatted = [SimpleBookFormatter(book, self.cdn_url, self.api_url, self.db).format() for book in ordered]
        self.attach_reading_states(formatted)
        return {
            "err": "ok",
            "book_id": book_id,
            "dimension": dimension,
            "value": canonical,
            "total": len(ids),
            "start": start,
            "size": size,
            "has_more": start + size < len(ids),
            "books": formatted,
        }


def routes():
    return [
        (r"/api/book/([0-9]+)/explore", BookExploreDimensions),
        (r"/api/book/([0-9]+)/explore/([a-z]+)", BookExploreBooks),
    ]
