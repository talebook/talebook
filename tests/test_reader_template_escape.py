#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

"""Reader templates must escape user-controlled metadata and allow only expected scripts."""

from pathlib import Path
from unittest import mock

import pytest

from webserver.handlers.base import BaseHandler


ROOT = Path(__file__).resolve().parents[1]
RESOURCE_PATH = str(ROOT / "webserver/resources")
XSS_TITLE = "</title><script>alert(1)</script>"
ESCAPED_TITLE = "&lt;/title&gt;&lt;script&gt;alert(1)&lt;/script&gt;"


def template_env():
    handler = BaseHandler.__new__(BaseHandler)
    return BaseHandler.create_template_loader(handler, RESOURCE_PATH)


def render(template_name, **context):
    return template_env().get_template(template_name).render(**context)


def assert_escaped(html):
    assert XSS_TITLE not in html
    assert ESCAPED_TITLE in html


def test_template_loader_enables_autoescape():
    env = template_env()
    assert env.autoescape is True or env.autoescape("book/creader.html")


def test_creader_escapes_book_title_and_keeps_json_literal_intact():
    reader_user_json = '{"id": 1, "nickname": "读者"}'
    html = render(
        "book/creader.html",
        book={"id": 7, "title": XSS_TITLE, "timestamp": 1700000000},
        RES="",
        BASE_PATH="",
        epub_dir="/get/extract/7",
        is_ready=True,
        CANDLE_READER_VERSION="v1",
        reader_user_json=reader_user_json,
        audiobook_edition_id=None,
        csp_nonce="nonce-creader",
    )

    assert_escaped(html)
    assert f"const READER = {reader_user_json}" in html
    assert 'nonce="nonce-creader"' in html


def test_readium_escapes_book_title_and_marks_inline_script():
    html = render(
        "book/readium.html",
        book={"id": 7, "title": XSS_TITLE, "timestamp": 1700000000},
        RES="",
        BASE_PATH="",
        IMG="",
        epub_dir="/get/extract/7",
        is_ready=True,
        static_url=lambda path: "/static/" + path,
        csp_nonce="nonce-readium",
    )

    assert_escaped(html)
    assert html.count('nonce="nonce-readium"') == 2


def test_readest_error_escapes_title_message_and_error():
    html = render(
        "book/readest_error.html",
        book={"id": 7, "title": XSS_TITLE},
        message='<b>转换 "失败"</b>',
        error="<img src=x onerror=alert(1)>",
    )

    assert_escaped(html)
    assert "<b>转换" not in html
    assert "<img src=x onerror=alert(1)>" not in html
    assert "&lt;b&gt;转换" in html
    assert "&lt;img src=x onerror=alert(1)&gt;" in html


def test_explicit_escape_filter_is_not_double_escaped():
    html = render(
        "book/comic-reader.html",
        LANGUAGE="zh-CN",
        book={"id": 7, "title": "A <B> & C"},
        READER_VERSION="v1",
        BASE_PATH="",
        messages={
            key: f"<{key}>"
            for key in (
                "default_error",
                "invalid_response",
                "session_expired",
                "request_failed",
                "invalid_manifest",
                "progress_unsaved",
                "image_error",
                "reader_error",
                "loading",
                "load_error",
                "retry",
                "back",
                "close",
            )
        },
    )

    assert "A &lt;B&gt; &amp; C" in html
    assert "&amp;lt;" not in html


def test_wap_autoescape_block_is_not_double_escaped():
    html = render(
        "wap.html",
        page="welcome",
        title="Welcome",
        site_title="Talebook & Friends",
        language="en",
        current_user=None,
        action="/login",
        message="A & B <C>",
        error=None,
        translate=lambda text: text,
        public_url=lambda path: path,
        xsrf_form_html=lambda: '<input name="_xsrf" value="token">',
    )

    assert "A &amp; B &lt;C&gt;" in html
    assert "&amp;amp;" not in html
    assert '<input name="_xsrf" value="token">' in html


def test_online_comic_reader_json_messages_are_not_html_escaped():
    messages = {
        "title": "漫画 <1>",
        "reader": "reader",
        "loading": "loading",
        "retry": "retry",
        "back": "back",
        "refresh": "refresh",
    }
    html = render(
        "book/online-comic-reader.html",
        LANGUAGE="zh-CN",
        BASE_PATH="",
        READER_VERSION="v1",
        reader_messages=messages,
    )

    assert '"title": "' in html
    assert "\\u003c1\\u003e" in html
    assert "&#34;" not in html


@pytest.mark.parametrize("viewer", ["creader.html", "readium.html", "epubjs.html"])
def test_render_epub_sets_nonce_csp_for_reader_templates(viewer):
    from webserver.handlers.book import BookRead

    handler = object.__new__(BookRead)
    headers = {}
    handler.set_header = lambda name, value: headers.__setitem__(name, value)
    handler._reader_user_json = lambda: '{"id": 1, "nickname": "测试"}'
    handler.html_page = mock.Mock(return_value="rendered")

    result = BookRead.render_epub(handler, {"id": 7, "title": XSS_TITLE}, True, None, viewer)

    assert result == "rendered"
    template, context = handler.html_page.call_args.args
    assert template == "book/" + viewer
    nonce = context["csp_nonce"]
    assert nonce
    csp = headers["Content-Security-Policy"]
    assert f"script-src 'self' 'nonce-{nonce}'" in csp
    assert "object-src 'none'" in csp
    assert "frame-ancestors 'self'" in csp


def test_render_epub_allows_configured_static_host_in_reader_csp():
    from types import SimpleNamespace

    from webserver.handlers.book import BookRead

    handler = object.__new__(BookRead)
    headers = {}
    handler.set_header = lambda name, value: headers.__setitem__(name, value)
    handler._reader_user_json = lambda: '{"id": 1, "nickname": "测试"}'
    handler.html_page = mock.Mock(return_value="rendered")
    handler.cdn_url = "https://cdn.example"
    handler.request = SimpleNamespace(protocol="https")

    with mock.patch.dict("webserver.handlers.book.CONF", {"static_host": "cdn.example"}):
        result = BookRead.render_epub(handler, {"id": 7, "title": "Book"}, True, None, "readium.html")

    assert result == "rendered"
    csp = headers["Content-Security-Policy"]
    assert "script-src 'self' 'nonce-" in csp and " blob: https://cdn.example" in csp
    assert "style-src 'self' 'unsafe-inline' blob: https://fonts.googleapis.com https://cdn.example" in csp
    assert "img-src 'self' data: blob: https: http: https://cdn.example" in csp


def test_readest_error_csp_blocks_scripts():
    from webserver.handlers.book import READEST_ERROR_CSP

    assert READEST_ERROR_CSP.startswith("default-src 'none'")
    assert "script-src" not in READEST_ERROR_CSP
