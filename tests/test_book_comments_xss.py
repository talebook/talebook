#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""书籍简介 XSS 回归测试。

``book.comments`` 允许 Calibre 常见 HTML，但写入与输出都必须经过白名单清洗，
避免存储型 XSS 进入前端 ``v-html``。
"""

import json
import urllib.parse
from types import SimpleNamespace
from unittest import TestCase

from tests.test_main import BID_EPUB, TestWithUserLogin
from tests.test_main import setUpModule as init
from webserver.utils import SimpleBookFormatter, sanitize_book_comments


PAYLOAD = (
    "<p>正常简介 <strong>加粗</strong> 与 <em>斜体</em><br>换行</p>"
    '<img src=x onerror="alert(1)">'
    '<svg onload="alert(2)"><circle /></svg>'
    "<script>alert(3)</script>"
    '<iframe src="https://evil.example"></iframe>'
    '<a href="javascript:alert(4)" onclick="alert(5)">危险链接</a>'
    '<a href="https://example.com/book?x=1&amp;y=2" onclick="alert(6)">安全链接</a>'
)


def setUpModule():
    init()


class TestSanitizeBookComments(TestCase):
    def test_strips_dangerous_payloads(self):
        cleaned = sanitize_book_comments(PAYLOAD)

        for forbidden in (
            "<img",
            "<svg",
            "<script",
            "<iframe",
            "onerror",
            "onload",
            "onclick",
            "javascript:",
            "alert(",
        ):
            self.assertNotIn(forbidden, cleaned)

    def test_preserves_normal_calibre_html(self):
        cleaned = sanitize_book_comments(PAYLOAD)

        self.assertIn("<p>", cleaned)
        self.assertIn("<strong>加粗</strong>", cleaned)
        self.assertIn("<em>斜体</em>", cleaned)
        self.assertIn("<br", cleaned)
        self.assertIn('<a href="https://example.com/book?x=1&amp;y=2"', cleaned)
        self.assertIn("正常简介", cleaned)
        self.assertIn("危险链接", cleaned)
        self.assertIn("安全链接", cleaned)

    def test_plain_text_and_entities_are_not_double_escaped(self):
        self.assertEqual(sanitize_book_comments("冰与火的魔法故事"), "冰与火的魔法故事")
        self.assertEqual(
            sanitize_book_comments("&lt;b&gt;不是标签&lt;/b&gt; &amp; &nbsp;"),
            "&lt;b&gt;不是标签&lt;/b&gt; &amp; \xa0",
        )
        self.assertEqual(sanitize_book_comments(""), "")
        self.assertEqual(sanitize_book_comments(None), "")

    def test_formatter_sanitizes_stored_comments(self):
        book = {
            "id": 1,
            "title": "测试书籍",
            "rating": 0,
            "authors": ["作者"],
            "tags": [],
            "timestamp": __import__("datetime").datetime(2026, 1, 1, 12, 0, 0),
            "comments": PAYLOAD,
        }
        formatted = SimpleBookFormatter(book, "", "").format()

        self.assertNotIn("<img", formatted["comments"])
        self.assertNotIn("<svg", formatted["comments"])
        self.assertNotIn("<script", formatted["comments"])
        self.assertNotIn("onerror", formatted["comments"])
        self.assertIn("<p>", formatted["comments"])
        self.assertIn("<strong>加粗</strong>", formatted["comments"])

    def test_save_service_metadata_sanitizes_online_description(self):
        from webserver.services.booksource.save_service import _build_metadata

        detail = SimpleNamespace(
            title="在线书籍",
            authors=["作者"],
            description=PAYLOAD,
            categories=[],
        )
        mi = _build_metadata(detail)

        self.assertNotIn("<img", mi.comments)
        self.assertNotIn("<script", mi.comments)
        self.assertNotIn("onerror", mi.comments)
        self.assertIn("<p>", mi.comments)
        self.assertIn("<strong>加粗</strong>", mi.comments)


class TestBookCommentsXssApi(TestWithUserLogin):
    def test_edit_sanitizes_comments_and_detail_response_is_safe(self):
        legacy = self._app.settings["legacy"]
        cache = self._app.settings["cache"]
        original_mi = cache.get_metadata(BID_EPUB)
        original_comments = original_mi.comments
        try:
            result = self.json(
                f"/api/book/{BID_EPUB}/edit",
                method="POST",
                body=json.dumps({"comments": PAYLOAD}),
            )
            self.assertEqual(result["err"], "ok")

            stored = cache.get_metadata(BID_EPUB).comments
            self.assertNotIn("<img", stored)
            self.assertNotIn("<svg", stored)
            self.assertNotIn("<script", stored)
            self.assertNotIn("onerror", stored)
            self.assertIn("<p>", stored)
            self.assertIn("<strong>加粗</strong>", stored)

            detail = self.json(f"/api/book/{BID_EPUB}")["book"]["comments"]
            self.assertNotIn("<img", detail)
            self.assertNotIn("<svg", detail)
            self.assertNotIn("<script", detail)
            self.assertNotIn("onerror", detail)
            self.assertIn("<p>", detail)
        finally:
            original_mi.comments = original_comments
            legacy.set_metadata(BID_EPUB, original_mi)

    def test_historical_stored_payload_is_sanitized_in_detail_and_list(self):
        legacy = self._app.settings["legacy"]
        cache = self._app.settings["cache"]
        original_mi = cache.get_metadata(BID_EPUB)
        original_comments = original_mi.comments
        title = original_mi.title
        try:
            stored_mi = cache.get_metadata(BID_EPUB)
            stored_mi.comments = PAYLOAD
            legacy.set_metadata(BID_EPUB, stored_mi)

            detail = self.json(f"/api/book/{BID_EPUB}")["book"]["comments"]
            listing = self.json("/api/search?name=" + urllib.parse.quote(title))["books"]
            card = next(book for book in listing if book["id"] == BID_EPUB)["comments"]
            for rendered in (detail, card):
                self.assertNotIn("<img", rendered)
                self.assertNotIn("<svg", rendered)
                self.assertNotIn("<script", rendered)
                self.assertNotIn("onerror", rendered)
                self.assertIn("<p>", rendered)
        finally:
            restored_mi = cache.get_metadata(BID_EPUB)
            restored_mi.comments = original_comments
            legacy.set_metadata(BID_EPUB, restored_mi)
