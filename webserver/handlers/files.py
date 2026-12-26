#!/usr/bin/env python3
# -*- coding: UTF-8 -*-


import logging
import os
import re
import zipfile

from tornado import web

from webserver import constants, demo_mode, loader
from webserver.handlers.base import BaseHandler
from webserver.handlers.captcha import require_book_captcha
from webserver.i18n import _
from webserver.services.convert import ConvertService


CONF = loader.get_settings()


# EPUB 成员按扩展名白名单决定响应类型：只有明确的静态资源才带可渲染的类型；
# 其余成员（含 .js 与未知扩展名）一律按二进制流下发，避免成员名被浏览器当作 HTML 执行。
EPUB_STATIC_CONTENT_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
    ".ogg": "audio/ogg",
    ".otf": "font/otf",
    ".png": "image/png",
    ".txt": "text/plain; charset=utf-8",
    ".ttf": "font/ttf",
    ".wav": "audio/wav",
    ".webm": "video/webm",
    ".webp": "image/webp",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}
# 文档型成员需要保留可渲染类型，供仍直接加载章节的旧阅读器使用；沙箱 CSP 负责禁止脚本。
# .html/.htm 常包含非严格 HTML，使用 text/html 避免浏览器按 XML 严格解析报错；
# .xhtml 按 XHTML/XML 规范返回严格类型。两者都受沙箱 CSP 的 script-src 'none' 与
# sandbox（无 allow-scripts）约束，不能执行内嵌脚本。
# XML 系列文档不附带 charset：XML 解析器按 BOM 与文档内 encoding 声明（如 UTF-16）
# 决定编码，固定 charset=utf-8 会覆盖合法声明并导致章节解析失败。
EPUB_DOCUMENT_CONTENT_TYPES = {
    ".htm": "text/html; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".ncx": "application/x-dtbncx+xml",
    ".opf": "application/oebps-package+xml",
    ".svg": "image/svg+xml",
    ".xhtml": "application/xhtml+xml",
    ".xml": "application/xml",
}
EPUB_DEFAULT_CONTENT_TYPE = "application/octet-stream"
# 阅读器需要读取章节正文，因此不能改成附件或纯文本。沙箱关闭脚本、表单、弹窗与顶层跳转，
# 同时保留 allow-same-origin 让宿主阅读器继续访问 iframe 内容并注入样式。
EPUB_DOCUMENT_CSP = (
    "sandbox allow-same-origin; default-src 'none'; script-src 'none'; "
    "style-src 'self' 'unsafe-inline' data: blob:; img-src 'self' data: blob:; "
    "font-src 'self' data: blob:; media-src 'self' data: blob:; object-src 'none'; "
    "frame-src 'none'; base-uri 'none'; form-action 'none'"
)


def _epub_member_content_type(path):
    """返回 EPUB 成员的 (Content-Type, 是否需要沙箱 CSP)。"""
    ext = os.path.splitext(path)[1].lower()
    if ext in EPUB_DOCUMENT_CONTENT_TYPES:
        return EPUB_DOCUMENT_CONTENT_TYPES[ext], True
    if ext in EPUB_STATIC_CONTENT_TYPES:
        return EPUB_STATIC_CONTENT_TYPES[ext], False
    return EPUB_DEFAULT_CONTENT_TYPE, False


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


class ProgressHandler(BaseHandler):
    def get(self, id):
        book_id = int(id)
        path = ConvertService().get_path_progress(book_id)
        if not os.path.exists(path):
            raise web.HTTPError(404, reason="nothing")
        txt = open(path).read()

        # erase all settings values from txt content
        for hidden in CONF.values():
            if isinstance(hidden, str):
                txt.replace(hidden, "XXX")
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
                data = f.read()

        content_type, sandboxed = _epub_member_content_type(path)
        self.set_header("Content-Type", content_type)
        self.set_header("Content-Length", str(len(data)))
        # 阻止浏览器按内容嗅探把二进制或纯文本成员重新解释为 HTML。
        self.set_header("X-Content-Type-Options", "nosniff")
        if sandboxed:
            self.set_header("Content-Security-Policy", EPUB_DOCUMENT_CSP)
        self.write(data)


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
