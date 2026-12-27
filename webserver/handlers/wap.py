"""Server-rendered library pages for browsers without JavaScript."""

import re
from collections import defaultdict
from urllib.parse import urlencode

from bs4 import BeautifulSoup
from calibre.utils.localization import calibre_langcode_to_name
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
from webserver.handlers.meta import get_author_book_ids
from webserver.handlers.user import SignIn, SignOut, Welcome
from webserver.i18n import _, get_language
from webserver.models import ReadingState
from webserver.services.aliases import AliasService, normalize_alias
from webserver.services.metadata_search import simplified_search_key


CONF = loader.get_settings()
PAGE_SIZE = 20
BOOK_ID_PATTERN = r"[0-9]{1,18}"
BROWSE_VIEWS = {
    "categories": ("tags", "分类", "全部标签"),
    "authors": ("authors", "作者", "全部作者"),
    "languages": ("languages", "语言", "全部语言"),
}
PERSONAL_VIEWS = {
    "reading": (ReadingState.read_state, ReadingState.read_date, "在读书籍", "在读"),
    "favorites": (ReadingState.favorite, ReadingState.favorite_date, "我的收藏", "收藏"),
    "wants": (ReadingState.wants, ReadingState.wants_date, "我的书架", "书架"),
}
SEARCH_FIELDS = {
    "title": ("title", "书名"),
    "author": ("authors", "作者"),
    "isbn": ("isbn", "ISBN"),
    "comments": ("comments", "简介"),
}


def query_url(path, **params):
    query = urlencode({key: value for key, value in params.items() if value})
    return f"{path}?{query}" if query else path


def catalog_url(view="", **params):
    return query_url(f"/wap/{view}", **params)


def book_url(book_id, **params):
    return query_url(f"/wap/book/{book_id}", **params)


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
        view = self.path_args[0] if self.path_args else ""
        self.redirect(
            query_url("/wap/invite", **self.catalog_context(view))
            if view in BROWSE_VIEWS or view in PERSONAL_VIEWS
            else "/wap/invite"
        )
        raise web.Finish()

    def catalog_context(self, view=None):
        if view is None:
            view = self.get_query_argument("view", "")
        view = view if view in BROWSE_VIEWS or view in PERSONAL_VIEWS else ""
        scope = self.get_query_argument("scope", "")
        return {
            "q": self.get_query_argument("q", ""),
            "start": self.get_argument_start(),
            "view": view,
            "value": self.get_query_argument("value", "") if view in BROWSE_VIEWS else "",
            "scope": scope if scope in SEARCH_FIELDS else "",
        }

    def render_page(self, page, title, *, full_url="/", header_login="/wap/login", **kwargs):
        self.render(
            "wap.html",
            page=page,
            title=title,
            site_title=CONF["site_title"],
            language=get_language(),
            translate=_,
            full_url=full_url,
            header_login=header_login,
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
        view = self.path_args[0] if self.path_args else ""
        if not self.current_user and (view in PERSONAL_VIEWS or CONF.get("MAIN_PAGE_REQUIRE_LOGIN", False)):
            params = self.catalog_context(view) if view in PERSONAL_VIEWS else {}
            self.redirect(query_url("/wap/login", **params))
            raise web.Finish()


class WapLibrary(WapCatalog, SearchBook):
    def paging(self, context, total):
        start = context["start"]
        return {
            "previous": catalog_url(**(context | {"start": max(0, start - PAGE_SIZE)})) if start else None,
            "following": catalog_url(**(context | {"start": start + PAGE_SIZE})) if start + PAGE_SIZE < total else None,
            "page_count": (total + PAGE_SIZE - 1) // PAGE_SIZE,
            "page_number": start // PAGE_SIZE + 1 if start < total else None,
        }

    def browse_entries(self, view, hidden):
        field, _, _ = BROWSE_VIEWS[view]
        aliases = AliasService(self.session).author_mapping() if view == "authors" else {}
        grouped = defaultdict(set)
        for item_id, name in self.cache.get_id_map(field).items():
            if not name:
                continue
            ids = set(self.cache.books_for_field(field, item_id)) - hidden
            if ids:
                canonical = aliases.get(normalize_alias(name), name) if aliases else name
                grouped[canonical].update(ids)
        entries = [(self.browse_label(view, name), len(ids), catalog_url(view, value=name)) for name, ids in grouped.items()]
        return sorted(entries, key=lambda entry: (-entry[1], entry[0].casefold(), entry[0], entry[2]))

    @staticmethod
    def browse_label(view, value):
        return (calibre_langcode_to_name(value) or value) if view == "languages" else value

    def browse_ids(self, view, value):
        if view == "authors":
            try:
                names = AliasService(self.session).get_author_group(value)["names"]
            except ValueError:
                return set()
            return get_author_book_ids(self, names)
        field, _, _ = BROWSE_VIEWS[view]
        item_id = self.cache.get_item_id(field, value)
        return self.cache.books_for_field(field, item_id) if item_id is not None else set()

    def personal_ids(self, view):
        flag, updated, _title, _label = PERSONAL_VIEWS[view]
        records = (
            self.session.query(ReadingState.book_id)
            .filter(ReadingState.reader_id == self.user_id(), flag == 1)
            .order_by(updated.desc(), ReadingState.book_id.desc())
        )
        return [book_id for (book_id,) in records]

    async def search_ids(self, keyword, scope):
        if not scope:
            return await self.find_ids(keyword)
        field, _ = SEARCH_FIELDS[scope]
        escaped = keyword.replace("\\", "\\\\").replace('"', '\\"')
        return sorted(await self.search_library(f'{field}:"{escaped}"'), reverse=True)

    async def get(self, view=""):
        context = self.catalog_context(view)
        keyword, start, value, scope = (context[key] for key in ("q", "start", "value", "scope"))
        hidden = self._get_private_book_ids()
        if view in BROWSE_VIEWS and not value:
            entries = self.browse_entries(view, hidden)
            if keyword:
                key = simplified_search_key if self.use_simplified_keywords(keyword) else str.casefold
                needle = key(keyword)
                entries = [entry for entry in entries if needle in key(entry[0])]
            self.render_page(
                "browse",
                _(BROWSE_VIEWS[view][2]),
                entries=entries[start : start + PAGE_SIZE],
                keyword=keyword,
                action=catalog_url(view),
                header_login=query_url("/wap/login", **context),
                **self.paging(context, len(entries)),
            )
            return

        matches = await self.search_ids(keyword, scope) if keyword else None
        if view in PERSONAL_VIEWS:
            title = _(PERSONAL_VIEWS[view][2])
            available = self.cache.all_book_ids() - hidden
            if matches is not None:
                available = available.intersection(matches)
            visible_ids = [book_id for book_id in self.personal_ids(view) if book_id in available]
        else:
            selected = self.browse_ids(view, value) if view in BROWSE_VIEWS else None
            if selected is None:
                title = _("搜索结果") if keyword else _("书库")
                ids = matches if matches is not None else self.books_by_id()
            else:
                title = _("搜索结果") if keyword else self.browse_label(view, value)
                ids = (
                    [book_id for book_id in matches if book_id in selected]
                    if matches is not None
                    else sorted(selected, reverse=True)
                )
            visible_ids = [book_id for book_id in ids if book_id not in hidden]
        page_ids = visible_ids[start : start + PAGE_SIZE]
        books = self.get_books(ids=page_ids, check_permission=False) if page_ids else []
        books_by_id = {book["id"]: book for book in books}
        home = not view and not keyword
        self.render_page(
            "library",
            title,
            books=[(books_by_id[book_id], book_url(book_id, **context)) for book_id in page_ids if book_id in books_by_id],
            keyword=keyword,
            total=len(visible_ids),
            home=home,
            action=catalog_url(view),
            value=value,
            scope=scope,
            search_fields=[(key, _(label)) for key, (_field, label) in SEARCH_FIELDS.items()],
            filter_label=_(BROWSE_VIEWS[view][1]) if value else None,
            filter_value=self.browse_label(view, value) if value else None,
            clear_filter=catalog_url(q=keyword, scope=scope) if value else None,
            browse_navigation=[(catalog_url(key), _(label)) for key, (_field, label, _title) in BROWSE_VIEWS.items()],
            personal_navigation=[
                (catalog_url(key), _(label)) for key, (_flag, _date, _title, label) in PERSONAL_VIEWS.items()
            ],
            full_url=query_url("/search", name=keyword) if keyword else "/",
            header_login=query_url("/wap/login", **context),
            **self.paging(context, len(visible_ids)),
        )


class WapBook(WapCatalog):
    def get(self, book_id):
        self.show_book(book_id)

    def show_book(self, book_id, error=None):
        book = self.get_book_or_404(book_id)
        book_id = book["id"]
        context = self.catalog_context()
        login_url = query_url("/wap/login", book_id=book_id, **context)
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
            back=catalog_url(**context),
            back_label=_("返回搜索结果") if context["q"] else _("返回书单"),
            verify_url=query_url("/wap/verify", **context),
            login_url=login_url,
            header_login=login_url,
            full_url=f"/book/{book_id}",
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
        self.redirect(book_url(book_id, **self.catalog_context()), status=303)


class WapLogin(WapHandler, SignIn):
    def return_book_id(self):
        book_id = self.get_query_argument("book_id", "")
        return book_id if re.fullmatch(BOOK_ID_PATTERN, book_id) else None

    def show_form(self, error=None):
        book_id = self.return_book_id()
        context = self.catalog_context()
        if self.current_user and not error:
            self.redirect(book_url(book_id, **context) if book_id else catalog_url(**context))
            return
        action = query_url("/wap/login", book_id=book_id, **context)
        self.render_form("login", _("登录"), action=action, fallback="/login", error=error)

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
        context = self.catalog_context()
        self.redirect(book_url(book_id, **context) if book_id else catalog_url(**context), status=303)


class WapInvite(WapHandler, Welcome):
    def show_form(self, error=None):
        self.render_form(
            "welcome",
            _("请输入访问码"),
            action=query_url("/wap/invite", **self.catalog_context()),
            fallback="/welcome",
            error=error,
            message=CONF["INVITE_MESSAGE"],
        )

    def get(self):
        if not self.need_invited() or self.invited_code_is_ok():
            self.redirect(catalog_url(**self.catalog_context()))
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
        self.redirect(catalog_url(**self.catalog_context()), status=303)


class WapLogout(WapHandler, SignOut):
    SUPPORTED_METHODS = ("POST",)

    def post(self):
        self.check_xsrf_cookie()
        self.sign_out()
        self.redirect("/wap/", status=303)


def routes():
    return [
        (r"/wap/?", WapLibrary),
        (r"/wap/(categories|authors|languages|reading|favorites|wants)/?", WapLibrary),
        (r"/wap/book/([0-9]{1,18})", WapBook),
        (r"/wap/login", WapLogin),
        (r"/wap/invite", WapInvite),
        (r"/wap/verify", WapVerify),
        (r"/wap/logout", WapLogout),
    ]
