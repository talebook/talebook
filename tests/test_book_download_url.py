#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Regression tests for malformed book download URLs."""

from tests.test_main import BID_EPUB, TestWithUserLogin, get_db
from tests.test_main import setUpModule as init
from webserver.models import Item


def setUpModule():
    init()


class TestBookDownloadUrl(TestWithUserLogin):
    def test_malformed_download_urls_return_404(self):
        paths = (
            f"/api/book/{BID_EPUB}.epub.extra",
            f"/api/book/{BID_EPUB}.a.b",
            f"/api/book/{BID_EPUB}..epub",
            f"/api/book/{BID_EPUB}.epub/extra",
        )
        for path in paths:
            with self.subTest(path=path):
                response = self.fetch(path)
                self.assertEqual(response.code, 404)

    def test_malformed_download_url_does_not_record_download_count(self):
        before = get_db().query(Item).filter(Item.book_id == BID_EPUB).one().count_download

        response = self.fetch(f"/api/book/{BID_EPUB}.epub.extra")

        self.assertEqual(response.code, 404)
        after = get_db().query(Item).filter(Item.book_id == BID_EPUB).one().count_download
        self.assertEqual(after, before)
