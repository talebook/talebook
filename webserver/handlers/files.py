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
from webserver.services.book_access_service import BookAccessService
from webserver.services.convert import ConvertService
from webserver.services.external_index import read_book_cover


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
            cover, updated = read_book_cover(self.db, self.session, id)
            if not cover:
                cover = self.default_cover
            self.set_header("Last-Modified", self.last_modified(updated or self.build_time))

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
    MAX_IMAGE_BYTES = 10 * 1024 * 1024
    PASSTHROUGH_HEADERS = ("cache-control", "etag", "last-modified")
    REJECTED_IMAGE_TYPES = ("image/svg+xml", "image/svg")

    def is_whitelist(self, host):
        from webserver.services.plugin_runtime import REGISTRY

        return REGISTRY.allows_image_proxy_host(host)

    @staticmethod
    def _get_header(headers, name):
        target = name.lower()
        for key, value in headers.items():
            if str(key).lower() == target:
                return value
        return None

    def _reject(self, status):
        self.set_status(status)
        self.set_header("Content-Type", "text/plain; charset=UTF-8")
        self.set_header("Cache-Control", "no-store")
        self.finish()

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
        r = None
        try:
            r = requests.get(safe_url, headers=headers, allow_redirects=False, timeout=10, stream=True)

            status_code = r.status_code
            if not isinstance(status_code, int) or not 200 <= status_code < 300:
                self._reject(404 if status_code == 404 else 502)
                return

            raw_content_type = self._get_header(r.headers, "content-type")
            content_type = str(raw_content_type or "").split(";", 1)[0].strip().lower()
            if not content_type.startswith("image/") or content_type in self.REJECTED_IMAGE_TYPES:
                self._reject(502)
                return

            body = bytearray()
            for chunk in r.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                if len(body) + len(chunk) > self.MAX_IMAGE_BYTES:
                    self._reject(502)
                    return
                body.extend(chunk)

            self.set_header("Content-Type", content_type)
            self.set_header("Content-Length", str(len(body)))
            self.set_header("X-Content-Type-Options", "nosniff")
            for key, value in r.headers.items():
                if str(key).lower() in self.PASSTHROUGH_HEADERS and value:
                    self.set_header(key, value)
            self.write(bytes(body))
        except requests.RequestException:
            if not self._finished:
                self._reject(502)
        finally:
            if r is not None:
                r.close()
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
        if not require_online_read_permission(self, book_id=book_id, unauthenticated_status=401):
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
        user = self.current_user
        if getattr(self, "inactive_user", None) is not None:
            raise web.HTTPError(403, reason=_("无权在线阅读，请先登录注册邮箱激活账号。"))
        guest_like = not user or demo_mode.is_demo_restricted(CONF, user)
        if guest_like:
            if not CONF["ALLOW_GUEST_READ"] and not BookAccessService.share_read_granted(self, bid):
                return self.redirect("/login")
        elif user.can_read():
            if not user.is_active():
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
