#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""TB-671：在线书源接口客户端 URL 同源校验与 SSRF 回归测试。"""

import json
from types import SimpleNamespace
from unittest import mock
from urllib.parse import quote as Q

import pytest

from tests.test_booksource_admin import CSS_SOURCE
from tests.test_booksource_engine import FakeResponse, FakeSession, text
from tests.test_main import TestWithUserLogin, get_db
from tests.test_main import setUpModule as init
from webserver import models
from webserver.plugins.runtime.safe_http import EndpointPolicyError, SafeHttpClient
from webserver.plugins.source import venera
from webserver.services.booksource import BookSource
from webserver.services.booksource.engine import BookSourceEngine
from webserver.services.booksource.url_policy import validate_source_url


def setUpModule():
    init()


def test_validate_source_url_accepts_same_origin_and_relative_paths():
    assert validate_source_url("/book/1001", "http://x.com") == "http://x.com/book/1001"
    assert validate_source_url("http://x.com/c/1", "http://x.com") == "http://x.com/c/1"
    assert validate_source_url("http://x.com:80/c/1", "http://x.com") == "http://x.com:80/c/1"
    assert validate_source_url("https://x.com/c/1", "https://x.com/") == "https://x.com/c/1"
    assert validate_source_url("/explore/{{page}}.html", "http://x.com") == "http://x.com/explore/{{page}}.html"
    raw = 'http://x.com/s,{"method":"POST"}'
    assert validate_source_url(raw, "http://x.com") == raw


@pytest.mark.parametrize(
    "url",
    [
        "",
        "http://127.0.0.1:8080/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/",
        "http://192.168.1.1/",
        "http://[::1]/",
        "//evil.example/x",
        "https://x.com/book",
        "http://x.com:8080/book",
        "http://x.com.evil.example/book",
        "http://user:pass@x.com/book",
        "http://x.com\\@127.0.0.1/book",
        "file:///etc/passwd",
        "gopher://x.com/",
        "@js:baseUrl + '/x'",
        "http://x.com/<js>1</js>",
        "http://x.com/{{java.ajax('http://x.com')}}",
    ],
)
def test_validate_source_url_rejects_foreign_or_unsafe_targets(url):
    with pytest.raises(EndpointPolicyError):
        validate_source_url(url, "http://x.com")


def test_default_engine_session_is_ssrf_protected():
    engine = BookSourceEngine(BookSource(CSS_SOURCE))
    assert isinstance(engine.session, SafeHttpClient)


def test_engine_rejects_client_urls_before_any_network_call():
    session = FakeSession({})
    engine = BookSourceEngine(BookSource(CSS_SOURCE), session=session)

    for call in (
        lambda: engine.book_info("http://127.0.0.1:8080/admin"),
        lambda: engine.toc("http://169.254.169.254/latest/meta-data/"),
        lambda: engine.content("http://192.168.1.10/chapter"),
        lambda: engine.explore("//evil.example/list"),
        lambda: engine.explore("@js:'http://127.0.0.1/'"),
    ):
        with pytest.raises(EndpointPolicyError):
            call()

    assert session.calls == []


def test_engine_still_resolves_same_origin_relative_paths():
    session = FakeSession({"/book/1001": text("bookinfo.html")})
    engine = BookSourceEngine(BookSource(CSS_SOURCE), session=session)
    detail = engine.book_info("/book/1001")
    assert detail.name == "剑来"
    assert session.calls == [("GET", "http://x.com/book/1001")]


class _RedirectSession(FakeSession):
    """对 /redirect 返回 302，记录真正发出的请求 URL。"""

    def __init__(self, redirect_to):
        super().__init__({})
        self.redirect_to = redirect_to

    @staticmethod
    def resolver(host, port, **kwargs):
        if host in ("127.0.0.1", "169.254.169.254"):
            return [(2, 1, 6, "", (host, port or 80))]
        return [(2, 1, 6, "", ("93.184.216.34", port or 443))]

    def request(self, method, url, data=None, headers=None, timeout=None, **kwargs):
        self.calls.append((str(method).upper(), url))
        if url.endswith("/redirect"):
            response = FakeResponse("", url)
            response.status_code = 302
            response.headers = {"Location": self.redirect_to}
            return response
        return FakeResponse(text("content.html"), url)


@pytest.mark.parametrize("target", ["http://127.0.0.1:8080/admin", "http://169.254.169.254/latest/meta-data/"])
def test_engine_blocks_redirect_to_internal_target(target):
    session = _RedirectSession(target)
    engine = BookSourceEngine(BookSource(CSS_SOURCE), session=SafeHttpClient(session=session))
    with pytest.raises(EndpointPolicyError):
        engine.content("http://x.com/redirect")
    assert session.calls == [("GET", "http://x.com/redirect")]


def test_safe_http_client_allows_same_host_https_upgrade_redirect():
    session = _RedirectSession("https://x.com/final")
    response = SafeHttpClient(session=session).get("http://x.com/redirect")
    assert response.status_code == 200
    assert session.calls == [("GET", "http://x.com/redirect"), ("GET", "https://x.com/final")]


def test_same_host_https_upgrade_does_not_allow_later_downgrade():
    class _Session(_RedirectSession):
        def __init__(self):
            super().__init__("")

        def request(self, method, url, data=None, headers=None, timeout=None, **kwargs):
            self.calls.append((str(method).upper(), url))
            target = {
                "http://x.com/start": "https://x.com/middle",
                "https://x.com/middle": "http://x.com/downgrade",
            }.get(url)
            if target:
                response = FakeResponse("", url)
                response.status_code = 302
                response.headers = {"Location": target}
                return response
            return FakeResponse(text("content.html"), url)

    session = _Session()
    with pytest.raises(EndpointPolicyError):
        SafeHttpClient(session=session).get("http://x.com/start")
    assert session.calls == [("GET", "http://x.com/start"), ("GET", "https://x.com/middle")]


def test_safe_http_client_rejects_cross_host_redirect():
    session = _RedirectSession("https://evil.example/final")
    with pytest.raises(EndpointPolicyError):
        SafeHttpClient(session=session).get("http://x.com/redirect")
    assert session.calls == [("GET", "http://x.com/redirect")]


class TestNetworkSsrfHandlers(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        session = get_db()
        session.query(models.BookSourceModel).delete()
        session.commit()
        source = models.BookSourceModel(CSS_SOURCE)
        source.save()
        self.sid = source.id

    def _fake(self):
        return FakeSession(
            {
                "/search": text("search.html"),
                "/toc": text("toc.html"),
                "/c/1": text("content.html"),
                "/book/1001": text("bookinfo.html"),
            }
        )

    @mock.patch("webserver.services.booksource.engine.build_session")
    def test_all_url_endpoints_reject_internal_targets_without_network_calls(self, m_session):
        fake = FakeSession({})
        m_session.return_value = fake
        for url in ("http://127.0.0.1:8080/admin", "http://169.254.169.254/latest/meta-data/"):
            responses = [
                self.json("/api/book-sources/book?source_id=%d&book_url=%s" % (self.sid, Q(url))),
                self.json("/api/book-sources/toc?source_id=%d&toc_url=%s" % (self.sid, Q(url))),
                self.json("/api/book-sources/content?source_id=%d&chapter_url=%s" % (self.sid, Q(url))),
                self.json("/api/book-sources/browse?source_id=%d&url=%s" % (self.sid, Q(url))),
            ]
            for response in responses:
                self.assertEqual(response["err"], "params.invalid", response)
                self.assertNotIn("127.0.0.1", response["msg"])
                self.assertNotIn("169.254.169.254", response["msg"])
        self.assertEqual(fake.calls, [])

    @mock.patch("webserver.services.booksource.engine.build_session")
    def test_private_source_target_is_blocked_before_network_call(self, m_session):
        session = get_db()
        session.query(models.BookSourceModel).delete()
        session.commit()
        source = models.BookSourceModel({**CSS_SOURCE, "bookSourceUrl": "http://127.0.0.1:8080"})
        source.save()
        fake = FakeSession({})
        fake.resolver = lambda host, port, **kwargs: [(2, 1, 6, "", ("127.0.0.1", port or 80))]
        m_session.return_value = fake

        response = self.json("/api/book-sources/book?source_id=%d&book_url=%s" % (source.id, Q("http://127.0.0.1:8080/admin")))
        self.assertEqual(response["err"], "params.invalid")
        self.assertNotIn("127.0.0.1", response["msg"])
        self.assertEqual(fake.calls, [])

    @mock.patch("webserver.services.booksource.engine.build_session")
    def test_redirect_to_internal_target_is_blocked_without_internal_request(self, m_session):
        fake = _RedirectSession("http://127.0.0.1:8080/admin")
        m_session.return_value = fake
        response = self.json("/api/book-sources/content?source_id=%d&chapter_url=%s" % (self.sid, Q("http://x.com/redirect")))
        self.assertEqual(response["err"], "params.invalid")
        self.assertNotIn("127.0.0.1", response["msg"])
        self.assertEqual(fake.calls, [("GET", "http://x.com/redirect")])

    @mock.patch("webserver.services.booksource.engine.build_session")
    def test_save_rejects_internal_url_before_task_creation(self, m_session):
        from webserver.services.background_service import BackgroundService
        from webserver.services.booksource.save_service import SaveOnlineBookService

        fake = FakeSession({})
        m_session.return_value = fake
        source_key = "legado:%d" % self.sid
        book_url = "http://169.254.169.254/latest/meta-data/"
        body = json.dumps({"source_id": source_key, "book_url": book_url, "fmt": "txt"})
        response = self.json("/api/book-sources/save", method="POST", body=body)
        self.assertEqual(response["err"], "params.invalid")
        self.assertNotIn("169.254.169.254", response["msg"])
        tag = SaveOnlineBookService.make_tag(1, source_key, book_url)
        self.assertIsNone(BackgroundService().get_task_by_tag(tag))
        self.assertEqual(fake.calls, [])

    @mock.patch("webserver.services.source_catalog.SourceCatalogService.read")
    def test_browse_maps_endpoint_policy_failure_to_params_invalid(self, m_read):
        m_read.side_effect = EndpointPolicyError("Endpoint resolves to a non-public address 127.0.0.1")
        response = self.json("/api/book-sources/browse?source_id=%d&url=%s" % (self.sid, Q("/explore")))
        self.assertEqual(response["err"], "params.invalid")
        self.assertNotIn("127.0.0.1", response["msg"])

    @mock.patch("webserver.services.booksource.engine.build_session")
    def test_same_origin_flows_still_work(self, m_session):
        m_session.return_value = self._fake()
        book = self.json("/api/book-sources/book?source_id=%d&book_url=%s" % (self.sid, Q("/book/1001")))
        self.assertEqual(book["err"], "ok")
        self.assertEqual(book["book"]["name"], "剑来")
        toc = self.json("/api/book-sources/toc?source_id=%d&book_url=%s" % (self.sid, Q("/book/1001")))
        self.assertEqual(toc["err"], "ok")
        self.assertEqual(len(toc["chapters"]), 3)
        content = self.json("/api/book-sources/content?source_id=%d&chapter_url=%s" % (self.sid, Q("http://x.com/c/1")))
        self.assertEqual(content["err"], "ok")
        self.assertIn("正文第一段", content["content"])


class TestOnlineComicPagesSsrf(TestWithUserLogin):
    def get_source(self, *_args, **_kwargs):
        return SimpleNamespace(plugin_key=venera.PLUGIN_ID, key="plugin:1")

    def pages(self, chapter_url):
        source_patch = mock.patch(
            "webserver.handlers.network_library.NetworkBaseHandler.get_source",
            side_effect=self.get_source,
        )
        with source_patch:
            return self.json("/api/book-sources/comic/pages?source_id=plugin:1&chapter_url=%s" % Q(chapter_url))

    def test_comic_pages_rejects_url_like_chapter_identifier(self):
        for chapter_url in ("http://127.0.0.1:8080/admin", "http://169.254.169.254/latest/meta-data/"):
            response = self.pages(chapter_url)
            self.assertEqual(response["err"], "params.invalid", response)
            self.assertNotIn("127.0.0.1", response["msg"])
            self.assertNotIn("169.254.169.254", response["msg"])

    @mock.patch("webserver.services.source_catalog.SourceCatalogService.read")
    def test_comic_pages_maps_endpoint_policy_error_to_params_invalid(self, m_read):
        m_read.side_effect = EndpointPolicyError("Endpoint resolves to a non-public address 127.0.0.1")
        response = self.pages("AAAA")
        self.assertEqual(response["err"], "params.invalid")
        self.assertNotIn("127.0.0.1", response["msg"])

    @mock.patch("webserver.services.source_catalog.SourceCatalogService.read")
    def test_comic_pages_maps_invalid_chapter_identifier_to_params_invalid(self, m_read):
        m_read.side_effect = venera.VeneraInvalidChapter("漫画章节标识无效")
        response = self.pages("AAAA")
        self.assertEqual(response["err"], "params.invalid")

    @mock.patch("webserver.services.source_catalog.SourceCatalogService.read")
    def test_comic_pages_keeps_script_and_runtime_failures_visible(self, m_read):
        m_read.side_effect = venera.VeneraUnsupported("Venera 源脚本摘要不匹配，请管理员检查源版本")
        response = self.pages("AAAA")
        self.assertEqual(response["err"], "venera.unsupported")
        self.assertNotEqual(response["err"], "params.invalid")
