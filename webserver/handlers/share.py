#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
# Contains code adapted from PoxenStudio/MyBooks (https://github.com/PoxenStudio/mybooks).
# Copyright (c) 2025, PoxenStudio. Licensed under the BSD 2-Clause License; see LICENSE.
"""`/api/admin/share*`（管理员维护分享链接）与 `/api/share/<token>*`（匿名访问）。"""

import logging

import tornado.escape

from webserver import loader, utils
from webserver.handlers.base import BaseHandler, is_admin, js
from webserver.i18n import _
from webserver.services.book_access_service import BookAccessService
from webserver.services.book_share_service import (
    MAX_PASSWORD_LEN,
    RESULT_BAD_PASSWORD,
    RESULT_LOCKED,
    RESULT_OK,
    BookShareService,
    ShareParamError,
    SharePrivateBookError,
)


CONF = loader.get_settings()

MAX_PAGE_SIZE = 100


def _invalid():
    return {"err": "share.invalid", "msg": _("链接无效或已失效"), "site_title": CONF.get("site_title", "Talebook")}


class ShareHandlerMixin:
    def _share_dict(self, share, title=None):
        data = {
            "id": share.id,
            "book_id": share.book_id,
            "token": share.token,
            "path": "/s/" + share.token,
            "url": "%s/s/%s" % (self.site_url.rstrip("/"), share.token),
            "password": share.password,
            "allow_read": bool(share.allow_read),
            "allow_download": bool(share.allow_download),
            "expire_time": share.expire_time.isoformat() if share.expire_time else None,
            "max_views": share.max_views,
            "view_count": share.view_count,
            "status": share.status,
            "state": BookShareService.state_of(share),
            "create_time": share.create_time.isoformat() if share.create_time else None,
            "update_time": share.update_time.isoformat() if share.update_time else None,
        }
        if title is not None:
            data["title"] = title
            data["thumb"] = self.cdn_url + "/get/thumb_240_320/%d.jpg?size=240x320" % share.book_id
        return data

    def _json_body(self):
        try:
            data = tornado.escape.json_decode(self.request.body or b"{}")
        except ValueError:
            return None
        return data if isinstance(data, dict) else None


class AdminBookShareHandler(BaseHandler, ShareHandlerMixin):
    @js
    @is_admin
    def get(self, bid):
        share = BookShareService.get_by_book(int(bid), db=self.session)
        return {"err": "ok", "share": self._share_dict(share) if share else None}

    @js
    @is_admin
    def post(self, bid):
        if not BookAccessService.share_link_enabled():
            return {"err": "share.disabled", "msg": _("分享链接功能未启用")}
        book_id = int(bid)
        data = self._json_body()
        if data is None:
            return {"err": "params.invalid", "msg": _("请求体不是合法的 JSON")}
        if not self.get_book(book_id, raise_exception=False):
            return {"err": "params.book.invalid", "msg": _("书籍已不存在")}
        try:
            share = BookShareService.create_or_update(
                book_id,
                self.user_id(),
                bool(data.get("allow_read", True)),
                bool(data.get("allow_download", False)),
                int(data.get("expire_days", 0)),
                int(data.get("max_views", 0)),
                data.get("password"),
                db=self.session,
            )
        except SharePrivateBookError:
            return {"err": "share.private_book", "msg": _("私有书籍不能创建或重新激活分享，请先将书籍设为公开")}
        except (ShareParamError, TypeError, ValueError, OverflowError) as e:
            logging.info("[share] invalid params: %s", e)
            return {"err": "params.invalid", "msg": _("分享参数不正确")}
        logging.info("[share] admin %s saved share %s for book %s", self.user_id(), share.id, book_id)
        return {"err": "ok", "share": self._share_dict(share), "msg": _("分享已保存")}


class AdminShareCancelHandler(BaseHandler, ShareHandlerMixin):
    @js
    @is_admin
    def post(self, share_id):
        if not BookShareService.cancel(int(share_id), db=self.session):
            return {"err": "share.not_found", "msg": _("分享不存在")}
        return {"err": "ok", "msg": _("分享已取消")}


class AdminShareDeleteHandler(BaseHandler, ShareHandlerMixin):
    @js
    @is_admin
    def post(self, share_id):
        if not BookShareService.delete(int(share_id), db=self.session):
            return {"err": "share.not_found", "msg": _("分享不存在")}
        return {"err": "ok", "msg": _("分享已删除")}


class AdminShareListHandler(BaseHandler, ShareHandlerMixin):
    @js
    @is_admin
    def get(self):
        start = self.get_argument_start()
        try:
            limit = max(1, min(int(self.get_argument("limit", "10")), MAX_PAGE_SIZE))
        except ValueError:
            limit = 10
        sort = (self.get_argument("sort", "") or "").strip().lower()
        descending = self.get_argument("desc", "true") != "false"
        rows, total = BookShareService.list_page(start, limit, sort, descending, db=self.session)
        titles = {}
        if rows:
            try:
                titles = self.cache.all_field_for("title", {row.book_id for row in rows}) or {}
            except Exception:
                titles = {}
        return {
            "err": "ok",
            "total": total,
            "shares": [self._share_dict(row, titles.get(row.book_id, "")) for row in rows],
        }


class ShareInfoBaseHandler(BaseHandler, ShareHandlerMixin):
    def _payload(self, share, granted):
        if BookShareService.is_private_book(share.book_id, db=self.session):
            return None
        book = self.get_book(share.book_id, raise_exception=False)
        if not book:
            return None
        info = utils.BookFormatter(self, book).format(with_files=True)
        readable = any(file.get("online_readable") for file in info.get("files", []))
        data = {
            "err": "ok",
            "site_title": CONF.get("site_title", "Talebook"),
            "title": info["title"],
            "author": info["author"],
            "comments": info["comments"],
            "img": info["img"],
            "thumb": info["thumb"],
            "allow_read": bool(share.allow_read),
            "allow_download": bool(share.allow_download),
            "readable": bool(readable),
            "need_password": bool(share.password),
            "granted": granted,
            "expire_time": share.expire_time.isoformat() if share.expire_time else None,
        }
        if granted:
            data["book_id"] = share.book_id
            data["files"] = info["files"] if share.allow_download else []
        return data

    def _usable(self, share, granted=False):
        if share is None:
            return False
        # 次数用尽拒绝新验证，但已签发的浏览器授权在分享未取消、未过期时仍可用。
        return share.is_valid() or (granted and share.allows_grants())


class ShareInfoHandler(ShareInfoBaseHandler):
    @js
    def get(self, token):
        if not BookAccessService.share_link_enabled():
            return _invalid()
        share = BookShareService.get_by_token(token, db=self.session)
        granted = BookShareService.has_grant(self, share) if share is not None else False
        if not self._usable(share, granted):
            return _invalid()
        return self._payload(share, granted) or _invalid()


class ShareVerifyHandler(ShareInfoBaseHandler):
    @js
    def post(self, token):
        if not BookAccessService.share_link_enabled():
            return _invalid()
        share = BookShareService.get_by_token(token, db=self.session)
        granted = BookShareService.has_grant(self, share) if share is not None else False
        if not self._usable(share, granted):
            return _invalid()
        # 书籍不可见（私有）或已删除、参数不合法时，必须在计数与签发授权之前拒绝，避免任何副作用。
        if BookShareService.is_private_book(share.book_id, db=self.session):
            return _invalid()
        if not self.get_book(share.book_id, raise_exception=False):
            return _invalid()
        if not granted:
            data = self._json_body()
            if data is None:
                return {"err": "params.invalid", "msg": _("请求参数不正确")}
            password = data.get("password", "")
            if not isinstance(password, str) or len(password) > MAX_PASSWORD_LEN:
                return {"err": "params.invalid", "msg": _("请求参数不正确")}
            result = BookShareService.verify(share, password, self.request.remote_ip, db=self.session)
            if result == RESULT_LOCKED:
                return {"err": "share.locked", "msg": _("尝试次数过多，请 10 分钟后再试")}
            if result == RESULT_BAD_PASSWORD:
                return {"err": "share.bad_password", "msg": _("提取码不正确")}
            if result != RESULT_OK:
                return _invalid()
            BookShareService.issue_grant(self, share)
        return self._payload(share, True) or _invalid()


def routes():
    return [
        (r"/api/admin/share/book/([0-9]+)", AdminBookShareHandler),
        (r"/api/admin/share/([0-9]+)/cancel", AdminShareCancelHandler),
        (r"/api/admin/share/([0-9]+)/delete", AdminShareDeleteHandler),
        (r"/api/admin/shares", AdminShareListHandler),
        (r"/api/share/([A-Za-z0-9_-]{1,64})", ShareInfoHandler),
        (r"/api/share/([A-Za-z0-9_-]{1,64})/verify", ShareVerifyHandler),
    ]
