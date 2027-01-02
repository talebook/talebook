#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

"""Reader templates expose the interface language, allow zoom and announce async states."""

from pathlib import Path
from unittest import mock

import pytest

from webserver.handlers.base import BaseHandler


ROOT = Path(__file__).resolve().parents[1]
RESOURCE_PATH = str(ROOT / "webserver/resources")


def template_env():
    handler = BaseHandler.__new__(BaseHandler)
    return BaseHandler.create_template_loader(handler, RESOURCE_PATH)


def render(template_name, **context):
    return template_env().get_template(template_name).render(**context)


def test_render_epub_passes_current_interface_language_for_every_viewer():
    from webserver.handlers.book import BookRead

    for viewer in ("creader.html", "readium.html", "epubjs.html"):
        with mock.patch("webserver.handlers.book.get_language", return_value="en-US"):
            handler = object.__new__(BookRead)
            handler.set_header = lambda name, value: None
            handler._reader_user_json = lambda: "null"
            handler.html_page = mock.Mock(return_value="rendered")
            BookRead.render_epub(handler, {"id": 7, "title": "Book"}, True, None, viewer)

        _template, context = handler.html_page.call_args.args
        assert context["LANGUAGE"] == "en-US"


@pytest.mark.parametrize(
    "template_name",
    [
        "book/creader.html",
        "book/readium.html",
        "book/epubjs.html",
        "book/readest_error.html",
    ],
)
def test_reader_templates_use_requested_document_language(template_name):
    context = {
        "LANGUAGE": "ru-RU",
        "book": {"id": 7, "title": "Book", "timestamp": 1700000000},
        "RES": "",
        "BASE_PATH": "",
        "IMG": "",
        "epub_dir": "/get/extract/7",
        "is_ready": True,
        "CANDLE_READER_VERSION": "v1",
        "reader_user_json": "null",
        "audiobook_edition_id": None,
        "csp_nonce": "nonce",
        "static_url": lambda path: "/static/" + path,
        "message": "message",
        "error": "error",
    }
    html = render(template_name, **context)
    assert '<html lang="ru-RU">' in html


@pytest.mark.parametrize(
    "template_name",
    [
        "book/creader.html",
        "book/readium.html",
        "book/epubjs.html",
        "book/comic-reader.html",
        "book/online-comic-reader.html",
    ],
)
def test_reader_templates_do_not_block_browser_zoom(template_name):
    template = (ROOT / "webserver/resources" / template_name).read_text(encoding="utf-8")
    assert "user-scalable=no" not in template
    assert "maximum-scale=1" not in template


def test_creader_installs_key_guard_and_live_conversion_status():
    html = render(
        "book/creader.html",
        LANGUAGE="zh-CN",
        book={"id": 7, "title": "Book", "timestamp": 1700000000},
        RES="",
        BASE_PATH="",
        epub_dir="/get/extract/7",
        is_ready=False,
        CANDLE_READER_VERSION="v1",
        reader_user_json="null",
        audiobook_edition_id=None,
        csp_nonce="nonce-creader",
    )

    assert 'src="/static/reader-key-guard.js"' in html
    assert 'id="converting"' in html
    assert 'role="status"' in html
    assert 'aria-live="polite"' in html
    assert 'class="spinner" aria-hidden="true"' in html
    assert "setAttribute('role', 'alert')" in html

    guard = (ROOT / "app/public/static/reader-key-guard.js").read_text(encoding="utf-8")
    assert "contenteditable" in guard
    assert '[role="dialog"]' in guard
    assert "stopImmediatePropagation" in guard
