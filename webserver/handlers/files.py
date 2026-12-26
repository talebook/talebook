#!/usr/bin/env python3
# -*- coding: UTF-8 -*-


import logging
import os
import re
import zipfile

from tornado import web

from webserver import constants, demo_mode, loader
from webserver.handlers.base import BaseHandler
from webserver.handlers.book import require_online_read_permission
from webserver.handlers.captcha import require_book_captcha
from webserver.i18n import _
from webserver.services.convert import ConvertService


CONF = loader.get_settings()


class ImageHandler(BaseHandler):
    def send_error_of_not_invited(self):
        self.set_header("WWW-Authenticate", "Basic")
        self.set_status(401)
        raise web.Finish()

    def get(self, fmt, id, **kwargs):
        # 处理默认封面请求
        if id == "default" or id == "0":
            self.set_header("Content-Type", "image/jpeg")
            self.set_header("Content-Length", str(len(self.default_cover)))
            self.write(self.default_cover)
            return

        self.write(self.get_data(fmt, id, **kwargs))

    def get_data(self, fmt, id, **kwargs):
        "Serves files, covers, thumbnails, metadata from the calibre database"
        try:
            id = int(id)
        except ValueError:
            id = id.rpartition("_")[-1].partition(".")[0]
            match = re.search(r"\d+", id)
            if not match:
                raise web.HTTPError(404, "id:%s not an integer" % id)
            id = int(match.group())
        if not self.db.has_id(id):
            raise web.HTTPError(404, "id:%d does not exist in database" % id)
        if not self.can_view_book(id):
            raise web.HTTPError(404, "id:%d does not exist in database" % id)
        if fmt == "thumb" or fmt.startswith("thumb_"):
            try:
                width, height = map(int, fmt.split("_")[1:])
            except:
                width, height = 60, 80
            return self.get_cover(id, thumbnail=True, thumb_width=width, thumb_height=height)
        if fmt == "cover":
            return self.get_cover(id)
        if fmt == "opf":
            return self.get_metadata_as_opf(id)
        raise web.HTTPError(404, "bad url")

    # Actually get content from the database {{{
    def get_cover(self, id, thumbnail=False, thumb_width=60, thumb_height=80):
        from calibre.utils.magick.draw import thumbnail as generate_thumbnail

        try:
            self.set_header("Content-Type", "image/jpeg")
            cover = self.db.cover(id, index_is_id=True)
            if cover is None:
                cover = self.default_cover
                updated = self.build_time
            else:
                updated = self.db.cover_last_modified(id, index_is_id=True)
            self.set_header("Last-Modified", self.last_modified(updated))

            if thumbnail:
                return generate_thumbnail(cover, width=thumb_width, height=thumb_height)[-1]
            else:
                return cover
        except Exception as err:
            import traceback

            logging.error("Failed to generate cover:")
            logging.error(traceback.print_exc())
            raise web.HTTPError(404, "Failed to generate cover: %r" % err)

    def get_metadata_as_opf(self, id_):
        from calibre.ebooks.metadata.opf2 import metadata_to_opf

        self.set_header("Content-Type", "application/oebps-package+xml; charset=UTF-8")
        mi = self.db.get_metadata(id_, index_is_id=True)
        data = metadata_to_opf(mi)
        self.set_header("Last-Modified", self.last_modified(mi.last_modified))
        return data


class ProxyImageHandler(BaseHandler):
    def is_whitelist(self, host):
        from webserver.services.plugin_runtime import REGISTRY

        return REGISTRY.allows_image_proxy_host(host)

    def get(self):
        url = self.get_argument("url")

        import urllib

        import requests

        p = urllib.parse.urlparse(url)
        if p.scheme not in ("http", "https"):
            self.write("yoho")
            return

        if p.username or p.password:
            self.write("yoho")
            return

        host = (p.hostname or "").lower()
        if not host or not self.is_whitelist(host):
            self.write("yoho")
            return

        if p.port is not None and p.port not in (80, 443):
            self.write("yoho")
            return

        safe_netloc = host if p.port is None else f"{host}:{p.port}"
        safe_url = urllib.parse.urlunparse((p.scheme, safe_netloc, p.path, p.params, p.query, ""))

        headers = dict(constants.CHROME_HEADERS)
        headers["Referer"] = safe_url
        r = requests.get(safe_url, headers=headers, allow_redirects=False, timeout=10)
        for k, v in r.headers.items():
            self.set_header(k, v)
        self.write(r.content)
        return


def _redact_settings_values(txt):
    """把转换日志中出现的配置值替换为 XXX，避免泄露 cookie_secret 等设置。"""
    # 长值优先替换，避免短值先替换后破坏长值的完整匹配；空字符串会在每个字符之间插入
    # XXX，必须跳过。
    hidden_values = sorted((v for v in CONF.values() if isinstance(v, str) and v), key=len, reverse=True)
    for hidden in hidden_values:
        txt = txt.replace(hidden, "XXX")
    return txt


class ProgressHandler(BaseHandler):
    def get(self, id):
        book_id = int(id)
        # 与在线阅读共用同一权限口径：匿名访客受 ALLOW_GUEST_READ 限制（本接口是纯文本
        # 资源，拒绝时直接返回 401 而不是跳转登录页），登录用户须有阅读权限且已激活。
        if not require_online_read_permission(self, unauthenticated_status=401):
            return
        # 转换日志还要求书籍可见：私有书籍仅其所有者与管理员可见，不存在与不可见都
        # 统一返回 404，避免探测。阅读页（book/readium.html）靠这个接口展示转换进度。
        self.get_book_or_404(book_id)

        path = ConvertService().get_path_progress(book_id)
        if not os.path.exists(path):
            raise web.HTTPError(404, reason="nothing")
        with open(path, "r", errors="replace") as f:
            txt = _redact_settings_values(f.read())

        # 日志内容是命令输出，按纯文本返回，避免被浏览器当作 HTML 解析。
        self.set_header("Content-Type", "text/plain; charset=utf-8")
        self.set_header("Cache-Control", "no-store")
        self.set_header("X-Content-Type-Options", "nosniff")
        self.write(txt)


class EpubReader(BaseHandler):
    def get(self, bid, path):
        # 演示模式下，未登录访客与演示账号的在线阅读权限统一遵循“访客权限”配置，
        # 忽略演示账号自身的权限位（该账号默认拥有完整权限，用于伪装管理员体验）。
        guest_like = not self.current_user or demo_mode.is_demo_restricted(CONF, self.current_user)
        if guest_like:
            if not CONF["ALLOW_GUEST_READ"]:
                return self.redirect("/login")
        elif self.current_user.can_read():
            if not self.current_user.is_active():
                raise web.HTTPError(403, reason=_("无权在线阅读，请先登录注册邮箱激活账号。"))
        else:
            raise web.HTTPError(403, reason=_("无权在线阅读"))

        book = self.get_book_or_404(bid)
        if not require_book_captcha(self, bid, "read"):
            return
        fpath = book.get("fmt_epub", None)
        if not fpath:
            raise web.HTTPError(404)

        # Serve a single member directly from the EPUB without extracting it to disk.
        with zipfile.ZipFile(fpath, "r") as zf:
            if path not in zf.namelist():
                raise web.HTTPError(404)
            with zf.open(path) as f:
                self.write(f.read())


def routes():
    static_config = {"path": CONF["html_path"], "default_filename": "index.html"}
    return [
        (r"/get/pcover", ProxyImageHandler),
        (r"/get/progress/([0-9]+)", ProgressHandler),
        (r"/get/extract/([0-9]+)/(.*)", EpubReader),
        (r"/get/(.*)/(.*)", ImageHandler),
        # Docker links this directory to the persistent custom logo directory.
        # A separate static root keeps its files accessible without permitting
        # arbitrary symlinks outside either the frontend or logo directory.
        (r"/logo/(.*)", web.StaticFileHandler, {"path": os.path.join(CONF["html_path"], "logo")}),
        (r"/(.*)", web.StaticFileHandler, static_config),
    ]
