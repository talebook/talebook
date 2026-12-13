"""Server-rendered library pages for browsers without JavaScript."""

import re
from urllib.parse import urlencode

from bs4 import BeautifulSoup
from tornado import web

from webserver import loader, utils
from webserver.handlers.base import BaseHandler
from webserver.handlers.book import SearchBook, book_download_denial
from webserver.handlers.captcha import (
    book_captcha_enabled,
    check_captcha,
    generate_image_captcha,
    has_book_captcha_grant,
    issue_book_captcha_grant,
)
from webserver.handlers.user import SignIn, SignOut, Welcome
from webserver.i18n import _, get_language


CONF = loader.get_settings()
PAGE_SIZE = 20
BOOK_ID_PATTERN = r"[0-9]{1,18}"


def catalog_query(keyword, start):
    query = {}
    if keyword:
        query["q"] = keyword
    if start:
        query["start"] = start
    return "?" + urlencode(query) if query else ""


def catalog_url(keyword, start):
    return "/wap/" + catalog_query(keyword, start)


def book_url(book_id, keyword="", start=0):
    return f"/wap/book/{book_id}" + catalog_query(keyword, start)


def download_links(book_id, formats):
    return [(fmt.upper(), f"/api/book/{book_id}.{fmt.lower()}") for fmt in formats]


class WapHandler(BaseHandler):
    def set_default_headers(self):
        self.set_header("Cache-Control", "private, no-store")
        self.set_header("X-Content-Type-Options", "nosniff")
        self.set_header(
            "Content-Security-Policy",
            "default-src 'none'; img-src data:; style-src 'unsafe-inline'; form-action 'self'; "
            "base-uri 'none'; frame-ancestors 'none'",
        )

    def should_be_installed(self):
        if CONF.get("installed") is False:
            self.set_status(503)
            self.render_page("notice", _("请先完成安装"))
            raise web.Finish()

    def send_error_of_not_invited(self):
        self.redirect("/wap/invite")
        raise web.Finish()

    def render_page(self, page, title, **kwargs):
        self.render(
            "wap.html",
            page=page,
            title=title,
            site_title=CONF["site_title"],
            language=get_language(),
            translate=_,
            book_url=book_url,
            xsrf_form_html=self.xsrf_form_html,
            **kwargs,
        )

    def render_form(self, scene, title, *, action, fallback, error=None, **values):
        requires_captcha = book_captcha_enabled(scene)
        image = None
        if requires_captcha:
            if CONF.get("CAPTCHA_PROVIDER") != "image":
                self.render_page("notice", title, fallback=fallback)
                return
            image = generate_image_captcha(self)["image"]
        self.render_page(scene, title, action=action, image=image, error=error, **values)


class WapCatalog(WapHandler):
    def prepare(self):
        super().prepare()
        if CONF.get("MAIN_PAGE_REQUIRE_LOGIN", False) and not self.current_user:
            self.redirect("/wap/login")
            raise web.Finish()


class WapLibrary(WapCatalog, SearchBook):
    async def get(self):
        keyword = self.get_query_argument("q", "")
        start = self.get_argument_start()
        ids = await self.find_ids(keyword) if keyword else self.books_by_id()
        hidden = self._get_private_book_ids()
        visible_ids = [book_id for book_id in ids if book_id not in hidden]
        page_ids = visible_ids[start : start + PAGE_SIZE]
        books = self.get_books(ids=page_ids, check_permission=False) if page_ids else []
        books_by_id = {book["id"]: book for book in books}
        downloads = {}
        if books and not book_download_denial(self) and not book_captcha_enabled("download"):
            downloads = {
                book["id"]: download_links(
                    book["id"], (fmt for fmt in book.get("available_formats", []) if book.get(f"fmt_{fmt.lower()}"))
                )
                for book in books
            }
        self.render_page(
            "library",
            _("搜索结果") if keyword else _("书库"),
            books=[books_by_id[book_id] for book_id in page_ids if book_id in books_by_id],
            downloads=downloads,
            keyword=keyword,
            start=start,
            previous=catalog_url(keyword, max(0, start - PAGE_SIZE)) if start else None,
            following=catalog_url(keyword, start + PAGE_SIZE) if start + PAGE_SIZE < len(visible_ids) else None,
        )


class WapBook(WapCatalog):
    def get(self, book_id):
        self.show_book(book_id)

    def show_book(self, book_id, error=None):
        book = self.get_book_or_404(book_id)
        book_id = book["id"]
        keyword = self.get_query_argument("q", "")
        start = self.get_argument_start()
        details = utils.BookFormatter(self, book).format(with_files=True)
        download_list = download_links(book_id, (file["format"] for file in details["files"]))
        denial = book_download_denial(self)
        image = None
        if download_list and not denial and book_captcha_enabled("download"):
            if CONF.get("CAPTCHA_PROVIDER") == "image" and not has_book_captcha_grant(self, book_id, "download"):
                image = generate_image_captcha(self)["image"]
        self.render_page(
            "book",
            details["title"],
            book_id=book_id,
            author=details["author"],
            description=BeautifulSoup(details["comments"], "html.parser").get_text(" ", strip=True),
            downloads=download_list,
            denial=denial,
            image=image,
            error=error,
            back=catalog_url(keyword, start),
            verify_url="/wap/verify" + catalog_query(keyword, start),
        )


class WapVerify(WapBook):
    SUPPORTED_METHODS = ("POST",)

    def post(self):
        self.check_xsrf_cookie()
        book_id = self.get_body_argument("book_id", "")
        if not re.fullmatch(BOOK_ID_PATTERN, book_id):
            raise web.HTTPError(400)
        book_id = self.get_book_or_404(book_id)["id"]
        if book_download_denial(self):
            raise web.HTTPError(403)
        if book_captcha_enabled("download"):
            if CONF.get("CAPTCHA_PROVIDER") != "image":
                raise web.HTTPError(403)
            valid, message = check_captcha(self, "download")
            if not valid:
                self.set_status(403)
                self.show_book(book_id, error=message)
                return
            issue_book_captcha_grant(self, book_id, "download")
        keyword = self.get_query_argument("q", "")
        self.redirect(book_url(book_id, keyword, self.get_argument_start()), status=303)


class WapLogin(WapHandler, SignIn):
    def return_book_id(self):
        book_id = self.get_query_argument("book_id", "")
        return book_id if re.fullmatch(BOOK_ID_PATTERN, book_id) else None

    def show_form(self, error=None):
        book_id = self.return_book_id()
        if self.current_user and not error:
            self.redirect(book_url(book_id) if book_id else "/wap/")
            return
        query = f"?book_id={book_id}" if book_id else ""
        self.render_form("login", _("登录"), action="/wap/login" + query, fallback="/login", error=error)

    def get(self):
        self.show_form()

    def post(self):
        self.check_xsrf_cookie()
        result = self.sign_in()
        if result["err"] != "ok":
            self.set_status(403)
            self.show_form(error=result["msg"])
            return
        book_id = self.return_book_id()
        self.redirect(book_url(book_id) if book_id else "/wap/", status=303)


class WapInvite(WapHandler, Welcome):
    def show_form(self, error=None):
        self.render_form(
            "welcome",
            _("请输入访问码"),
            action="/wap/invite",
            fallback="/welcome",
            error=error,
            message=CONF["INVITE_MESSAGE"],
        )

    def get(self):
        if not self.need_invited() or self.invited_code_is_ok():
            self.redirect("/wap/")
            return
        self.show_form()

    def post(self):
        self.check_xsrf_cookie()
        if self.need_invited() and not self.invited_code_is_ok():
            result = self.submit_invite_code()
            if result["err"] != "ok":
                self.set_status(403)
                self.show_form(error=result["msg"])
                return
        self.redirect("/wap/", status=303)


class WapLogout(WapHandler, SignOut):
    SUPPORTED_METHODS = ("POST",)

    def post(self):
        self.check_xsrf_cookie()
        self.sign_out()
        self.redirect("/wap/", status=303)


def routes():
    return [
        (r"/wap/?", WapLibrary),
        (r"/wap/book/([0-9]{1,18})", WapBook),
        (r"/wap/login", WapLogin),
        (r"/wap/invite", WapInvite),
        (r"/wap/verify", WapVerify),
        (r"/wap/logout", WapLogout),
    ]
