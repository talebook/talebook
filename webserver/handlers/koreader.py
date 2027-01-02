#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
# Contains code adapted from PoxenStudio/MyBooks (https://github.com/PoxenStudio/mybooks).
# Copyright (c) 2025, PoxenStudio. Licensed under the BSD 2-Clause License; see LICENSE.
"""Native KOReader plugin API: /api/koreader/*."""

import logging

import tornado.escape

from webserver.handlers.base import BaseHandler, auth, js
from webserver.handlers.book import SearchBook
from webserver.i18n import _
from webserver.services import koreader_service


MAX_BODY_BYTES = 1024 * 1024


def _body(handler):
    if not handler.request.body:
        return {}
    if len(handler.request.body) > MAX_BODY_BYTES:
        return None
    try:
        data = tornado.escape.json_decode(handler.request.body)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


class KoreaderSession(BaseHandler):
    @js
    @auth
    def get(self):
        if not koreader_service.is_enabled():
            return koreader_service.disabled_error()
        return koreader_service.session_payload(self)


class KoreaderHome(BaseHandler):
    @js
    @auth
    def get(self):
        if not koreader_service.is_enabled():
            return koreader_service.disabled_error()
        return koreader_service.home_payload(self)


class KoreaderStates(BaseHandler):
    @js
    @auth
    async def get(self):
        if not koreader_service.is_enabled():
            return koreader_service.disabled_error()
        ids = koreader_service.parse_book_ids(self.get_argument("ids", ""))
        return {"err": "ok", "states": await koreader_service.batch_states(self, ids)}


class KoreaderSearch(SearchBook):
    @js
    @auth
    async def get(self):
        if not koreader_service.is_enabled():
            return koreader_service.disabled_error()
        # KOReader 插件用 q/sort 传参，这里转换成 SearchBook 使用的 name/order。
        name = self.get_argument("name", "").strip()
        q = self.get_argument("q", "").strip()
        if q and not name:
            name = q
            encoded = q.encode("utf-8")
            self.request.arguments["name"] = [encoded]
            self.request.query_arguments["name"] = [encoded]
        order = self.get_argument("order", "").strip()
        sort = self.get_argument("sort", "").strip()
        if sort and not order:
            encoded = sort.encode("utf-8")
            self.request.arguments["order"] = [encoded]
            self.request.query_arguments["order"] = [encoded]
        if not name.strip():
            return {"err": "params.invalid", "msg": _("请输入搜索关键字")}
        title = _("搜索：%(name)s") % {"name": name}
        ids = await self.find_ids(name)
        rsp = self.render_book_list([], ids=ids, title=title)
        return await koreader_service.trim_search_response(self, rsp)


class KoreaderWrite(BaseHandler):
    @js
    @auth
    def post(self):
        if not koreader_service.is_enabled():
            return koreader_service.disabled_error()
        data = _body(self)
        if data is None:
            return {"err": "params.invalid", "msg": _("请求内容不是合法的 JSON")}
        try:
            return self.handler_action(data)
        except Exception:
            logging.error("[koreader] %s failed", self.request.path, exc_info=True)
            return {"err": "failed", "msg": _("服务器处理失败")}

    def handler_action(self, data):
        raise NotImplementedError


class KoreaderProgress(KoreaderWrite):
    def handler_action(self, data):
        return koreader_service.update_progress(self, data)


class KoreaderReadingSeconds(KoreaderWrite):
    def handler_action(self, data):
        return koreader_service.update_reading_seconds(self, data)


class KoreaderState(KoreaderWrite):
    def handler_action(self, data):
        return koreader_service.update_state(self, data)


class KoreaderProgressGet(BaseHandler):
    @js
    @auth
    def get(self, book_id):
        if not koreader_service.is_enabled():
            return koreader_service.disabled_error()
        return koreader_service.get_progress(self, int(book_id), self.get_argument("format", "epub"))


class KoreaderMatch(KoreaderWrite):
    def handler_action(self, data):
        return koreader_service.match_books(self, data)


class KoreaderAnnotations(KoreaderWrite):
    def handler_action(self, data):
        return koreader_service.exchange_annotations(self, data)


def routes():
    return [
        (r"/api/koreader/session", KoreaderSession),
        (r"/api/koreader/home", KoreaderHome),
        (r"/api/koreader/states", KoreaderStates),
        (r"/api/koreader/search", KoreaderSearch),
        (r"/api/koreader/progress/(\d+)", KoreaderProgressGet),
        (r"/api/koreader/progress", KoreaderProgress),
        (r"/api/koreader/reading-seconds", KoreaderReadingSeconds),
        (r"/api/koreader/state", KoreaderState),
        (r"/api/koreader/match", KoreaderMatch),
        (r"/api/koreader/annotations", KoreaderAnnotations),
    ]
