#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import re
import xml.etree.ElementTree as ET
from unittest import mock

from tests.test_main import BID_EPUB, TestApp, temporary_book_scope
from tests.test_main import setUpModule as init
from webserver import main
from webserver.handlers.base import BaseHandler


ATOM = "{http://www.w3.org/2005/Atom}"

PRIVATE_TAG = "百年孤独"
PRIVATE_TAG_2 = "魔幻现实主义"
PRIVATE_AUTHOR = "加西亚·马尔克斯"
PRIVATE_PUBLISHER = "南海出版公司"
PRIVATE_SERIES = "新经典文库：加西亚·马尔克斯作品"
SHARED_TAG = "经典"


def setUpModule():
    init()


class TestPrivateCategoryPrivacy(TestApp):
    def setUp(self):
        super().setUp()
        # 其他测试可能留下较小的阈值，这里固定配置以确保 OPDS 导航列出分类条目。
        settings = mock.patch.dict(
            main.CONF,
            {"OPDS_ENABLED": True, "INVITE_MODE": False, "opds_max_ungrouped_items": 100},
        )
        settings.start()
        self.addCleanup(settings.stop)

    def category_counts(self, meta):
        response = self.json("/api/%s" % meta)
        self.assertEqual(response["err"], "ok")
        return {item["name"]: item["count"] for item in response["items"]}

    def book_nav_tag_counts(self):
        response = self.json("/api/book/nav")
        self.assertEqual(response["err"], "ok")
        return {tag["name"]: tag["count"] for nav in response["navs"] for tag in nav["tags"]}

    def opds_nav_counts(self, which):
        response = self.fetch("/opds/nav/" + which.encode("utf-8").hex())
        self.assertEqual(response.code, 200)
        root = ET.fromstring(response.body)
        counts = {}
        for entry in root.findall(ATOM + "entry"):
            title = entry.findtext(ATOM + "title")
            content = entry.findtext(ATOM + "content") or ""
            match = re.match(r"\d+", content)
            if title is not None:
                counts[title] = int(match.group(0)) if match else 0
        return counts

    def assert_private_categories_hidden(self):
        tags = self.category_counts("tag")
        authors = self.category_counts("author")
        publishers = self.category_counts("publisher")
        series = self.category_counts("series")
        formats = self.category_counts("format")

        self.assertNotIn(PRIVATE_TAG, tags)
        self.assertNotIn(PRIVATE_TAG_2, tags)
        self.assertNotIn(PRIVATE_AUTHOR, authors)
        self.assertNotIn(PRIVATE_PUBLISHER, publishers)
        self.assertNotIn(PRIVATE_SERIES, series)
        self.assertEqual(tags[SHARED_TAG], 5)
        self.assertEqual(tags["外国文学"], 4)
        self.assertEqual(formats["EPUB"], 8)

        nav_tags = self.book_nav_tag_counts()
        self.assertNotIn(PRIVATE_TAG, nav_tags)
        self.assertEqual(nav_tags[SHARED_TAG], 5)

        opds_tags = self.opds_nav_counts("Ntags")
        opds_authors = self.opds_nav_counts("Nauthors")
        opds_publishers = self.opds_nav_counts("Npublisher")
        opds_series = self.opds_nav_counts("Nseries")
        self.assertNotIn(PRIVATE_TAG, opds_tags)
        self.assertNotIn(PRIVATE_AUTHOR, opds_authors)
        self.assertNotIn(PRIVATE_PUBLISHER, opds_publishers)
        self.assertNotIn(PRIVATE_SERIES, opds_series)
        self.assertEqual(opds_tags[SHARED_TAG], 5)

    def test_guest_and_other_user_cannot_see_private_categories(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            for user_id in (None, 2):
                with self.subTest(user_id=user_id), mock.patch.object(BaseHandler, "user_id", return_value=user_id):
                    self.assert_private_categories_hidden()

    def test_owner_and_admin_can_see_private_categories(self):
        for user_id in (2, 1):
            with self.subTest(user_id=user_id):
                with temporary_book_scope(BID_EPUB, "private", collector_id=2), mock.patch.object(
                    BaseHandler, "user_id", return_value=user_id
                ):
                    tags = self.category_counts("tag")
                    authors = self.category_counts("author")
                    publishers = self.category_counts("publisher")
                    series = self.category_counts("series")
                    formats = self.category_counts("format")
                    nav_tags = self.book_nav_tag_counts()
                    opds_tags = self.opds_nav_counts("Ntags")

                self.assertIn(PRIVATE_TAG, tags)
                self.assertEqual(tags[PRIVATE_TAG], 1)
                self.assertEqual(tags[SHARED_TAG], 6)
                self.assertIn(PRIVATE_AUTHOR, authors)
                self.assertIn(PRIVATE_PUBLISHER, publishers)
                self.assertIn(PRIVATE_SERIES, series)
                self.assertEqual(formats["EPUB"], 9)
                self.assertIn(PRIVATE_TAG, nav_tags)
                self.assertEqual(nav_tags[SHARED_TAG], 6)
                self.assertIn(PRIVATE_TAG, opds_tags)
                self.assertEqual(opds_tags[SHARED_TAG], 6)

    def test_author_alias_group_count_excludes_private_books(self):
        items = [
            {"id": 1, "name": "Alias", "count": 1},
            {"id": 2, "name": "Canonical", "count": 1},
        ]
        with (
            mock.patch.object(BaseHandler, "get_category_with_count", return_value=list(items)),
            mock.patch("webserver.handlers.meta.AliasService.author_mapping", return_value={"alias": "Canonical"}),
            mock.patch("webserver.handlers.meta.get_author_book_ids", return_value={1, 2}),
            mock.patch.object(BaseHandler, "_get_private_book_ids", return_value={2}),
        ):
            response = self.json("/api/author")
        self.assertEqual(response["err"], "ok")
        self.assertEqual(len(response["items"]), 1)
        self.assertEqual(response["items"][0]["name"], "Canonical")
        self.assertEqual(response["items"][0]["count"], 1)
