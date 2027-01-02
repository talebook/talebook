#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Per-reader smart shelves backed by saved search criteria."""

import datetime
import json

from sqlalchemy.exc import IntegrityError

from webserver.handlers.base import BaseHandler, auth, js
from webserver.handlers.book import SearchBook
from webserver.i18n import _
from webserver.models import SmartShelf, is_duplicate_key_error
from webserver.services.smart_shelves import compile_shelf, serialize_shelf, touch_shelf, validate_shelf_payload


def _payload(handler):
    try:
        data = json.loads(handler.request.body or b"{}")
    except (TypeError, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


class SmartShelfHandler(BaseHandler):
    def prepare(self):
        self.set_header("Cache-Control", "private, no-store")
        return super().prepare()

    def owned_shelves(self):
        return self.session.query(SmartShelf).filter_by(reader_id=self.current_user.id)

    def owned_shelf(self, shelf_id):
        return self.owned_shelves().filter_by(id=int(shelf_id)).one_or_none()

    @staticmethod
    def not_found():
        return {"err": "smart_shelf.not_found", "msg": _("智能书架不存在")}


class SmartShelves(SmartShelfHandler):
    @js
    @auth
    def get(self):
        shelves = self.owned_shelves().order_by(SmartShelf.id.desc()).all()
        return {"err": "ok", "shelves": [serialize_shelf(shelf) for shelf in shelves]}

    @js
    @auth
    def post(self):
        data = _payload(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        values, error = validate_shelf_payload(data)
        if error:
            return error
        shelf = SmartShelf(
            reader_id=self.current_user.id,
            name=values["name"],
            query=values["query"],
            filters=values["filters"],
            sort=values["sort"],
            order=values["order"],
            create_time=datetime.datetime.now(),
            update_time=datetime.datetime.now(),
        )
        self.session.add(shelf)
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            if is_duplicate_key_error(exc):
                return {"err": "smart_shelf.name.conflict", "msg": _("已存在同名的智能书架")}
            raise
        return {"err": "ok", "shelf": serialize_shelf(shelf)}


class SmartShelfDetail(SmartShelfHandler):
    @js
    @auth
    def get(self, shelf_id):
        shelf = self.owned_shelf(shelf_id)
        if shelf is None:
            return self.not_found()
        return {"err": "ok", "shelf": serialize_shelf(shelf)}

    @js
    @auth
    def patch(self, shelf_id):
        shelf = self.owned_shelf(shelf_id)
        if shelf is None:
            return self.not_found()
        data = _payload(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        values, error = validate_shelf_payload(data, existing=shelf)
        if error:
            return error
        touch_shelf(shelf, values)
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            if is_duplicate_key_error(exc):
                return {"err": "smart_shelf.name.conflict", "msg": _("已存在同名的智能书架")}
            raise
        return {"err": "ok", "shelf": serialize_shelf(shelf)}

    @js
    @auth
    def delete(self, shelf_id):
        shelf = self.owned_shelf(shelf_id)
        if shelf is None:
            return self.not_found()
        self.session.delete(shelf)
        self.session.commit()
        return {"err": "ok"}


class SmartShelfBooks(SearchBook):
    def prepare(self):
        self.set_header("Cache-Control", "private, no-store")
        return BaseHandler.prepare(self)

    @js
    @auth
    async def get(self, shelf_id):
        shelf = self.session.query(SmartShelf).filter_by(id=int(shelf_id), reader_id=self.current_user.id).one_or_none()
        if shelf is None:
            return {"err": "smart_shelf.not_found", "msg": _("智能书架不存在")}
        compiled = compile_shelf(shelf.query or "", dict(shelf.filters or {}), shelf.sort or "", shelf.order or "")
        if compiled["errors"]:
            return {
                "err": "params.search.invalid",
                "msg": _("搜索条件有误"),
                "errors": compiled["errors"],
            }
        canonical = compiled["canonical_query"]
        keyword = compiled["keyword"]
        if compiled["mode"] == "structured":
            ids = set(await self.search_library(canonical))
            if keyword:
                ids = self.sort_ids_by_title_relevance(ids, keyword)
            else:
                ids = sorted(ids, reverse=True)
        else:
            ids = await self.find_ids(compiled["raw_query"] or "", query=canonical)
        if compiled["sort"]:
            ids = self.sort_ids_by_field(ids, compiled["sort"], compiled["order"])
        title = _("智能书架：%(name)s") % {"name": shelf.name}
        rendered = self.render_book_list([], ids=ids, title=title)
        rendered.update(
            {
                "shelf": serialize_shelf(shelf),
                "canonical_query": canonical,
                "human_readable": compiled["human_readable"],
                "hit_count": rendered["total"],
            }
        )
        return rendered


def routes():
    return [
        (r"/api/smart-shelf", SmartShelves),
        (r"/api/smart-shelf/([0-9]+)", SmartShelfDetail),
        (r"/api/smart-shelf/([0-9]+)/books", SmartShelfBooks),
    ]
