"""Exercise the plain HTML entry points and existing book download handler over HTTP."""

from http.cookies import SimpleCookie
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit

from bs4 import BeautifulSoup

from tests.test_main import BID_EPUB, TestApp, get_db, temporary_book_scope
from tests.test_main import setUpModule as init
from webserver import models
from webserver.handlers.base import BaseHandler
from webserver.handlers.wap import CONF


def setUpModule():
    init()


class TestWap(TestApp):
    def setUp(self):
        super().setUp()
        config = mock.patch.dict(CONF, {"MAIN_PAGE_REQUIRE_LOGIN": False, "CAPTCHA_PROVIDER": ""})
        config.start()
        self.addCleanup(config.stop)
        self.cookies = SimpleCookie()

    def request(self, path, **kwargs):
        headers = {"Cookie": "; ".join(f"{key}={cookie.coded_value}" for key, cookie in self.cookies.items() if cookie.value)}
        response = self.fetch(path, headers=headers, follow_redirects=False, **kwargs)
        for header in response.headers.get_list("Set-Cookie"):
            self.cookies.load(header)
        return response

    def page(self, path, **kwargs):
        response = self.request(path, **kwargs)
        self.assertEqual(response.code, 200, response.body)
        self.assertIn("text/html", response.headers["Content-Type"])
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        html = BeautifulSoup(response.body, "html.parser", from_encoding="utf-8")
        self.assertIsNone(html.find("script"))
        return html

    def submit(self, form, **fields):
        token = form.select_one("input[name=_xsrf]")["value"]
        return self.request(form["action"], method="POST", body=urlencode({"_xsrf": token, **fields}))

    def test_public_search_detail_and_download(self):
        with mock.patch.dict(CONF, {"ALLOW_GUEST_DOWNLOAD": True}):
            catalog = self.page("/wap")
            search = catalog.select_one("form[method=get]")
            self.assertEqual(search["action"], "/wap/")
            self.assertIsNotNone(search.select_one("input[name=q]"))

            results = self.page(search["action"] + "?" + urlencode({"q": "百年孤独"}))
            book = results.select_one(f'a[href^="/wap/book/{BID_EPUB}?"]')
            self.assertIsNotNone(book)
            epub_path = f"/api/book/{BID_EPUB}.epub"
            for page in (catalog, results):
                self.assertIsNone(page.select_one('a[href^="/api/book/"]'))
            detail = self.page(book["href"])
            self.assertEqual(detail.h1.get_text(strip=True), book["aria-label"])
            self.assertIsNotNone(detail.select_one('a[href^="/wap/?q="]'))
            link = detail.select_one(f'a[href="{epub_path}"]')
            download = self.request(link["href"])
            self.assertEqual(download.code, 200)
            self.assertTrue(download.headers["Content-Disposition"].startswith("attachment;"))
            self.assertTrue(download.body.startswith(b"PK"))

            with mock.patch("webserver.base_path.BASE_PATH", "/shelf"):
                self.assertIsNotNone(self.page(f"/wap/book/{BID_EPUB}").select_one(f'a[href="/shelf{epub_path}"]'))

    def test_navigation_and_visible_metadata_browsing(self):
        home = self.page("/wap/")
        nav = {link["href"] for link in home.select("main .quick a")}
        self.assertEqual(nav, {"/wap/categories", "/wap/authors", "/wap/languages"})
        cases = (("categories", "百年孤独", "百年孤独"), ("authors", "加西亚·马尔克斯", "马尔克斯"), ("languages", "zho", ""))
        for view, value, query in cases:
            with self.subTest(view=view):
                path = f"/wap/{view}"
                index = self.page(path + "?" + urlencode({"q": query}))
                self.assertEqual(index.select_one('form[method="get"]')["action"], path)
                listing_link = path + "?" + urlencode({"value": value})
                self.assertIsNotNone(index.select_one(f'a[href="{listing_link}"]'))
                books = self.page(listing_link)
                self.assertEqual(books.select_one('input[name="value"]')["value"], value)
                self.assertIsNotNone(books.select_one(f'a[href^="/wap/book/{BID_EPUB}?"]'))
                self.assertIsNone(books.select_one('a[href^="/api/book/"]'))

        with temporary_book_scope(BID_EPUB, "private", collector_id=2):
            for view, value, query in cases[:2]:
                path = f"/wap/{view}"
                listing_link = path + "?" + urlencode({"value": value})
                self.assertIsNone(self.page(path + "?" + urlencode({"q": query})).select_one(f'a[href="{listing_link}"]'))
                self.assertIsNone(self.page(listing_link).select_one(f'a[href^="/wap/book/{BID_EPUB}?"]'))

    def test_scoped_search_pagination_and_detail_return(self):
        with mock.patch("webserver.handlers.wap.PAGE_SIZE", 1):
            params = {"value": "zho", "q": "的", "scope": "comments"}
            first = self.page("/wap/languages?" + urlencode(params))
            self.assertEqual(first.select_one("select option[selected]")["value"], "comments")
            second_url = first.select_one("a[rel=next]")["href"]
            self.assertEqual(urlsplit(second_url).path, "/wap/languages")
            self.assertEqual(parse_qs(urlsplit(second_url).query), {key: [value] for key, value in (params | {"start": "1"}).items()})
            second = self.page(second_url)
            self.assertIsNotNone(second.select_one("a[rel=prev]"))
            detail = self.page(second.select_one('a[href^="/wap/book/"]')["href"])
            self.assertIsNotNone(detail.select_one(f'a[href="{second_url}"]'))
        isbn = self.page("/wap/?q=9787544253994&scope=isbn")
        self.assertIsNotNone(isbn.select_one(f'a[href^="/wap/book/{BID_EPUB}?"]'))
        self.assertIsNone(self.page("/wap/?q=9787544253994&scope=title").select_one('a[href^="/wap/book/"]'))

    def test_personal_lists_require_login_and_use_current_reader(self):
        reader = models.Reader(id=622_010, username="wap-list", name="WAP reader", email="list@example.invalid", active=True)
        reader.set_secure_password("form-test-password")
        db = get_db()
        records = []
        for book_id, user_id in ((1, reader.id), (2, reader.id), (3, 1), (999_999, reader.id)):
            state = models.ReadingState(book_id, user_id)
            state.set_read_state(1)
            state.set_favorite(True)
            state.set_wants(True)
            records.append(state)
        db.add_all([reader, *records])
        db.commit()

        def cleanup():
            for state in records:
                db.delete(state)
            db.delete(reader)
            db.commit()

        self.addCleanup(cleanup)
        for view in ("reading", "favorites", "wants"):
            response = self.request(f"/wap/{view}")
            self.assertEqual(response.headers["Location"], f"/wap/login?view={view}")
        form = self.page("/wap/login?view=reading").select_one("main form")
        response = self.submit(form, username="wap-list", password="form-test-password")
        self.assertEqual(response.headers["Location"], "/wap/reading")

        with mock.patch("webserver.handlers.wap.PAGE_SIZE", 1):
            for view in ("reading", "favorites", "wants"):
                listing = self.page(f"/wap/{view}?reader_id=1")
                links = {link["href"] for link in self.page("/wap/").select("main .quick a")}
                self.assertIn(f"/wap/{view}", links)
                self.assertIsNotNone(listing.select_one('a[href^="/wap/book/2?"]'))
                second = self.page(listing.select_one("a[rel=next]")["href"])
                self.assertIsNotNone(second.select_one(f'a[href^="/wap/book/{BID_EPUB}?"]'))
                self.assertIsNone(second.select_one("a[rel=next]"))

        with temporary_book_scope(2, "private", collector_id=1):
            listing = self.page("/wap/reading")
            self.assertIsNone(listing.select_one('a[href^="/wap/book/2?"]'))
            self.assertIsNotNone(listing.select_one(f'a[href^="/wap/book/{BID_EPUB}?"]'))

    def test_full_version_link_preserves_book_or_keyword_under_site_prefix(self):
        with mock.patch("webserver.base_path.BASE_PATH", "/shelf"):
            def full_link(path):
                return self.page(path).select_one(".wap-top > a:nth-of-type(2)")["href"]

            self.assertEqual(full_link("/wap/"), "/shelf/")
            self.assertEqual(full_link("/wap/authors?q=A"), "/shelf/")
            search = "/wap/languages?" + urlencode({"q": "孤独", "start": 20, "value": "zho", "scope": "title"})
            self.assertEqual(full_link(search), "/shelf/search?" + urlencode({"name": "孤独"}))
            self.assertEqual(full_link(f"/wap/book/{BID_EPUB}?q=old&start=20"), f"/shelf/book/{BID_EPUB}")

    def test_pagination_preserves_keyword_and_site_prefix(self):
        with mock.patch("webserver.handlers.wap.PAGE_SIZE", 2):
            with mock.patch("webserver.base_path.BASE_PATH", "/shelf"):
                first = self.page("/wap/?q=A")
                self.assertEqual(len(first.select("main li")), 2)
                following = first.select_one("a[rel=next]")["href"]
                self.assertEqual(following, "/shelf/wap/?q=A&start=2")
                second = self.page(following.removeprefix("/shelf"))
                self.assertEqual(second.select_one("a[rel=prev]")["href"], "/shelf/wap/?q=A")
                self.assertNotEqual(first.select_one("main li").text, second.select_one("main li").text)
                self.assertEqual(second.select_one("form[method=get]")["action"], "/shelf/wap/")
                self.assertIsNotNone(second.select_one('a[href^="/shelf/wap/book/"]'))

    def test_private_book_is_hidden_until_authorized(self):
        path = f"/wap/book/{BID_EPUB}"
        with mock.patch.dict(CONF, {"ALLOW_GUEST_DOWNLOAD": True}), temporary_book_scope(BID_EPUB, "private", collector_id=2):
            for user_id in (None, 9876):
                with mock.patch.object(BaseHandler, "user_id", return_value=user_id):
                    for url in ("/wap/", "/wap/?q=A"):
                        catalog = self.page(url)
                        self.assertIsNone(catalog.select_one(f'a[href^="{path}?"]'))
                        self.assertIsNone(catalog.select_one(f'a[href="{path}"]'))
                        self.assertIsNone(catalog.select_one(f'a[href^="/api/book/{BID_EPUB}."]'))
                    self.assertEqual(self.request(path).code, 404)
            for user_id in (2, 1):
                with mock.patch.object(BaseHandler, "user_id", return_value=user_id):
                    self.assertIsNotNone(self.page("/wap/").select_one(f'a[href="{path}"]'))
                    self.assertIsNotNone(self.page(path).h1)

    def test_guest_download_requires_login_and_returns_to_detail(self):
        user = models.Reader(id=622_000, username="wap-test", name="WAP reader", email="wap@example.invalid", active=True)
        user.set_secure_password("form-test-password")
        db = get_db()
        db.add(user)
        db.commit()
        self.addCleanup(lambda: (db.delete(user), db.commit()))

        with mock.patch.dict(CONF, {"ALLOW_GUEST_DOWNLOAD": False}):
            self.assertIsNone(self.page("/wap/").select_one('a[href^="/api/book/"]'))
            path = f"/wap/book/{BID_EPUB}"
            detail = self.page(path)
            self.assertIsNone(detail.select_one('a[href^="/api/book/"]'))
            login_url = detail.select_one('a[href*="book_id="]')["href"]
            form = self.page(login_url).select_one("main form")
            self.assertEqual(self.request(login_url, method="POST", body="").code, 403)

            response = self.submit(form, username="wap-test", password="form-test-password")
            self.assertEqual(response.code, 303, response.body)
            self.assertEqual(response.headers["Location"], path)
            detail = self.page(path)
            download_link = detail.select_one('a[href$=".epub"]')
            self.assertIsNotNone(download_link, detail.get_text(" ", strip=True))
            download_url = download_link["href"]
            self.assertEqual(self.request(download_url).code, 200)
            self.assertEqual(self.submit(detail.select_one('form[action="/wap/logout"]')).code, 303)
            self.assertIsNone(self.page(path).select_one('a[href$=".epub"]'))

    def test_home_login_setting_guards_catalog_and_details(self):
        with mock.patch.dict(CONF, {"MAIN_PAGE_REQUIRE_LOGIN": True}):
            for path in ("/wap/", "/wap/?q=A", "/wap/categories", "/wap/authors", "/wap/languages", f"/wap/book/{BID_EPUB}"):
                response = self.request(path)
                self.assertEqual(response.code, 302)
                self.assertEqual(response.headers["Location"], "/wap/login")
            self.assertIsNotNone(self.page("/wap/login").select_one("input[type=password]"))

    def test_access_code_form_uses_the_existing_grant(self):
        with mock.patch.dict(CONF, {"INVITE_MODE": True, "INVITE_CODE": "wap-allowed"}):
            self.assertEqual(self.request("/wap/").headers["Location"], "/wap/invite")
            listing = "/wap/languages?q=A&value=zho&scope=title"
            invitation = self.request(listing).headers["Location"]
            self.assertEqual(urlsplit(invitation).path, "/wap/invite")
            form = self.page(invitation).select_one("main form")
            self.assertEqual(self.submit(form, invite_code="wrong").code, 403)
            allowed = self.submit(form, invite_code="wap-allowed")
            self.assertEqual(allowed.code, 303)
            self.assertEqual(allowed.headers["Location"], listing)
            self.assertIsNotNone(self.page("/wap/").select_one("input[name=q]"))

    def test_image_verification_unlocks_only_the_requested_download(self):
        config = {"ALLOW_GUEST_DOWNLOAD": True, "CAPTCHA_PROVIDER": "image", "CAPTCHA_ENABLE_FOR_DOWNLOAD": True}
        captcha = {"image": "data:image/png;base64,AA==", "code": "ABCD", "captcha_id": "test"}
        with mock.patch.dict(CONF, config):
            self.assertIsNone(self.page("/wap/").select_one('a[href^="/api/book/"]'))
            with mock.patch("webserver.handlers.captcha.ImageCaptchaProvider.generate", return_value=captcha):
                path = f"/wap/book/{BID_EPUB}"
                book = self.page(path)
                self.assertIsNone(book.select_one('a[href$=".epub"]'))
                form = book.select_one('form[action="/wap/verify"]')
                self.assertEqual(self.submit(form, book_id=BID_EPUB, captcha_code="BAD").code, 403)
                response = self.submit(form, book_id=BID_EPUB, captcha_code="ABCD")
                self.assertEqual(response.code, 303, response.body)
                detail = self.page(response.headers["Location"])
                url = detail.select_one('a[href$=".epub"]')["href"]
                self.assertEqual(self.request(url).code, 200)
                self.assertEqual(self.request("/api/book/2.txt").code, 302)

    def test_no_results_escapes_the_search_value(self):
        keyword = '<img src=x onerror="bad">'
        page = self.page("/wap/?" + urlencode({"q": keyword}))
        self.assertEqual(page.select_one("input[name=q]")["value"], keyword)
        self.assertIsNone(page.find("img"))

    def test_wap_paths_are_proxied_by_each_nginx_config(self):
        repo = Path(__file__).resolve().parents[1]
        for config in (
            "conf/nginx/dev.conf",
            "conf/nginx/server-side-render.conf",
            "conf/nginx/talebook.conf",
            "docker/windows/nginx.conf",
        ):
            self.assertIn("wap(?:/|$)", (repo / config).read_text(encoding="utf-8"))
