#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Read-only format health hints and per-reader preferred format pins."""

import json

from webserver.handlers.base import BaseHandler, auth, js
from webserver.i18n import _
from webserver.services.format_health import (
    DEFAULT_SCENARIO,
    book_formats,
    clear_preference,
    inspect_book_formats,
    list_preferences,
    normalize_format,
    normalize_scenario,
    serialize_preference,
    set_preference,
)


def _book_not_found():
    return {"err": "book.not_found", "msg": _("书籍不存在")}


class BookFormatHealth(BaseHandler):
    @js
    @auth
    def get(self, book_id):
        book_id = int(book_id)
        if not self.can_view_book(book_id) or not self.get_book(book_id, raise_exception=False):
            return _book_not_found()
        health = inspect_book_formats(self.cache, book_id)
        formats = [item["format"] for item in health["formats"]]
        return {
            "err": "ok",
            "book_id": book_id,
            "health": health,
            "preferences": list_preferences(self.session, self.current_user.id, book_id, formats),
        }


class BookPreferredFormat(BaseHandler):
    @js
    @auth
    def put(self, book_id):
        book_id = int(book_id)
        if not self.can_view_book(book_id) or not self.get_book(book_id, raise_exception=False):
            return _book_not_found()
        try:
            data = json.loads(self.request.body or b"{}")
        except (TypeError, ValueError, UnicodeDecodeError):
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        if not isinstance(data, dict):
            return {"err": "params.invalid", "msg": _("请求参数格式错误")}
        scenario = normalize_scenario(data.get("scenario"))
        if scenario is None:
            return {"err": "params.scenario.invalid", "msg": _("阅读场景无效")}
        fmt = normalize_format(data.get("format"))
        if fmt is None:
            return {"err": "params.format.invalid", "msg": _("格式无效")}
        available = book_formats(self.cache, book_id)
        if fmt not in available:
            return {"err": "format.not_found", "msg": _("本书没有该格式")}
        row = set_preference(self.session, self.current_user.id, book_id, scenario, fmt)
        return {"err": "ok", "preference": serialize_preference(row, available)}

    @js
    @auth
    def delete(self, book_id):
        book_id = int(book_id)
        if not self.can_view_book(book_id) or not self.get_book(book_id, raise_exception=False):
            return _book_not_found()
        scenario = normalize_scenario(self.get_argument("scenario", DEFAULT_SCENARIO))
        if scenario is None:
            return {"err": "params.scenario.invalid", "msg": _("阅读场景无效")}
        removed = clear_preference(self.session, self.current_user.id, book_id, scenario)
        return {"err": "ok", "removed": removed}


def routes():
    return [
        (r"/api/book/([0-9]+)/format-health", BookFormatHealth),
        (r"/api/book/([0-9]+)/preferred-format", BookPreferredFormat),
    ]
