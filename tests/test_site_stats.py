#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import contextlib
from unittest import mock

from tests.test_main import (
    ALL_VISIBLE_SYS_STATS,
    BID_AZW3,
    BID_EPUB,
    SYS_STAT_FIELDS,
    WITHOUT_BOOK1_AND_4_SYS_STATS,
    WITHOUT_BOOK1_SYS_STATS,
    TestApp,
    temporary_book_scope,
)
from tests.test_main import setUpModule as init
from webserver import main
from webserver.handlers.base import BaseHandler


def setUpModule():
    init()


class TestSiteStats(TestApp):
    def setUp(self):
        super().setUp()
        settings = mock.patch.dict(main.CONF, {"INVITE_MODE": False, "MAIN_PAGE_REQUIRE_LOGIN": False})
        settings.start()
        self.addCleanup(settings.stop)

    def get_stats(self, user_id=1):
        with mock.patch.object(BaseHandler, "user_id", return_value=user_id):
            response = self.json("/api/site/stats")
        self.assertEqual(response["err"], "ok")
        return response

    def assert_stats(self, user_id, expected):
        with self.subTest(user_id=user_id):
            response = self.get_stats(user_id)
            self.assertEqual({key: response[key] for key in SYS_STAT_FIELDS}, expected)
            self.assertRegex(response["mtime"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertEqual(
                set(response),
                {"err", "msg", "mtime", *SYS_STAT_FIELDS},
            )

    def test_returns_library_counts_without_user_or_site_config(self):
        response = self.get_stats(1)
        self.assertEqual({key: response[key] for key in SYS_STAT_FIELDS}, ALL_VISIBLE_SYS_STATS)
        self.assertRegex(response["mtime"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(set(response), {"err", "msg", "mtime", *SYS_STAT_FIELDS})

        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            user_info = self.json("/api/user/info")
        self.assertEqual(response["mtime"], user_info["sys"]["mtime"])
        for key in SYS_STAT_FIELDS:
            self.assertEqual(response[key], user_info["sys"][key])

    def test_repeated_requests_return_same_stats(self):
        first = self.get_stats(None)
        second = self.get_stats(None)
        self.assertEqual(first, second)

    def test_private_books_and_metadata_follow_visibility(self):
        # 书 1 独占其标签、作者、出版社与丛书；书 4 独有 AZW3 格式。
        with (
            temporary_book_scope(BID_EPUB, "private", collector_id=1),
            temporary_book_scope(BID_AZW3, "private", collector_id=2),
        ):
            self.assert_stats(None, WITHOUT_BOOK1_AND_4_SYS_STATS)
            self.assert_stats(3, WITHOUT_BOOK1_AND_4_SYS_STATS)
            self.assert_stats(2, WITHOUT_BOOK1_SYS_STATS)
            self.assert_stats(1, ALL_VISIBLE_SYS_STATS)

    def test_private_only_library_returns_zero_counts(self):
        book_ids = self.get_app().settings["cache"].all_book_ids()
        with contextlib.ExitStack() as scopes:
            for book_id in book_ids:
                scopes.enter_context(temporary_book_scope(book_id, "private", collector_id=2))
            for user_id in (None, 3):
                response = self.get_stats(user_id)
                self.assertEqual({key: response[key] for key in SYS_STAT_FIELDS}, {key: 0 for key in SYS_STAT_FIELDS})
                self.assertRegex(response["mtime"], r"^\d{4}-\d{2}-\d{2}$")
            for user_id in (1, 2):
                self.assert_stats(user_id, ALL_VISIBLE_SYS_STATS)

    def test_guest_requires_login_when_main_page_login_is_required(self):
        with mock.patch.dict(main.CONF, {"MAIN_PAGE_REQUIRE_LOGIN": True}):
            with mock.patch.object(BaseHandler, "user_id", return_value=None):
                response = self.json("/api/site/stats")
            self.assertEqual(response["err"], "user.need_login")
            self.assertNotIn("books", response)

            response = self.get_stats(1)
            self.assertEqual({key: response[key] for key in SYS_STAT_FIELDS}, ALL_VISIBLE_SYS_STATS)

    def test_invite_mode_blocks_uninvited_guest(self):
        with mock.patch.dict(main.CONF, {"INVITE_MODE": True}):
            with mock.patch.object(BaseHandler, "user_id", return_value=None):
                response = self.json("/api/site/stats")
        self.assertEqual(response["err"], "not_invited")
        self.assertNotIn("books", response)

    def test_reader_without_browse_permission_sees_zero_counts(self):
        with (
            mock.patch.object(BaseHandler, "user_id", return_value=1),
            mock.patch.object(BaseHandler, "can_view_books", return_value=False),
        ):
            response = self.json("/api/site/stats")
        self.assertEqual(response["err"], "ok")
        self.assertEqual({key: response[key] for key in SYS_STAT_FIELDS}, {key: 0 for key in SYS_STAT_FIELDS})
        self.assertRegex(response["mtime"], r"^\d{4}-\d{2}-\d{2}$")
