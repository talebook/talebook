#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import asyncio
import base64
import contextlib
import datetime
import json
import logging
import os
import shutil
import sys
import tempfile
import time
import unittest
import urllib
from email import message_from_string
from pathlib import Path
from unittest import mock

from tornado import testing, web


testdir = Path(__file__).resolve().parent.as_posix()
projdir = os.path.realpath(testdir + "/../../")
sys.path.append(projdir)

import webserver.handlers.base
import webserver.handlers.book
from webserver import loader, main, models  # nosq: E402
from webserver.handlers.base import BaseHandler


_app = None
_mock_user = None
_mock_mail = None
_mock_service_async_mode = None

"""
1	EPUB	440912	Bai Nian Gu Du - Jia Xi Ya  Ma Er Ke Si
2	TXT	298421	Man Man Zi You Lu - Unknown
3	MOBI	2662851	An Tu Sheng Tong Hua - An Tu Sheng
4	AZW3	344989	Mai Ken Xi Fang Fa (Jing Guan Tu Shu De Ch - Ai Sen _La Sai Er (Ethan M.Rasiel)
5	PDF	6127496	E Yu Pa Pa Ya Yi Pa Pa - Unknown
6	EPUB	324726	Tang Shi San Bai Shou - Wei Zhi
"""
BID_EPUB = 1
BID_TXT = 2
BID_MOBI = 3
BID_AZW3 = 4
BID_PDF = 5
BIDS = list(range(1, 6))


def setup_server():
    global _app
    # copy new db
    shutil.copyfile(testdir + "/cases/users.db", testdir + "/library/users.db")
    shutil.copyfile(testdir + "/cases/metadata.db", testdir + "/library/metadata.db")

    # set env
    main.options.with_library = testdir + "/library/"
    main.CONF["scan_upload_path"] = testdir + "/cases/"
    main.CONF["ALLOW_GUEST_PUSH"] = False
    main.CONF["ALLOW_GUEST_DOWNLOAD"] = False
    main.CONF["upload_path"] = "/tmp/"
    main.CONF["html_path"] = "/tmp/"
    main.CONF["settings_path"] = "/tmp/"
    main.CONF["progress_path"] = "/tmp/"
    main.CONF["extract_path"] = "/tmp/"
    main.CONF["nuxt_env_path"] = "/tmp/.env.text"
    main.CONF["installed"] = True
    main.CONF["INVITE_MODE"] = False
    main.CONF["user_database"] = "sqlite:///%s/library/users.db" % testdir
    main.CONF["ALLOW_REGISTER"] = True
    main.CONF["BOOKSOURCE_RESUME_PENDING_CHECK_ON_START"] = False  # 测试不触发启动时的后台书源体检
    main.CONF["AUDIOBOOK_PATH"] = testdir + "/library/audiobooks"
    main.CONF["AUDIOBOOK_RUNNER_ENABLED"] = False
    # main.CONF["db_engine_args"] = {"echo": True}
    if _app is None:
        _app = main.make_app()
        models.Base.metadata.create_all(_app.settings["SessionMaker"].kw["bind"])


def setup_mock_user():
    global _mock_user
    _mock_user = mock.patch.object(BaseHandler, "user_id", return_value=1)


def setup_mock_sendmail():
    global _mock_mail
    _mock_mail = mock.patch("calibre.utils.smtp.sendmail", return_value="Yo")


def setup_mock_service():
    global _mock_service_async_mode
    _mock_service_async_mode = mock.patch("webserver.services.AsyncService.async_mode")


def get_db():
    session = _app.settings["ScopedSession"]
    # handler 使用独立 session 后，测试 session 需结束当前事务（释放快照与写锁），
    # 才能读到 handler 刚提交的数据；未显式 commit 的脏改动也会被清掉，
    # 因此测试中通过本 session 修改数据后必须立即 commit
    session.rollback()
    return session


@contextlib.contextmanager
def enabled_builtin_plugin(plugin_key):
    """Temporarily enable one built-in plugin for tests that exercise its runtime path."""
    from webserver.models import PluginInstallation
    from webserver.services.plugin_runtime import ensure_runtime_installations, grant_declared_permissions_if_missing

    session = get_db()
    ensure_runtime_installations(session, main.CONF)
    installation = session.query(PluginInstallation).filter(PluginInstallation.plugin_key == plugin_key).one()
    original_enabled = installation.enabled
    original_status = installation.status
    installation.enabled = True
    installation.status = "active"
    grant_declared_permissions_if_missing(session, installation, 1)
    session.commit()
    try:
        yield
    finally:
        session = get_db()
        installation = session.get(PluginInstallation, installation.id)
        installation.enabled = original_enabled
        installation.status = original_status
        session.commit()


def Q(s):
    if not isinstance(s, str):
        s = str(s)
    return urllib.parse.quote(s.encode("UTF-8"))


@contextlib.contextmanager
def temporary_static_host(host):
    original_static_host = main.CONF["static_host"]
    main.CONF["static_host"] = host
    try:
        yield
    finally:
        main.CONF["static_host"] = original_static_host


@contextlib.contextmanager
def temporary_book_scope(book_id, scope, collector_id=1):
    session = get_db()
    item = session.query(models.Item).filter(models.Item.book_id == book_id).first()
    created = item is None
    if created:
        item = models.Item()
        item.book_id = book_id
        session.add(item)
    original_scope = item.scope
    original_collector_id = item.collector_id
    item.scope = scope
    item.collector_id = collector_id
    session.commit()

    try:
        yield
    finally:
        session = get_db()
        item = session.query(models.Item).filter(models.Item.book_id == book_id).first()
        if created:
            session.delete(item)
        else:
            item.scope = original_scope
            item.collector_id = original_collector_id
        session.commit()


class FakeHandler(BaseHandler):
    def __init__(h):
        h.request = h
        h.request.headers = {}
        h.request.remote_ip = "1.2.3.4"
        h.request.protocol = "http"
        h.rsp_headers = {}
        h._headers = h.rsp_headers
        h.rsp = None
        h.cookie = {}
        h._finished = False
        h.session = get_db()

    def write(self, rsp):
        self.rsp = rsp

    def finish(self):
        self._finished = True
        return None

    def set_header(self, k, v):
        self.rsp_headers[k] = v

    def set_secure_cookie(self, k, v):
        self.cookie[k] = v


class TestApp(testing.AsyncHTTPTestCase):
    def get_app(self):
        return _app

    def json(self, url, *args, **kwargs):
        if "request_timeout" not in kwargs:
            kwargs["request_timeout"] = 60
        rsp = self.fetch(url, *args, **kwargs)
        self.assertEqual(rsp.code, 200)
        return json.loads(rsp.body)

    def gt(self, n, at_least):
        self.assertEqual(n, max(n, at_least))

    def assert_book_simple(self, book):
        self.assertTrue("img" in book)
        self.assertTrue("authors" in book)
        self.assertTrue("comments" in book)
        self.assertTrue("id" in book)
        self.assertTrue("publisher" in book)
        self.assertTrue("rating" in book)
        self.assertTrue("title" in book)

    def assert_book_fields(self, book):
        self.assert_book_simple(book)
        self.assertTrue("tags" in book)
        self.assertTrue("timestamp" in book)
        self.assertTrue("collector" in book)
        self.assertTrue("count_visit" in book)
        self.assertTrue("count_download" in book)
        self.assertTrue("pubdate" in book)
        self.assertTrue("series" in book)

    def assert_book(self, book):
        self.assert_book_fields(book)
        d = self.json("/api/book/%s" % book["id"])["book"]
        self.assert_book_fields(d)
        self.gt(len(d["files"]), 1)

    def assert_book_list(self, d, at_least):
        self.assertEqual(d["err"], "ok")
        self.gt(d["total"], at_least)
        n = len(d["books"])
        if n < 30:
            self.assertEqual(d["total"], n)
        self.assertTrue(n <= 30)
        for book in d["books"]:
            self.assert_book(book)


SYS_STAT_FIELDS = ("books", "tags", "authors", "publishers", "series", "formats")
ALL_VISIBLE_SYS_STATS = {"books": 13, "tags": 72, "authors": 15, "publishers": 10, "series": 7, "formats": 5}
WITHOUT_BOOK1_SYS_STATS = {"books": 12, "tags": 68, "authors": 14, "publishers": 9, "series": 6, "formats": 5}
WITHOUT_BOOK1_AND_4_SYS_STATS = {"books": 11, "tags": 60, "authors": 13, "publishers": 8, "series": 5, "formats": 4}


class TestSystemInfo(TestApp):
    def get_sys_stats(self):
        response = self.json("/api/user/info")
        self.assertEqual(response["err"], "ok")
        return {key: response["sys"][key] for key in SYS_STAT_FIELDS}

    def assert_sys_stats(self, user_id, expected):
        with self.subTest(user_id=user_id), mock.patch.object(BaseHandler, "user_id", return_value=user_id):
            self.assertEqual(self.get_sys_stats(), expected)

    def test_public_book_count_in_mixed_library(self):
        book_ids = self.get_app().settings["cache"].all_book_ids()
        stale_book_id = max(book_ids) + 1
        with (
            temporary_book_scope(BID_EPUB, "private", collector_id=2),
            temporary_book_scope(stale_book_id, "private"),
        ):
            for user_id, expected in ((None, len(book_ids) - 1), (1, len(book_ids)), (2, len(book_ids))):
                with self.subTest(user_id=user_id), mock.patch.object(BaseHandler, "user_id", return_value=user_id):
                    response = self.json("/api/user/info")
                    self.assertEqual(response["err"], "ok")
                    self.assertEqual(response["sys"]["books"], expected)

    def test_public_book_count_in_private_only_library(self):
        book_ids = self.get_app().settings["cache"].all_book_ids()
        with contextlib.ExitStack() as scopes:
            for book_id in book_ids:
                scopes.enter_context(temporary_book_scope(book_id, "private", collector_id=2))

            # 游客与其他未拥有私有书的登录用户看不到任何统计。
            for user_id in (None, 3):
                self.assert_sys_stats(user_id, {key: 0 for key in SYS_STAT_FIELDS})
            # 私有书所有者与管理员看到全部书籍及其分类、格式统计。
            for user_id in (1, 2):
                self.assert_sys_stats(user_id, ALL_VISIBLE_SYS_STATS)

    def test_sys_stats_follow_private_book_visibility(self):
        # 书 1 独占其标签、作者、出版社与丛书；书 4 独有 AZW3 格式。
        # 书 1 属于管理员 user 1，书 4 属于普通用户 user 2；user 3 是非管理员、非所有者的其他登录用户。
        with (
            temporary_book_scope(BID_EPUB, "private", collector_id=1),
            temporary_book_scope(BID_AZW3, "private", collector_id=2),
        ):
            # 游客与其他登录用户看不到两本私有书及其独占的分类与格式。
            self.assert_sys_stats(None, WITHOUT_BOOK1_AND_4_SYS_STATS)
            self.assert_sys_stats(3, WITHOUT_BOOK1_AND_4_SYS_STATS)
            # 所有者 user 2 只看到自己的私藏书（书 4），看不到 user 1 的私藏书（书 1）。
            self.assert_sys_stats(2, WITHOUT_BOOK1_SYS_STATS)
            # 管理员 user 1 看到全部书籍，包含他人的私藏书。
            self.assert_sys_stats(1, ALL_VISIBLE_SYS_STATS)


class TestAppWithoutLogin(TestApp):
    def test_index(self):
        d = self.json("/api/index?random=7&recent=9")
        self.assertEqual(len(d["new_books"]), 9)
        self.assertEqual(len(d["random_books"]), 7)
        for book in d["new_books"] + d["random_books"]:
            self.assert_book_simple(book)

        book = d["new_books"][0]
        for author in book["authors"]:
            self.json("/api/author/" + Q(author))

        self.json("/api/author/" + Q(book["author"]))
        self.json("/api/publisher/" + Q(book["publisher"]))

    def test_search(self):
        d = self.json("/api/search")
        self.assertEqual(d["err"], "params.invalid")

        d = self.json("/api/search?hack")
        self.assertEqual(d["err"], "params.invalid")

        d = self.json("/api/search?name=NotFound")
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["total"], 0)
        self.assertEqual(len(d["books"]), 0)

        d = self.json("/api/search?name=A")
        self.assert_book_list(d, 6)

    def test_search_prioritizes_title_matches(self):
        # 书籍 3《安徒生童话》标题命中关键字；书籍 5、13 仅标签命中关键字（标题不含关键字）。
        db = self._app.settings["legacy"]
        get_data = db.get_data_as_dict

        def get_data_in_legacy_order(*args, **kwargs):
            return sorted(get_data(*args, **kwargs), key=lambda book: book["id"], reverse=True)

        # 管理页可以改变共享的 Calibre 视图排序。
        with mock.patch.object(db, "get_data_as_dict", side_effect=get_data_in_legacy_order):
            d = self.json("/api/search?name=" + Q("童话"))
        self.assertEqual(d["err"], "ok")
        ids = [book["id"] for book in d["books"]]
        self.assertIn(3, ids)
        self.assertIn(5, ids)
        self.assertIn(13, ids)
        self.assertLess(ids.index(3), ids.index(5))
        self.assertLess(ids.index(3), ids.index(13))

    def test_hot(self):
        d = self.json("/api/hot")
        self.assert_book_list(d, 0)

    def test_recent(self):
        d = self.json("/api/recent")
        self.assert_book_list(d, 10)
        for book in d["books"]:
            self.assertEqual(book["state"]["read_state"], 0)

    def test_library(self):
        d = self.json("/api/library")
        self.assert_book_list(d, 10)
        for book in d["books"]:
            self.assertEqual(book["state"]["read_state"], 0)

    def test_library_matches_any_requested_format_before_paginating(self):
        for filters in ("format=pdf,TXT", "format=pdf&format=TXT"):
            for start, expected in enumerate(([(BID_PDF, ["PDF"])], [(BID_TXT, ["TXT"])], [])):
                with self.subTest(filters=filters, start=start):
                    result = self.json("/api/library?%s&size=1&start=%d" % (filters, start))
                    self.assertEqual(result["err"], "ok")
                    self.assertEqual(result["total"], 2)
                    self.assertEqual([(book["id"], book["available_formats"]) for book in result["books"]], expected)

    def test_library_format_filter_excludes_catalog_entries_with_missing_files(self):
        db = self.get_app().settings["legacy"]
        path = db.format_abspath(BID_TXT, "TXT", index_is_id=True)
        self.assertTrue(os.path.isfile(path))
        with tempfile.TemporaryDirectory(dir=os.path.dirname(path)) as directory:
            saved_path = os.path.join(directory, "original")
            os.replace(path, saved_path)
            try:
                self.assertIn("TXT", db.new_api.field_for("formats", BID_TXT))
                result = self.json("/api/library?format=TXT&size=1")
                self.assertEqual((result["err"], result["total"], result["books"]), ("ok", 0, []))
            finally:
                os.replace(saved_path, path)

    def test_library_treats_keywords_as_literal_and_combines_them_with_filters(self):
        for filters in (
            {"query": "自由路", "format": "TXT"},
            {"query": "曼德拉", "format": "TXT"},
            {
                "title": "自由路",
                "author": "纳尔逊·曼德拉",
                "publisher": "广西师范大学出版社",
                "tag": "自传",
                "format": "TXT",
            },
        ):
            with self.subTest(filters=filters):
                result = self.json("/api/library?" + urllib.parse.urlencode(filters))
                self.assertEqual(result["err"], "ok")
                self.assertEqual(result["total"], 1)
                self.assertEqual([book["id"] for book in result["books"]], [BID_TXT])

        for filters in (
            {"title": "曼德拉"},
            {"query": "title:漫漫自由路"},
            {"query": "自由路", "format": "EPUB"},
            {"title": "自由路", "author": "五味太郎"},
            {"query": "自由路", "publisher": "unmatched publisher"},
        ):
            with self.subTest(filters=filters):
                result = self.json("/api/library?" + urllib.parse.urlencode(filters))
                self.assertEqual(result["err"], "ok")
                self.assertEqual((result["total"], result["books"]), (0, []))

    def test_library_stream_uses_the_same_format_and_keyword_filters(self):
        for formats, start, total, expected in (
            ("PDF,TXT", 0, 1, [(BID_TXT, ["TXT"])]),
            ("PDF,TXT", 1, 1, []),
            ("PDF", 0, 0, []),
        ):
            with self.subTest(formats=formats, start=start):
                filters = {"query": "曼德拉", "format": formats, "start": start, "stream": "1"}
                response = self.fetch("/api/library?" + urllib.parse.urlencode(filters))
                self.assertEqual(response.code, 200)
                self.assertEqual(response.headers["Content-Type"], "application/x-ndjson")
                metadata, *books = [json.loads(line) for line in response.body.splitlines()]
                self.assertEqual((metadata["err"], metadata["total"]), ("ok", total))
                self.assertEqual([(book["id"], book["available_formats"]) for book in books], expected)

    def test_download(self):
        rsp = self.fetch("/api/book/1.epub", follow_redirects=False)
        self.assertEqual(rsp.code, 302)
        location = urllib.parse.urlsplit(rsp.headers["Location"])
        self.assertEqual(location.path, "/login")
        self.assertEqual(urllib.parse.parse_qs(location.query), {"redirect": ["/book/1"]})

    def test_push(self):
        d = self.json("/api/book/1/mailto", method="POST", body=json.dumps({"email": "unittest@gmail.com"}))
        self.assertEqual(d["err"], "user.need_login")

    def test_send_to_device(self):
        data = {"device_type": "boox", "device_url": "192.168.1.1:8080"}
        d = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))
        self.assertEqual(d["err"], "user.need_login")

    def test_guest_send_to_device_still_works_when_enabled(self):
        """未安装时游客推送保持默认兼容，不能因缺少 user_id 而失败。"""
        from webserver.plugins.register import PUSH_PROVIDERS_BY_DEVICE

        provider = PUSH_PROVIDERS_BY_DEVICE["boox"]
        with enabled_builtin_plugin(provider.manifest["id"]):
            with mock.patch.dict(webserver.handlers.book.CONF, {"ALLOW_GUEST_PUSH": True}):
                with mock.patch.object(provider, "uploader_class") as mock_boox:
                    mock_boox.return_value.upload.return_value = {"success": True}
                    data = {"device_type": "boox", "device_url": "192.168.1.1:8080"}
                    result = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))

        self.assertEqual(result["err"], "ok")
        mock_boox.assert_called_once()

    def test_guest_send_to_device_cannot_bypass_disabled_installation(self):
        """全局开关允许游客时，现有插件安装的禁用状态仍然优先。"""
        from webserver.models import PluginInstallation
        from webserver.plugins.register import PUSH_PROVIDERS_BY_DEVICE
        from webserver.services.plugin_runtime import install_builtin

        provider = PUSH_PROVIDERS_BY_DEVICE["boox"]
        session = get_db()
        installation = (
            session.query(PluginInstallation).filter(PluginInstallation.plugin_key == provider.manifest["id"]).first()
        )
        if installation is None:
            installation = install_builtin(session, provider.manifest["id"], 1)
        original_enabled = installation.enabled
        original_status = installation.status
        installation.enabled = False
        session.commit()

        try:
            with mock.patch.dict(webserver.handlers.book.CONF, {"ALLOW_GUEST_PUSH": True}):
                with mock.patch.object(provider, "uploader_class") as mock_boox:
                    data = {"device_type": "boox", "device_url": "192.168.1.1:8080"}
                    result = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))
            self.assertEqual(result["err"], "upload.error")
            mock_boox.assert_not_called()
        finally:
            session = get_db()
            installation = session.get(PluginInstallation, installation.id)
            installation.enabled = original_enabled
            installation.status = original_status
            session.commit()

    def test_guest_send_to_device_kindle_rejects_invalid_mailbox(self):
        with mock.patch.dict(webserver.handlers.book.CONF, {"ALLOW_GUEST_PUSH": True}):
            with mock.patch("webserver.handlers.book.PluginRuntime") as runtime_cls:
                with mock.patch("webserver.services.mail.MailService.send_book") as send_book:
                    data = {"device_type": "kindle", "mailbox": "not-an-email"}
                    result = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))

        self.assertEqual(result["err"], "email.invalid")
        runtime_cls.assert_not_called()
        send_book.assert_not_called()

    def test_user_devices_get(self):
        d = self.json("/api/user/devices")
        self.assertEqual(d["err"], "user.need_login")

    def test_user_devices_post(self):
        d = self.json("/api/user/devices", method="POST", body="{}")
        self.assertEqual(d["err"], "user.need_login")

    def test_user_info(self):
        d = self.json("/api/user/info")
        self.assertEqual(d["user"]["is_login"], False)
        self.assertEqual(d["user"]["is_admin"], False)
        self.assertEqual(d["sys"]["books"], 13)
        self.assertEqual(d["sys"]["show_network_library"], True)
        self.assertEqual(d["sys"]["opds_enabled"], True)
        self.assertEqual(d["sys"]["webdav_enabled"], True)
        self.assertEqual(d["sys"]["upload"]["chunk_enabled"], True)
        self.assertEqual(d["sys"]["upload"]["max_books"], 10)
        self.assertEqual(d["sys"]["upload"]["chunk_threshold"], 8 * 1024 * 1024)
        self.assertEqual(d["sys"]["upload"]["chunk_size"], 4 * 1024 * 1024)

        d = self.json("/api/user/info?detail=1")
        self.assertEqual(d["user"]["is_login"], False)
        self.assertEqual(d["sys"], {})

    def test_user_info_reflects_custom_chunk_settings(self):
        prev_enabled = main.CONF.get("UPLOAD_CHUNK_ENABLED", True)
        prev_threshold = main.CONF.get("UPLOAD_CHUNK_THRESHOLD", "8MB")
        try:
            main.CONF["UPLOAD_CHUNK_ENABLED"] = False
            main.CONF["UPLOAD_CHUNK_THRESHOLD"] = "16MB"
            d = self.json("/api/user/info")
            self.assertEqual(d["sys"]["upload"]["chunk_enabled"], False)
            self.assertEqual(d["sys"]["upload"]["chunk_threshold"], 16 * 1024 * 1024)
        finally:
            main.CONF["UPLOAD_CHUNK_ENABLED"] = prev_enabled
            main.CONF["UPLOAD_CHUNK_THRESHOLD"] = prev_threshold

    def test_user_info_reflects_network_library_visibility(self):
        previous = main.CONF.get("SHOW_NETWORK_LIBRARY", True)
        try:
            main.CONF["SHOW_NETWORK_LIBRARY"] = False
            d = self.json("/api/user/info")
            self.assertEqual(d["sys"]["show_network_library"], False)
        finally:
            main.CONF["SHOW_NETWORK_LIBRARY"] = previous

    def test_user_info_reflects_external_library_service_status_without_credentials(self):
        previous_opds = main.CONF.get("OPDS_ENABLED", True)
        previous_webdav = main.CONF.get("ENABLE_WEBDAV_SERVICE", True)
        try:
            main.CONF["OPDS_ENABLED"] = False
            main.CONF["ENABLE_WEBDAV_SERVICE"] = False
            d = self.json("/api/user/info")
            self.assertEqual(d["sys"]["opds_enabled"], False)
            self.assertEqual(d["sys"]["webdav_enabled"], False)
            self.assertNotIn("password", d["sys"])
        finally:
            main.CONF["OPDS_ENABLED"] = previous_opds
            main.CONF["ENABLE_WEBDAV_SERVICE"] = previous_webdav

    def test_book(self):
        d = self.json("/api/book/1")
        self.assertEqual(d["err"], "ok")


class TestMeta(TestApp):
    def assert_meta(self, meta, total):
        d = self.json("/api/%s" % meta)
        self.assertEqual(len(d["items"]), total)
        for m in d["items"]:
            url = "/api/%s/%s" % (meta, Q(m["name"]))
            a = self.json(url)
            self.gt(len(a["books"]), 1)
            b = self.json(url + "?size=3")
            c = self.json(url + "?start=3")
            d = self.json(url + "?sort=timestamp")
            self.assertEqual(a["total"], b["total"])
            self.assertEqual(a["total"], c["total"])
            self.assertEqual(a["total"], d["total"])

    def test_tag(self):
        self.assert_meta("tag", 72)

    def test_author(self):
        self.assert_meta("author", 15)

    def test_series(self):
        self.assert_meta("series", 7)

    def test_publisher(self):
        self.assert_meta("publisher", 10)

    def test_rating(self):
        self.assert_meta("rating", 3)


class CommittingReader:
    """代理 Reader：set_permission 后立即提交，使 handler 的独立 session 可见"""

    def __init__(self, user, session):
        object.__setattr__(self, "_user", user)
        object.__setattr__(self, "_session", session)

    def set_permission(self, operations):
        self._user.set_permission(operations)
        self._session.commit()

    def __getattr__(self, name):
        return getattr(self._user, name)


class AutoResetPermission:
    def __init__(self, arg):
        if not arg:
            arg = models.Reader.id == 1
        self.arg = arg

    def __enter__(self):
        self.session = get_db()
        self.user = self.session.query(models.Reader).filter(self.arg).first()
        self.user.permission = ""
        self.session.commit()
        return CommittingReader(self.user, self.session)

    def __exit__(self, type, value, trace):
        self.user.permission = ""
        self.session.commit()


def mock_permission(arg=None):
    return AutoResetPermission(arg)


@contextlib.contextmanager
def temporary_push_user_state(user_id=1, permission="", active=True):
    session = get_db()
    user = session.get(models.Reader, user_id)
    original_permission = user.permission
    original_active = user.active
    user.permission = permission
    user.active = active
    session.commit()
    try:
        yield user
    finally:
        session = get_db()
        user = session.get(models.Reader, user_id)
        user.permission = original_permission
        user.active = original_active
        session.commit()


class TestWithUserLogin(TestApp):
    @classmethod
    def setUpClass(self):
        self.user = _mock_user.start()
        self.mail = _mock_mail.start()
        self.async_service = _mock_service_async_mode.start()
        self.user.return_value = 1
        self.mail.return_value = True
        self.async_service.return_value = False

    @classmethod
    def tearDownClass(self):
        _mock_user.stop()
        _mock_mail.stop()
        _mock_service_async_mode.stop()


class TestUser(TestWithUserLogin):
    def test_social_login_completion_sets_session_and_returns_to_the_source(self):
        user = get_db().get(models.Reader, 1)
        source = "/me/shelf?tag=a%26b&tab=all#books"
        with mock.patch("webserver.handlers.user.Done.update_userinfo", return_value=user):
            response = self.fetch("/api/done/?" + urllib.parse.urlencode({"redirect": source}), follow_redirects=False)

        self.assertEqual(response.code, 302)
        self.assertEqual(response.headers["Location"], source)
        self.assertTrue(any(cookie.startswith("lt=") for cookie in response.headers.get_list("Set-Cookie")))

    def test_social_login_completion_falls_back_for_an_external_address(self):
        user = get_db().get(models.Reader, 1)
        query = urllib.parse.urlencode({"redirect": "https://example.invalid/"})
        with mock.patch("webserver.handlers.user.Done.update_userinfo", return_value=user):
            response = self.fetch("/api/done/?" + query, follow_redirects=False)

        self.assertEqual(response.code, 302)
        self.assertEqual(response.headers["Location"], "/")

    def test_userinfo(self):
        d = self.json("/api/user/info")
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["user"]["is_login"], True)

        d = self.json("/api/user/info?detail=1")
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["user"]["is_login"], True)
        self.assertEqual(d["sys"], {})
        self.assertTrue(len(d["user"]["extra"]["download_history"]) >= 1)

    def add_user(self):
        self.mail.reset_mock()
        body = "email=active@gmail.com&nickname=active&username=active&password=active66"
        d = self.json("/api/user/sign_up", method="POST", raise_error=True, body=body)
        self.assertTrue(d["err"] in ["ok", "params.username.exist"])

    def test_login(self):
        # rsp = self.fetch("/api/done", follow_redirects=False)
        # self.assertEqual(rsp.code, 302)
        self.add_user()

        session = get_db()
        user = session.query(models.Reader).filter(models.Reader.username == "active").first()
        user.permission = ""
        user.active = False
        session.commit()
        d = self.json("/api/user/sign_in", method="POST", body="username=active&password=active66")
        self.assertEqual(d["err"], "user.activation_required")

        session = get_db()
        user = session.query(models.Reader).filter(models.Reader.username == "active").first()
        user.active = True
        session.commit()
        d = self.json("/api/user/sign_in", method="POST", body="username=active&password=active66")
        self.assertEqual(d["err"], "ok")

        session = get_db()
        user = session.query(models.Reader).filter(models.Reader.username == "active").first()
        user.set_permission("L")
        session.commit()
        logging.debug("user[%s] id[%s] permission[%s]", user.username, user.id, user.permission)
        d = self.json("/api/user/sign_in", method="POST", body="username=active&password=active66")
        self.assertEqual(d["err"], "permission")

        session = get_db()
        user = session.query(models.Reader).filter(models.Reader.username == "active").first()
        user.set_permission("l")
        session.commit()
        d = self.json("/api/user/sign_in", method="POST", body="username=active&password=active66")
        self.assertEqual(d["err"], "ok")

    def test_devices_get(self):
        d = self.json("/api/user/devices")
        self.assertEqual(d["err"], "ok")
        self.assertIn("devices", d)
        self.assertIsInstance(d["devices"], list)
        self.assertIn("device_types", d)
        self.assertIsInstance(d["device_types"], list)
        self.assertIn("kindle", {item["value"] for item in d["device_types"]})

    def test_devices_post_save(self):
        devices_data = [
            {
                "name": "My Boox",
                "type": "boox",
                "ip": "192.168.1.100",
                "port": 8080,
                "schema": "http",
                "mailbox": "",
            }
        ]
        d = self.json("/api/user/devices", method="POST", body=json.dumps({"devices": devices_data}))
        self.assertEqual(d["err"], "ok")

    def test_devices_post_invalid_json(self):
        d = self.json("/api/user/devices", method="POST", body="not json")
        self.assertEqual(d["err"], "params.invalid")

    def test_devices_post_invalid_devices(self):
        d = self.json("/api/user/devices", method="POST", body=json.dumps({"devices": "not_a_list"}))
        self.assertEqual(d["err"], "params.invalid")

    def test_devices_post_empty_list(self):
        d = self.json("/api/user/devices", method="POST", body=json.dumps({"devices": []}))
        self.assertEqual(d["err"], "ok")


class TestUserDeviceValidation(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        session = get_db()
        session.query(models.Device).filter(models.Device.reader_id == 1).delete()
        session.commit()

    def tearDown(self):
        session = get_db()
        session.query(models.Device).filter(models.Device.reader_id == 1).delete()
        session.commit()
        super().tearDown()

    def post_devices(self, payload):
        return self.json("/api/user/devices", method="POST", body=json.dumps(payload))

    def personal_devices(self):
        session = get_db()
        devices = session.query(models.Device).filter(models.Device.reader_id == 1).order_by(models.Device.id).all()
        return [device.to_dict() for device in devices]

    def test_devices_post_rejects_invalid_items_without_modifying_existing(self):
        existing = {
            "name": "Existing",
            "type": "boox",
            "ip": "192.168.1.10",
            "port": 8080,
            "schema": "http",
            "mailbox": "",
        }
        response = self.post_devices({"devices": [existing]})
        self.assertEqual(response["err"], "ok")

        invalid_payloads = [
            {"devices": [{"port": "abc"}]},
            {"devices": [{"port": 0}]},
            {"devices": [{"type": "kindle", "port": -1}]},
            {"devices": [{"type": "kindle", "port": 65536}]},
            {"devices": [{"port": 65536}]},
            {"devices": [{"port": None}]},
            {"devices": [{"port": True}]},
            {"devices": [1]},
            {"devices": [{"name": 123}]},
            {"devices": [{"name": "x" * 65}]},
            {"devices": [{"type": "x" * 33}]},
            {"devices": [{"ip": "x" * 129}]},
            {"devices": [{"schema": "x" * 9}]},
            {"devices": [{"mailbox": "x" * 257}]},
            {"devices": [existing, {"port": "bad"}]},
            {"devices": [{"name": "device-%d" % index} for index in range(51)]},
            [existing],
            None,
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=str(payload)[:80]):
                response = self.post_devices(payload)
                self.assertEqual(response["err"], "params.invalid")
                self.assertEqual(self.personal_devices(), [existing])

    def test_devices_post_accepts_zero_port_for_kindle_default_port(self):
        response = self.post_devices(
            {
                "devices": [
                    {
                        "name": "Kindle",
                        "type": "kindle",
                        "port": 0,
                        "schema": "http",
                        "mailbox": "reader@kindle.com",
                    },
                    {"name": "Kindle string port", "type": "kindle", "port": "0"},
                ]
            }
        )
        self.assertEqual(response["err"], "ok")
        saved = self.personal_devices()
        self.assertEqual(saved[0]["type"], "kindle")
        self.assertEqual(saved[0]["port"], 0)
        self.assertEqual(saved[0]["mailbox"], "reader@kindle.com")
        self.assertEqual(saved[1]["port"], 0)

    def test_devices_post_accepts_defaults_boundaries_and_max_list(self):
        max_lengths = {
            "name": "n" * 64,
            "type": "t" * 32,
            "ip": "i" * 128,
            "port": 1,
            "schema": "s" * 8,
            "mailbox": "m" * 256,
        }
        devices = [
            {"name": "Defaults"},
            {"name": "String port", "type": "kindle", "port": "65535"},
            max_lengths,
        ]
        devices.extend({"name": "device-%d" % index, "port": 12121} for index in range(47))

        response = self.post_devices({"devices": devices})
        self.assertEqual(response["err"], "ok")
        saved = self.personal_devices()
        self.assertEqual(len(saved), 50)
        self.assertEqual(
            saved[0],
            {
                "name": "Defaults",
                "type": "duokan",
                "ip": "",
                "port": 12121,
                "schema": "http",
                "mailbox": "",
            },
        )
        self.assertEqual(saved[1]["port"], 65535)
        self.assertEqual(saved[2], max_lengths)


class TestFile(TestWithUserLogin):
    def test_get_cover(self):
        rsp = self.fetch("/get/cover/1.jpg", follow_redirects=False)
        self.assertEqual(rsp.code, 200)

    def test_get_thumb(self):
        rsp = self.fetch("/get/thumb_80x80/1.jpg", follow_redirects=False)
        self.assertEqual(rsp.code, 200)

    def test_get_opf(self):
        rsp = self.fetch("/get/opf/1", follow_redirects=False)
        self.assertEqual(rsp.code, 200)

    def test_cover_url_version_follows_cover_file_mtime(self):
        """封面地址的 t 取封面文件 mtime：直接覆盖 cover.jpg 后地址随之变化，不再依赖书籍 timestamp"""
        db = self.get_app().settings["legacy"]
        cover_mtime = db.cover_last_modified(BID_EPUB, index_is_id=True)
        before = self.json("/api/book/%d" % BID_EPUB)["book"]["img"]
        self.assertEqual(before.split("?t=")[-1], str(int(cover_mtime.timestamp() * 1000000)))

        newer = cover_mtime + datetime.timedelta(seconds=1)
        with mock.patch.object(db, "cover_last_modified", return_value=newer):
            after = self.json("/api/book/%d" % BID_EPUB)["book"]["img"]

        self.assertEqual(before.split("?t=")[0], after.split("?t=")[0])
        self.assertEqual(after.split("?t=")[-1], str(int(newer.timestamp() * 1000000)))
        self.assertNotEqual(before, after)


class TestBook(TestWithUserLogin):
    def test_nav(self):
        rsp = self.fetch("/api/book/nav")
        self.assertEqual(rsp.code, 200)

    def test_download(self):
        rsp = self.fetch("/api/book/1.epub")
        self.assertEqual(rsp.code, 200)
        book_body = rsp.body

        rsp = self.fetch("/api/book/1.pdf")
        self.assertEqual(rsp.code, 404)

        rsp = self.fetch("/api/book/1.epub", headers={"Range": "bytes=0-0"})
        self.assertEqual(rsp.code, 206)
        self.assertEqual(len(rsp.body), 1)

        rsp = self.fetch("/api/book/1.EPUB", headers={"Range": "bytes=1-"})
        self.assertEqual(rsp.code, 206)
        self.assertEqual(rsp.body, book_body[1:])

    def test_download_head_returns_file_headers(self):
        response = self.fetch(f"/api/book/{BID_EPUB}.epub", method="HEAD", follow_redirects=False)
        self.assertEqual(response.code, 200)
        self.assertEqual(response.body, b"")
        self.assertTrue(response.headers.get("ETag"))
        self.assertTrue(response.headers.get("Last-Modified"))
        self.assertEqual(response.headers.get("Accept-Ranges"), "bytes")

    def test_download_filename_presets(self):
        cases = (
            ("id-title", BID_EPUB, "epub", "1-百年孤独.epub"),
            ("title", BID_EPUB, "epub", "百年孤独.epub"),
            ("title-author", BID_EPUB, "epub", "百年孤独-加西亚·马尔克斯.epub"),
            ("title-author", 6, "epub", "唐诗三百首-蘅塘退士 & 陈婉俊补注.epub"),
            ("title", BID_TXT, "TXT", "漫漫自由路.txt"),
            ("invalid", BID_EPUB, "epub", "1-百年孤独.epub"),
        )
        for naming, book_id, fmt, expected in cases:
            with self.subTest(naming=naming, book_id=book_id), mock.patch.dict(main.CONF, DOWNLOAD_FILENAME_FORMAT=naming):
                rsp = self.fetch(f"/api/book/{book_id}.{fmt}")
                self.assertEqual(rsp.code, 200)
                disposition = rsp.headers["Content-Disposition"]
                self.assertTrue(disposition.startswith("attachment;"))
                encoded = disposition.split("filename*=UTF-8''")[1]
                self.assertEqual(urllib.parse.unquote(encoded), expected)

    def test_download_filename_without_author(self):
        get_book = BaseHandler.get_book_or_404

        def book_without_author(handler, book_id):
            return dict(get_book(handler, book_id), title="西方 哲学史", authors=authors)

        with (
            mock.patch.dict(main.CONF, DOWNLOAD_FILENAME_FORMAT="title-author"),
            mock.patch.object(BaseHandler, "get_book_or_404", book_without_author),
        ):
            for authors in ([], ["Unknown", "佚名", " "]):
                with self.subTest(authors=authors):
                    rsp = self.fetch(f"/api/book/{BID_EPUB}.epub")
                    self.assertEqual(rsp.code, 200)
                    encoded = rsp.headers["Content-Disposition"].split("filename*=UTF-8''")[1]
                    self.assertEqual(urllib.parse.unquote(encoded), "西方 哲学史.epub")
                    self.assertIn("%20", encoded)

    def test_opds_download_keeps_id_filename(self):
        with mock.patch.dict(main.CONF, DOWNLOAD_FILENAME_FORMAT="title-author"):
            rsp = self.fetch(f"/api/book/{BID_EPUB}.epub?from=opds")

        self.assertEqual(rsp.code, 200)
        self.assertEqual(rsp.headers["Content-Disposition"], f'attachment; filename="{BID_EPUB}.epub"')

    @mock.patch.dict(main.CONF, DOWNLOAD_FILENAME_FORMAT="title")
    def test_pdf_download_and_inline_preview_use_distinct_dispositions(self):
        rsp = self.fetch(f"/api/book/{BID_PDF}.pdf")
        self.assertEqual(rsp.code, 200)
        self.assertEqual(rsp.headers["Content-Type"], "application/pdf")
        disposition = rsp.headers["Content-Disposition"]
        self.assertTrue(disposition.startswith("attachment;"))
        self.assertEqual(urllib.parse.unquote(disposition.split("filename*=UTF-8''")[1]), "鳄鱼怕怕牙医怕怕.pdf")

        rsp = self.fetch(f"/api/book/{BID_PDF}.pdf?inline=1")
        self.assertEqual(rsp.code, 200)
        self.assertEqual(rsp.headers["Content-Type"], "application/pdf")
        disposition = rsp.headers["Content-Disposition"]
        self.assertEqual(urllib.parse.unquote(disposition), f'inline; filename="{BID_PDF}-鳄鱼怕怕牙医怕怕.pdf"')

    def test_download_permission(self):
        with mock_permission() as user:
            user.set_permission("S")  # forbid
            rsp = self.fetch("/api/book/1.epub")
            self.assertEqual(rsp.code, 403)

            user.set_permission("s")  # allow
            rsp = self.fetch("/api/book/1.epub")
            self.assertEqual(rsp.code, 200)

    def mock_convert(self):
        class MockConvertPath:
            def __init__(self, path=None):
                if not path:
                    path = testdir + "/cases/old.epub"
                self.mock1 = mock.patch("webserver.services.convert.ConvertService.get_path_of_fmt", return_value=path)
                self.mock2 = mock.patch("webserver.services.convert.ConvertService.do_ebook_convert", return_value=True)

            def __enter__(self):
                self.mock1.start()
                return self.mock2.start()

            def __exit__(self, type, value, trace):
                self.mock1.stop()
                self.mock2.stop()

        return MockConvertPath()

    def test_push(self):
        with mock.patch("webserver.services.mail.MailService.send_book", return_value="Yo") as m:
            d = self.json("/api/book/1/mailto", method="POST", body=json.dumps({"email": "unittest@gmail.com"}))
            self.assertEqual(d["err"], "ok")
            self.assertEqual(m.call_count, 1)

    def test_push_permission(self):
        with mock.patch("webserver.services.mail.MailService.send_book", return_value="Yo"):
            with mock_permission() as user:
                # forbid
                user.set_permission("P")
                d = self.json("/api/book/1/mailto", method="POST", body=json.dumps({"email": "unittest@gmail.com"}))
                self.assertEqual(d["err"], "permission")

        with mock.patch("webserver.services.mail.MailService.send_book", return_value="Yo") as m:
            with mock_permission() as user:
                # allow
                user.set_permission("p")
                d = self.json("/api/book/1/mailto", method="POST", body=json.dumps({"email": "unittest@gmail.com"}))
                self.assertEqual(d["err"], "ok")
                self.assertEqual(m.call_count, 1)

    def test_push_permission_matrix(self):
        from webserver.plugins.register import PUSH_PROVIDERS_BY_DEVICE

        provider = PUSH_PROVIDERS_BY_DEVICE["boox"]
        mail_body = json.dumps({"email": "unittest@gmail.com"})
        device_body = json.dumps({"device_type": "boox", "device_url": "192.168.1.1:8080"})

        with enabled_builtin_plugin(provider.manifest["id"]):
            with mock.patch.object(provider, "uploader_class") as mock_boox:
                mock_boox.return_value.upload.return_value = {"success": True}
                with mock.patch("webserver.services.mail.MailService.send_book", return_value="Yo") as mock_send:
                    for allow_guest in (True, False):
                        with mock.patch.dict(webserver.handlers.book.CONF, {"ALLOW_GUEST_PUSH": allow_guest}):
                            for permission, can_push in (("p", True), ("P", False)):
                                for active in (True, False):
                                    with self.subTest(
                                        allow_guest=allow_guest,
                                        permission=permission,
                                        active=active,
                                    ):
                                        mock_send.reset_mock()
                                        mock_boox.reset_mock()
                                        with temporary_push_user_state(permission=permission, active=active):
                                            mail_result = self.json(
                                                "/api/book/1/mailto",
                                                method="POST",
                                                body=mail_body,
                                            )
                                            device_result = self.json(
                                                "/api/book/1/send_to_device",
                                                method="POST",
                                                body=device_body,
                                            )
                                        if can_push and active:
                                            self.assertEqual(mail_result["err"], "ok")
                                            self.assertEqual(device_result["err"], "ok")
                                            self.assertEqual(mock_send.call_count, 1)
                                            mock_boox.assert_called_once()
                                        else:
                                            expected = "permission" if active else "user.activation_required"
                                            self.assertEqual(mail_result["err"], expected)
                                            self.assertEqual(device_result["err"], expected)
                                            mock_send.assert_not_called()
                                            mock_boox.assert_not_called()

    def test_guest_push_permission_respects_allow_guest_switch(self):
        from webserver.plugins.register import PUSH_PROVIDERS_BY_DEVICE

        provider = PUSH_PROVIDERS_BY_DEVICE["boox"]
        mail_body = json.dumps({"email": "unittest@gmail.com"})
        device_body = json.dumps({"device_type": "boox", "device_url": "192.168.1.1:8080"})

        with enabled_builtin_plugin(provider.manifest["id"]):
            with mock.patch.object(provider, "uploader_class") as mock_boox:
                mock_boox.return_value.upload.return_value = {"success": True}
                with mock.patch("webserver.services.mail.MailService.send_book", return_value="Yo") as mock_send:
                    with mock.patch.object(BaseHandler, "user_id", return_value=None):
                        with mock.patch.dict(webserver.handlers.book.CONF, {"ALLOW_GUEST_PUSH": True}):
                            mail_result = self.json("/api/book/1/mailto", method="POST", body=mail_body)
                            device_result = self.json(
                                "/api/book/1/send_to_device",
                                method="POST",
                                body=device_body,
                            )
                            self.assertEqual(mail_result["err"], "ok")
                            self.assertEqual(device_result["err"], "ok")
                            self.assertEqual(mock_send.call_count, 1)
                            mock_boox.assert_called_once()

                        mock_send.reset_mock()
                        mock_boox.reset_mock()
                        with mock.patch.dict(webserver.handlers.book.CONF, {"ALLOW_GUEST_PUSH": False}):
                            mail_result = self.json("/api/book/1/mailto", method="POST", body=mail_body)
                            device_result = self.json(
                                "/api/book/1/send_to_device",
                                method="POST",
                                body=device_body,
                            )
                            self.assertEqual(mail_result["err"], "user.need_login")
                            self.assertEqual(device_result["err"], "user.need_login")
                            mock_send.assert_not_called()
                            mock_boox.assert_not_called()

    def test_send_to_device_kindle(self):
        with mock.patch("webserver.services.mail.MailService.send_book", return_value="Yo") as m:
            data = {"device_type": "kindle", "mailbox": "unittest@kindle.com"}
            d = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))
            self.assertEqual(d["err"], "ok")
            self.assertEqual(m.call_count, 1)

    def test_send_to_device_wifi(self):
        from webserver.plugins.register import PUSH_PROVIDERS_BY_DEVICE

        provider = PUSH_PROVIDERS_BY_DEVICE["boox"]
        with enabled_builtin_plugin(provider.manifest["id"]):
            with mock.patch.object(provider, "uploader_class") as MockBoox:
                MockBoox.return_value.upload.return_value = {"success": True}

                data = {"device_type": "boox", "device_url": "192.168.1.1:8080"}
                d = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))
                self.assertEqual(d["err"], "ok")
                MockBoox.assert_called_once()

    def test_send_to_device_rejects_internal_targets(self):
        """SSRF：回环、云元数据与非 http(s) 目标必须在发请求前被拒绝。"""
        from webserver.plugins.register import PUSH_PROVIDERS_BY_DEVICE

        provider = PUSH_PROVIDERS_BY_DEVICE["boox"]
        targets = (
            "http://127.0.0.1:8085",
            "127.0.0.1:8085",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]:8085",
            "http://0.0.0.0:8085",
            "http://user:pass@192.168.1.7:8085",
            "ftp://192.168.1.7:21",
        )
        with enabled_builtin_plugin(provider.manifest["id"]):
            with mock.patch.object(provider, "uploader_class") as MockBoox:
                for target in targets:
                    with self.subTest(target=target):
                        data = {"device_type": "boox", "device_url": target}
                        d = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))
                        self.assertEqual(d["err"], "device.address_blocked")
        MockBoox.assert_not_called()

    def test_send_to_device_wifi_requires_push_permission(self):
        """登录用户也必须具备推送权限，不能因为开启游客推送就绕过权限位。"""
        from webserver.plugins.register import PUSH_PROVIDERS_BY_DEVICE

        provider = PUSH_PROVIDERS_BY_DEVICE["boox"]
        with enabled_builtin_plugin(provider.manifest["id"]):
            with mock.patch.object(provider, "uploader_class") as MockBoox:
                with mock_permission() as user:
                    user.set_permission("P")
                    data = {"device_type": "boox", "device_url": "192.168.1.1:8080"}
                    d = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))
        self.assertEqual(d["err"], "permission")
        MockBoox.assert_not_called()

    def test_guest_push_is_disabled_by_default(self):
        from webserver import settings as web_settings

        self.assertFalse(web_settings.settings["ALLOW_GUEST_PUSH"])

    def test_send_to_device_discovers_manifest_declared_device_type(self):
        """handler 不维护设备白名单，新 provider 只需声明 ui.device_type。"""
        from webserver.plugins.push.base import DevicePushProvider
        from webserver.plugins.register import PUSH_PROVIDERS_BY_DEVICE
        from webserver.services.plugin_runtime import REGISTRY

        base = PUSH_PROVIDERS_BY_DEVICE["boox"]
        manifest = {
            **base.manifest,
            "id": "talebook.push.dynamic-device",
            "name": "Dynamic device",
            "ui": {**base.manifest["ui"], "device_type": "dynamic"},
        }

        class DynamicUploader:
            def __init__(self, file_path, file_name=None, timeout=60):
                self.timeout = timeout

            def upload(self, _url):
                return {"success": True}

            def default_port(self):
                return 19191

        provider = DevicePushProvider(manifest, DynamicUploader)
        with mock.patch.dict(REGISTRY._providers, {manifest["id"]: provider}):
            result = self.json(
                "/api/book/1/send_to_device",
                method="POST",
                body=json.dumps({"device_type": "dynamic", "device_url": "192.168.1.9:19191"}),
            )

        self.assertEqual(result["err"], "ok")

    def test_send_to_device_wifi_records_a_run(self):
        """推送是 sync 模式：写向外部设备，必须留下审计。"""
        from webserver.models import PluginConnection, PluginInstallation, PluginRun
        from webserver.plugins.register import PUSH_PROVIDERS_BY_DEVICE

        provider = PUSH_PROVIDERS_BY_DEVICE["boox"]
        session = get_db()

        def runs():
            return (
                session.query(PluginRun)
                .join(PluginConnection, PluginConnection.id == PluginRun.connection_id)
                .join(PluginInstallation, PluginInstallation.id == PluginConnection.installation_id)
                .filter(PluginInstallation.plugin_key == provider.manifest["id"])
                .all()
            )

        with enabled_builtin_plugin(provider.manifest["id"]):
            with mock.patch.object(provider, "uploader_class") as MockBoox:
                MockBoox.return_value.upload.return_value = {"success": True}
                before = len(runs())
                data = {"device_type": "boox", "device_url": "192.168.1.1:8080"}
                self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))

        after = runs()
        self.assertEqual(len(after), before + 1, "推送必须留下 run 记录")
        self.assertEqual(after[-1].status, "succeeded")
        self.assertEqual(after[-1].action, "sync")
        self.assertEqual(after[-1].input_data["device_type"], "boox")
        connection = session.get(PluginConnection, after[-1].connection_id)
        self.assertFalse(connection.lease_token)
        self.assertIsNone(connection.lease_until)

    def test_send_to_device_remembers_and_reuses_the_device_address(self):
        """D-7 纳入插件中心的理由：设备地址存在每用户连接里，下次不必重填。"""
        from webserver.models import PluginConnection, PluginInstallation
        from webserver.plugins.register import PUSH_PROVIDERS_BY_DEVICE

        provider = PUSH_PROVIDERS_BY_DEVICE["boox"]
        session = get_db()

        with enabled_builtin_plugin(provider.manifest["id"]):
            with mock.patch.object(provider, "uploader_class") as MockBoox:
                MockBoox.return_value.upload.return_value = {"success": True}
                data = {"device_type": "boox", "device_url": "192.168.1.7:8085"}
                self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))

        connection = (
            session.query(PluginConnection)
            .join(PluginInstallation, PluginInstallation.id == PluginConnection.installation_id)
            .filter(PluginInstallation.plugin_key == provider.manifest["id"])
            .first()
        )
        self.assertEqual(connection.config.get("device_url"), "192.168.1.7:8085", "设备地址必须记进连接")

        # 第二次不带地址：应回落到连接里存的那个
        with enabled_builtin_plugin(provider.manifest["id"]):
            with mock.patch.object(provider, "uploader_class") as MockBoox:
                MockBoox.return_value.upload.return_value = {"success": True}
                d = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps({"device_type": "boox"}))
                self.assertEqual(d["err"], "ok")
                self.assertIn("192.168.1.7:8085", MockBoox.return_value.upload.call_args.args[0])

    def test_send_to_device_wifi_failure_is_recorded(self):
        from webserver.models import PluginConnection, PluginInstallation, PluginRun
        from webserver.plugins.register import PUSH_PROVIDERS_BY_DEVICE

        provider = PUSH_PROVIDERS_BY_DEVICE["boox"]
        session = get_db()

        with enabled_builtin_plugin(provider.manifest["id"]):
            with mock.patch.object(provider, "uploader_class") as MockBoox:
                MockBoox.return_value.upload.return_value = {"success": False, "message": "device refused"}
                data = {"device_type": "boox", "device_url": "192.168.1.1:8080"}
                d = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))

        self.assertEqual(d["err"], "upload.error")
        run = (
            session.query(PluginRun)
            .join(PluginConnection, PluginConnection.id == PluginRun.connection_id)
            .join(PluginInstallation, PluginInstallation.id == PluginConnection.installation_id)
            .filter(PluginInstallation.plugin_key == provider.manifest["id"])
            .order_by(PluginRun.id.desc())
            .first()
        )
        self.assertEqual(run.status, "failed")
        self.assertIn("device refused", run.error_message)

    def test_send_to_device_uses_structured_transport_error_not_message_sniffing(self):
        from webserver.plugins.register import PUSH_PROVIDERS_BY_DEVICE

        provider = PUSH_PROVIDERS_BY_DEVICE["boox"]
        with enabled_builtin_plugin(provider.manifest["id"]):
            with mock.patch.object(provider, "uploader_class") as MockBoox:
                MockBoox.return_value.upload.return_value = {
                    "success": False,
                    "error_type": "timeout",
                    "status_code": None,
                    "message": "设备没有及时应答",
                }
                data = {"device_type": "boox", "device_url": "192.168.1.1:8080"}
                result = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))

        self.assertEqual(result["err"], "upload.timeout")

    def test_send_to_device_missing_params(self):
        d = self.json("/api/book/1/send_to_device", method="POST", body="")
        self.assertEqual(d["err"], "params.invalid")

    def test_send_to_device_kindle_missing_mailbox(self):
        data = {"device_type": "kindle", "mailbox": ""}
        d = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))
        self.assertEqual(d["err"], "params.missing")

    def test_send_to_device_kindle_rejects_invalid_mailbox(self):
        invalid_mailboxes = [
            ("not-an-email", "email.invalid"),
            ("user@example", "email.invalid"),
            ("user@example..com", "email.invalid"),
            ("user@-example.org", "email.invalid"),
            ("user@example-.org", "email.invalid"),
            ("user@" + "a" * 64 + ".org", "email.invalid"),
            ("a" * 250 + "@example.com", "email.invalid"),
            (123, "params.invalid"),
            (["unittest@kindle.com"], "params.invalid"),
            ({"address": "unittest@kindle.com"}, "params.invalid"),
        ]
        for mailbox, expected_err in invalid_mailboxes:
            with self.subTest(mailbox=mailbox):
                with mock.patch("webserver.handlers.book.PluginRuntime") as runtime_cls:
                    with mock.patch("webserver.services.mail.MailService.send_book") as send_book:
                        data = {"device_type": "kindle", "mailbox": mailbox}
                        d = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))
                self.assertEqual(d["err"], expected_err)
                runtime_cls.assert_not_called()
                send_book.assert_not_called()

    def test_send_to_device_kindle_accepts_padded_valid_mailbox(self):
        with mock.patch("webserver.services.mail.MailService.send_book", return_value="Yo") as send_book:
            data = {"device_type": "kindle", "mailbox": "  unittest@kindle.com  "}
            d = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))
        self.assertEqual(d["err"], "ok")
        send_book.assert_called_once()

    def test_send_to_device_missing_type_url(self):
        data = {"device_type": "", "device_url": ""}
        d = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))
        self.assertEqual(d["err"], "params.missing")

    def test_send_to_device_unsupported_type(self):
        data = {"device_type": "invalid_device", "device_url": "192.168.1.1:8080"}
        d = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))
        self.assertEqual(d["err"], "device.unsupported")

    def test_send_to_device_permission(self):
        with mock.patch("webserver.services.mail.MailService.send_book", return_value="Yo"):
            with mock_permission() as user:
                user.set_permission("P")
                data = {"device_type": "kindle", "mailbox": "unittest@kindle.com"}
                d = self.json("/api/book/1/send_to_device", method="POST", body=json.dumps(data))
                self.assertEqual(d["err"], "permission")

    def test_delete(self):
        global _app
        with mock.patch.object(_app.settings["legacy"], "delete_book", return_value="Yo") as m:
            # because 'delete' trigger a refresh
            with mock_permission() as user:
                # default
                d = self.json("/api/book/1/delete", method="POST", body="")
                self.assertEqual(d["err"], "ok")
                self.assertEqual(m.call_count, 1)

            with mock_permission() as user:
                user.set_permission("D")  # forbid
                d = self.json("/api/book/1/delete", method="POST", body="")
                self.assertEqual(d["err"], "permission")
                self.assertEqual(m.call_count, 1)

            with mock_permission() as user:
                user.set_permission("d")  # allow
                d = self.json("/api/book/1/delete", method="POST", body="")
                self.assertEqual(d["err"], "ok")
                self.assertEqual(m.call_count, 2)

    def test_read(self):
        with mock.patch("webserver.services.convert.ConvertService.convert_and_save", return_value="Yo"):
            for bid in BIDS:
                rsp = self.fetch("/read/%s" % bid, follow_redirects=False)
                self.assertEqual(rsp.code, 302 if bid == BID_PDF or bid == BID_TXT else 200)

    def test_pdf_read_redirect_requests_inline_preview(self):
        rsp = self.fetch(f"/read/{BID_PDF}", follow_redirects=False)

        self.assertEqual(rsp.code, 302)
        self.assertIn(urllib.parse.quote_plus(f"/api/book/{BID_PDF}.PDF?inline=1"), rsp.headers["Location"])

    def test_read_waits_for_conversion(self):
        with mock.patch("webserver.services.convert.ConvertService.convert_and_save", return_value="Yo"):
            # 非EPUB书籍：转换尚未完成，页面应包含轮询等待逻辑，不能直接初始化阅读器
            for bid in [BID_MOBI, BID_AZW3]:
                rsp = self.fetch("/read/%s" % bid)
                self.assertEqual(rsp.code, 200)
                self.assertIn("waitReady", rsp.body.decode("utf-8"))

            # EPUB书籍：已就绪，直接初始化阅读器，无需轮询
            rsp = self.fetch("/read/%s" % BID_EPUB)
            self.assertEqual(rsp.code, 200)
            self.assertNotIn("waitReady", rsp.body.decode("utf-8"))

    def test_read_prefers_epub_when_other_formats_exist(self):
        book = {
            "id": BID_EPUB,
            "title": "EPUB First",
            "fmt_epub": testdir + "/cases/old.epub",
            "fmt_pdf": testdir + "/cases/old.pdf",
            "fmt_txt": testdir + "/cases/book.txt",
        }
        with mock.patch("webserver.handlers.base.BaseHandler.get_book_or_404", return_value=book):
            rsp = self.fetch("/read/%s" % BID_EPUB, follow_redirects=False)

        self.assertEqual(rsp.code, 200)
        self.assertNotIn("Location", rsp.headers)
        self.assertNotIn("waitReady", rsp.body.decode("utf-8"))

    def test_edit(self):
        body = {
            "id": 5,
            "title": "老人与海",
            "rating": 8,
            "count_visit": 4,
            "count_download": 1,
            "timestamp": "2022-01-20",
            "pubdate": "1999-10-01",
            "collector": "admin",
            "authors": ["海明威"],
            "author": "海明威",
            "tags": ["海明威", "老人与海", "外国文学", "经典", "励志", "小说", "名著", "美国"],
            "author_sort": "海明威",
            "publisher": "上海译文出版社",
            "comments": "本书讲述了一个渔夫的故事。古巴老渔夫圣地亚哥在连续八十四天没捕到鱼的情况下。",
            "series": "x",
            "language": None,
            "isbn": "9787532723447",
            "is_public": True,
            "is_owner": True,
        }
        with mock.patch.object(_app.settings["legacy"], "set_metadata", return_value="Yo"):
            r = self.json("/api/book/1/edit", method="POST", raise_error=True, body=json.dumps(body))
            self.assertEqual(r["err"], "ok")


class TestRefer(TestWithUserLogin):
    def test_refer(self):
        from calibre.ebooks.metadata.book.base import Metadata

        from webserver.plugins.meta.baike.api import BaiduBaikeApi, BaiduBaikeProvider
        from webserver.services.plugin_runtime import PluginRuntime

        plugin_key = BaiduBaikeProvider.manifest["id"]
        metadata = Metadata("冰火魔厨", ["唐家三少"])
        metadata.provider_value = "123"
        metadata.source = "百度百科"
        metadata.comments = "冰与火的魔法故事"
        metadata.tags = ["小说"]
        connections_for = PluginRuntime.connections_for

        def baike_connections(runtime, capability, user_id=None):
            return [
                connection
                for connection in connections_for(runtime, capability, user_id)
                if runtime.plugin_key_of(connection) == plugin_key
            ]

        # Exercise the real provider conversion and runtime in both directions.
        # Isolate external lookups so unrelated enabled sources cannot affect this test.
        with enabled_builtin_plugin(plugin_key):
            with mock.patch.object(PluginRuntime, "connections_for", baike_connections):
                with mock.patch.object(BaiduBaikeApi, "get_book", return_value=metadata):
                    data = self.json("/api/book/1/refer")
                    self.assertEqual(data["err"], "ok")
                    self.assertEqual(len(data["books"]), 1)
                    book = data["books"][0]
                    self.assertEqual(book["title"], "冰火魔厨")
                    self.assertEqual(book["provider_key"], plugin_key)
                    body = urllib.parse.urlencode(
                        {"provider_key": book["provider_key"], "provider_value": book["provider_value"]}
                    )
                    with mock.patch("webserver.handlers.book.set_metadata_preserving_external_paths") as save:
                        result = self.json("/api/book/1/refer", method="POST", body=body)
                    self.assertEqual(result["err"], "ok")
                    save.assert_called_once()
                    self.assertEqual(save.call_args.args[3].authors, ["唐家三少"])


class TestReferCoverUpdate(TestWithUserLogin):
    def test_only_cover_refreshes_timestamp_without_replacing_other_metadata(self):
        from calibre.ebooks.metadata.book.base import Metadata

        db = self._app.settings["legacy"]
        original_mi = db.get_metadata(BID_EPUB, index_is_id=True)

        refer_mi = Metadata("不应写入的标题", ["不应写入的作者"])
        refer_mi.cover_data = ("jpeg", db.cover(BID_TXT, index_is_id=True))

        with mock.patch("webserver.handlers.book.set_metadata_preserving_external_paths") as save_metadata:
            with mock.patch.object(webserver.handlers.book.BookRefer, "plugin_get_book_meta", return_value=refer_mi):
                result = self.json(
                    f"/api/book/{BID_EPUB}/refer",
                    method="POST",
                    body="provider_key=Test&provider_value=cover&only_cover=yes",
                )

        self.assertEqual(result["err"], "ok")
        save_metadata.assert_called_once()
        saved_mi = save_metadata.call_args.args[3]
        self.assertEqual(saved_mi.cover_data, refer_mi.cover_data)
        self.assertNotEqual(int(saved_mi.timestamp.timestamp()), int(original_mi.timestamp.timestamp()))
        self.assertEqual(saved_mi.title, original_mi.title)
        self.assertEqual(saved_mi.authors, original_mi.authors)

    def test_only_cover_rejects_metadata_without_image_bytes(self):
        from calibre.ebooks.metadata.book.base import Metadata

        refer_mi = Metadata("无封面结果")
        refer_mi.cover_data = (None, None)

        with mock.patch.object(webserver.handlers.book.BookRefer, "plugin_get_book_meta", return_value=refer_mi):
            result = self.json(
                f"/api/book/{BID_EPUB}/refer",
                method="POST",
                body="provider_key=Test&provider_value=empty&only_cover=yes",
            )

        self.assertEqual(result["err"], "cover.empty")


class TestReferFailureSummary(TestWithUserLogin):
    malicious_failure = {
        "source": '<img src=x onerror="alert(1)">',
        "code": "bad<code>",
        "message": '<script>alert("x")</script>',
        "details": "must-not-leak",
    }
    escaped_failure = {
        "source": "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;",
        "code": "bad&lt;code&gt;",
        "message": "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;",
    }

    @staticmethod
    def _tasks():
        def failed():
            raise RuntimeError("upstream failed")

        return {
            "working-source": lambda: [
                {
                    "title": "可用结果",
                    "author": "作者",
                    "source": "可用源",
                    "provider_key": "BookSource",
                    "provider_value": "signed-token",
                }
            ],
            "failed-source": failed,
            "tainted-source": lambda: webserver.handlers.book.MetadataSearchResult(
                failures=[TestReferFailureSummary.malicious_failure]
            ),
        }

    def test_non_stream_response_keeps_results_and_reports_failure(self):
        with mock.patch.object(webserver.handlers.book.BookRefer, "_build_search_tasks", return_value=self._tasks()):
            data = self.json("/api/book/1/refer")

        self.assertEqual([book["title"] for book in data["books"]], ["可用结果"])
        self.assertIn(
            {"source": "failed-source", "code": "fetch_failed", "message": "查询失败"},
            data["summary"]["failures"],
        )
        self.assertIn(self.escaped_failure, data["summary"]["failures"])
        self.assertNotIn("details", next(f for f in data["summary"]["failures"] if f == self.escaped_failure))

    def test_stream_ends_with_summary_control_frame(self):
        with mock.patch.object(webserver.handlers.book.BookRefer, "_build_search_tasks", return_value=self._tasks()):
            response = self.fetch("/api/book/1/refer?stream=1", request_timeout=60)

        frames = [json.loads(line) for line in response.body.decode("utf-8").splitlines()]
        self.assertEqual(frames[0]["err"], "ok")
        progress = [frame for frame in frames if frame.get("event") == "progress"]
        self.assertEqual(progress[0], {"event": "progress", "failures": [], "total": 3, "completed": 0})
        self.assertEqual(progress[-1]["completed"], 3)
        self.assertIn("可用结果", [frame.get("title") for frame in frames])
        self.assertEqual(frames[-1]["event"], "summary")
        self.assertIn(self.escaped_failure, frames[-1]["failures"])
        self.assertNotIn("<script>", response.body.decode("utf-8"))

    def test_each_metadata_source_returns_at_most_five_candidates(self):
        handler = webserver.handlers.book.BookRefer.__new__(webserver.handlers.book.BookRefer)
        books, failures = handler._unpack_search_result("many", [{"title": str(index)} for index in range(8)])

        self.assertEqual(len(books), 5)
        self.assertEqual(failures, [])


class TestWereadRefer(TestWithUserLogin):
    api_key = "wrk-metadata-test-only"

    def _clear_connection(self):
        session = get_db()
        connections = (
            session.query(models.PluginConnection)
            .filter(
                models.PluginConnection.owner_type == "user",
                models.PluginConnection.owner_id == 1,
                models.PluginConnection.name == "微信读书",
            )
            .all()
        )
        secret_ids = [connection.secret_id for connection in connections if connection.secret_id]
        for connection in connections:
            session.delete(connection)
        session.commit()
        if secret_ids:
            session.query(models.PluginSecret).filter(models.PluginSecret.id.in_(secret_ids)).delete(synchronize_session=False)
            session.commit()

    def setUp(self):
        super().setUp()
        self._clear_connection()
        self.previous_secret_key = webserver.handlers.book.CONF.get("PLUGIN_SECRET_KEY")
        webserver.handlers.book.CONF["PLUGIN_SECRET_KEY"] = "weread-metadata-test-key"
        from webserver.plugins.combo.weread import WEREAD_PLUGIN_KEY
        from webserver.services.plugin_runtime import ensure_runtime_installations, install_builtin, save_connection

        session = get_db()
        ensure_runtime_installations(session, webserver.handlers.book.CONF)
        self._metadata_installation_states = {}
        for item in session.query(models.PluginInstallation).all():
            definition = session.get(models.PluginDefinition, item.definition_id)
            if (
                item.plugin_key != WEREAD_PLUGIN_KEY
                and definition is not None
                and "metadata.lookup" in (definition.capabilities or [])
            ):
                self._metadata_installation_states[item.id] = (item.enabled, item.status)
                item.enabled = False
        session.commit()
        installation = install_builtin(session, WEREAD_PLUGIN_KEY, installed_by=1)
        save_connection(
            session,
            webserver.handlers.book.CONF,
            installation.id,
            "user",
            1,
            {"api_key": self.api_key},
            name="微信读书",
        )

    def tearDown(self):
        self._clear_connection()
        session = get_db()
        for installation_id, (enabled, status) in self._metadata_installation_states.items():
            installation = session.get(models.PluginInstallation, installation_id)
            installation.enabled = enabled
            installation.status = status
        session.commit()
        if self.previous_secret_key is None:
            webserver.handlers.book.CONF.pop("PLUGIN_SECRET_KEY", None)
        else:
            webserver.handlers.book.CONF["PLUGIN_SECRET_KEY"] = self.previous_secret_key
        super().tearDown()

    @mock.patch("webserver.plugins.combo.weread.metadata.WereadProvider.query")
    def test_configured_connection_joins_existing_metadata_search_and_applies_selection(self, query):
        query.return_value = {
            "results": [
                {
                    "title": "电子书",
                    "books": [
                        {
                            "newRating": 920,
                            "bookInfo": {
                                "bookId": "weread-book-1",
                                "title": "微信读书结果",
                                "author": "测试作者",
                                "publisher": "测试出版社",
                                "intro": "搜索简介",
                                "deepLink": "weread://bookDetail?bookId=weread-book-1",
                            },
                        }
                    ],
                }
            ]
        }
        with mock.patch.dict(webserver.handlers.book.CONF, {"META_SELECTED_SOURCES": []}):
            data = self.json("/api/book/1/refer")

        self.assertEqual(data["err"], "ok")
        self.assertEqual([book["source"] for book in data["books"]], ["微信读书"])
        self.assertEqual(data["books"][0]["provider_key"], "talebook.combo.weread")
        args = query.call_args.args
        self.assertEqual(args[0], self.api_key)
        self.assertEqual(args[1], "search")
        self.assertEqual(args[2]["scope"], 10)

        query.reset_mock()
        query.return_value = {
            "bookId": "weread-book-1",
            "title": "微信读书详情",
            "author": "测试作者",
            "publisher": "测试出版社",
            "intro": "完整简介",
        }
        with mock.patch.object(_app.settings["legacy"], "set_metadata", return_value="ok"):
            result = self.json(
                "/api/book/1/refer",
                method="POST",
                body="provider_key=talebook.combo.weread&provider_value=weread-book-1&only_meta=yes",
            )

        self.assertEqual(result["err"], "ok")
        query.assert_called_once_with(self.api_key, "book_info", {"bookId": "weread-book-1"})


class TestUserSignUp(TestWithUserLogin):
    @classmethod
    def setUpClass(self):
        self.user = _mock_user.start()
        self.user.return_value = 1
        self.mail = _mock_mail.start()
        self.mail.return_value = True
        self.async_service = _mock_service_async_mode.start()
        self.async_service.return_value = False

    @classmethod
    def tearDownClass(self):
        self.delete_user()
        _mock_user.stop()
        _mock_mail.stop()
        _mock_service_async_mode.stop()

    @classmethod
    def get_user(self):
        return get_db().query(models.Reader).filter(models.Reader.username == "unittest")

    @classmethod
    def delete_user(self):
        session = get_db()
        session.query(models.Reader).filter(models.Reader.username == "unittest").delete()
        session.commit()

    def test_signup(self):
        self.delete_user()
        self.mail.reset_mock()

        d = self.json("/api/user/sign_up", method="POST", raise_error=True, body="")
        self.assertEqual(d["err"], "params.invalid")

        body = "email=unittest@gmail.com&nickname=unittest&username=unittest&password=unittest"
        d = self.json("/api/user/sign_up", method="POST", raise_error=True, body=body)
        self.assertEqual(d["err"], "ok")
        self.assertEqual(self.mail.call_count, 1)

        user = self.get_user().first()
        self.assertEqual(user.name, "unittest")
        self.assertEqual(user.email, "unittest@gmail.com")
        self.assertEqual(user.active, False)

        code = "123456"
        rsp = self.fetch("/api/active/%s/%s" % ("unittest", code))
        self.assertEqual(rsp.code, 403)

        message = message_from_string(self.mail.call_args.args[0])
        body = message.get_payload(0).get_payload(decode=True).decode()
        code = body.split("/api/active/unittest/")[1].split()[0]
        rsp = self.fetch("/api/active/%s/%s" % ("unittest", code), follow_redirects=False)
        self.assertEqual(rsp.code, 302)
        user = self.get_user().first()
        self.assertEqual(user.active, True)

        self.user.return_value = user.id
        d = self.json("/api/user/active/send")
        self.assertEqual(d["err"], "ok")
        self.assertEqual(self.mail.call_count, 1)

        # build fake auth header unittest:unittest
        f = FakeHandler()
        f.request.headers["Authorization"] = "xxxxx"
        self.assertEqual(False, BaseHandler.process_auth_header(f))

        f.request.headers["Authorization"] = self.auth("username:password")
        self.assertEqual(False, BaseHandler.process_auth_header(f))

        f.request.headers["Authorization"] = self.auth("unittest:password")
        self.assertEqual(False, BaseHandler.process_auth_header(f))

        ts = int(time.time())
        f.request.headers["Authorization"] = self.auth("unittest:unittest")
        self.assertEqual(True, BaseHandler.process_auth_header(f))
        self.assertTrue(int(f.cookie["invited"]) >= ts)
        self.assertTrue(int(f.cookie["lt"]) >= ts)
        self.assertTrue(int(f.cookie["lt"]) >= ts)

        self.delete_user()

    def auth(self, s):
        return "Basic " + base64.encodebytes(s.encode("ascii")).decode("ascii")

    def test_signup_username_length_boundary(self):
        self.mail.reset_mock()

        # 1个字符：低于最小长度2，应被拒绝
        body = "email=short@gmail.com&nickname=short&username=a&password=unittest"
        d = self.json("/api/user/sign_up", method="POST", raise_error=True, body=body)
        self.assertEqual(d["err"], "params.username.invalid")

        # 2个字符：等于最小长度2，应被接受
        session = get_db()
        session.query(models.Reader).filter(models.Reader.username == "ab").delete()
        session.commit()
        try:
            body = "email=short2@gmail.com&nickname=short2&username=ab&password=unittest"
            d = self.json("/api/user/sign_up", method="POST", raise_error=True, body=body)
            self.assertEqual(d["err"], "ok")
        finally:
            session.query(models.Reader).filter(models.Reader.username == "ab").delete()
            session.commit()


class TestBasicAuthLoginPermission(TestApp):
    usernames = ("tb682_allowed", "tb682_revoked", "tb682_session", "tb682_admin")
    password = "basic-auth-pass"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.delete_users()
        session = get_db()
        now = datetime.datetime(2020, 1, 2, 3, 4, 5)
        permissions = {
            "tb682_allowed": "",
            "tb682_revoked": "L",
            "tb682_session": "",
            "tb682_admin": "",
        }
        for username, permission in permissions.items():
            user = models.Reader(
                username=username,
                name=username,
                email="%s@example.com" % username,
                active=True,
                admin=(username == "tb682_admin"),
                permission=permission,
                create_time=now,
                update_time=now,
                access_time=now,
                extra={"kindle_email": ""},
            )
            user.set_secure_password(cls.password)
            session.add(user)
        session.commit()

    @classmethod
    def tearDownClass(cls):
        cls.delete_users()
        super().tearDownClass()

    @classmethod
    def delete_users(cls):
        session = get_db()
        session.query(models.Reader).filter(models.Reader.username.in_(cls.usernames)).delete(synchronize_session=False)
        session.commit()

    def auth(self, username, password=None):
        token = "%s:%s" % (username, self.password if password is None else password)
        return "Basic " + base64.b64encode(token.encode("utf-8")).decode("ascii")

    def test_basic_auth_rejects_account_without_login_permission(self):
        user = get_db().query(models.Reader).filter(models.Reader.username == "tb682_revoked").first()
        self.assertFalse(user.can_login())

        fake = FakeHandler()
        fake.request.headers["Authorization"] = self.auth("tb682_revoked")
        self.assertFalse(BaseHandler.process_auth_header(fake))
        self.assertNotIn("user_id", fake.cookie)
        self.assertNotIn("lt", fake.cookie)
        self.assertNotIn("invited", fake.cookie)

        rsp = self.fetch("/api/user/info", headers={"Authorization": self.auth("tb682_revoked")})
        self.assertEqual(rsp.code, 200)
        self.assertFalse(json.loads(rsp.body)["user"]["is_login"])
        for header in rsp.headers.get_list("Set-Cookie"):
            self.assertNotIn("user_id=", header)
            self.assertNotIn("lt=", header)

    def test_basic_auth_accepts_account_with_login_permission(self):
        fake = FakeHandler()
        fake.request.headers["Authorization"] = self.auth("tb682_allowed")
        self.assertTrue(BaseHandler.process_auth_header(fake))
        self.assertIn("user_id", fake.cookie)
        self.assertIn("lt", fake.cookie)

        rsp = self.fetch("/api/user/info", headers={"Authorization": self.auth("tb682_allowed")})
        self.assertEqual(rsp.code, 200)
        data = json.loads(rsp.body)
        self.assertTrue(data["user"]["is_login"])
        self.assertEqual(data["user"]["username"], "tb682_allowed")
        cookies = rsp.headers.get_list("Set-Cookie")
        self.assertTrue(any(header.startswith("user_id=") for header in cookies))
        self.assertTrue(any(header.startswith("lt=") for header in cookies))

    def test_sign_in_rejects_account_without_login_permission(self):
        body = urllib.parse.urlencode({"username": "tb682_revoked", "password": self.password})
        rsp = self.json("/api/user/sign_in", method="POST", body=body)
        self.assertEqual(rsp["err"], "permission")

    def test_revoking_login_permission_invalidates_existing_session(self):
        user = get_db().query(models.Reader).filter(models.Reader.username == "tb682_session").first()
        try:
            with mock.patch.object(BaseHandler, "user_id", return_value=user.id):
                before = self.json("/api/user/devices")
                self.assertEqual(before["err"], "ok")

                session = get_db()
                session.get(models.Reader, user.id).set_permission("L")
                session.commit()

                after = self.json("/api/user/devices")
                self.assertEqual(after["err"], "user.need_login")
                info = self.json("/api/user/info")
                self.assertFalse(info["user"]["is_login"])
        finally:
            session = get_db()
            session.get(models.Reader, user.id).permission = ""
            session.commit()

    def test_revoked_cookie_does_not_authorize_private_books(self):
        user = get_db().query(models.Reader).filter(models.Reader.username == "tb682_revoked").one()
        fake = FakeHandler()
        fake.admin_user = None
        cookies = {"user_id": str(user.id).encode(), "lt": str(int(time.time())).encode()}
        with (
            mock.patch.object(fake, "get_secure_cookie", side_effect=cookies.get),
            temporary_book_scope(BID_EPUB, "private", collector_id=user.id),
        ):
            self.assertIsNone(fake.user_id())
            self.assertFalse(fake.can_view_book(BID_EPUB))
            self.assertIn(BID_EPUB, fake._get_private_book_ids())

    def test_revoked_admin_identity_is_not_restored_from_existing_cookie(self):
        session = get_db()
        admin = session.query(models.Reader).filter(models.Reader.username == "tb682_admin").first()
        user = session.query(models.Reader).filter(models.Reader.username == "tb682_session").first()
        fake = FakeHandler()
        fake.admin_user = None
        auth_cookies = {"admin_id": str(admin.id)}

        with (
            mock.patch.object(BaseHandler, "user_id", return_value=user.id),
            mock.patch.object(
                BaseHandler,
                "get_secure_cookie",
                side_effect=lambda key: auth_cookies.get(key),
            ),
        ):
            self.assertEqual(BaseHandler.get_current_user(fake), user)
            self.assertEqual(fake.admin_user.id, admin.id)

            try:
                admin.set_permission("L")
                session.commit()
                fake.admin_user = None
                self.assertEqual(BaseHandler.get_current_user(fake), user)
                self.assertIsNone(fake.admin_user)
            finally:
                admin.permission = ""
                session.commit()


class TestProcessAuthHeader(TestApp):
    username = "tb648basic"
    password = "pa:ss:word"

    @classmethod
    def setUpClass(cls):
        session = get_db()
        session.query(models.Reader).filter(models.Reader.username == cls.username).delete(synchronize_session=False)
        now = datetime.datetime.now()
        user = models.Reader(
            username=cls.username,
            name=cls.username,
            email="tb648basic@example.com",
            active=True,
            admin=False,
            permission="",
            create_time=now,
            update_time=now,
            access_time=now,
            extra={"kindle_email": ""},
        )
        user.set_secure_password(cls.password)
        session.add(user)
        session.commit()

    @classmethod
    def tearDownClass(cls):
        session = get_db()
        session.query(models.Reader).filter(models.Reader.username == cls.username).delete(synchronize_session=False)
        session.commit()

    @staticmethod
    def basic(credentials):
        return "Basic " + base64.b64encode(credentials).decode("ascii")

    def test_malformed_basic_headers_return_false_without_raising(self):
        malformed = [
            "",
            "xxxxx",
            "Bearer token",
            "Basic ",
            "Basic !!!not-base64!!!",
            "Basic dXNlcg",
            "Basic /w==",
            "Basic \u7528\u6237",
            self.basic(b"no-colon-here"),
            self.basic(b":" + self.password.encode("ascii")),
            self.basic(self.username.encode("ascii") + b":"),
            self.basic(b":"),
            self.basic(self.username.encode("ascii") + b":wrong"),
        ]
        for header in malformed:
            handler = FakeHandler()
            handler.request.headers["Authorization"] = header
            self.assertFalse(BaseHandler.process_auth_header(handler), header)
            self.assertEqual(handler.cookie, {}, header)

    def test_password_with_colons_authenticates(self):
        handler = FakeHandler()
        credentials = (self.username + ":" + self.password).encode("ascii")
        handler.request.headers["Authorization"] = self.basic(credentials)
        self.assertTrue(BaseHandler.process_auth_header(handler))
        self.assertIn("lt", handler.cookie)
        self.assertIn("invited", handler.cookie)


class TestWithAdminUser(TestApp):
    @classmethod
    def setUpClass(self):
        self.user = _mock_user.start()
        self.user.return_value = 1

    @classmethod
    def tearDownClass(self):
        _mock_user.stop()


class TestAdmin(TestWithAdminUser):
    def test_admin_users(self):
        d = self.json("/api/admin/users")
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["users"]["total"], 31)

    def test_admin_settings(self):
        d = self.json("/api/admin/settings")
        self.assertEqual(d["err"], "ok")
        self.assertTrue(len(d["settings"]) > 10)

        with mock.patch.object(loader.SettingsLoader, "set_store_path", return_value="/tmp/"):
            req = {"site_title": "abc", "not_work": "en"}
            d = self.json("/api/admin/settings", method="POST", body=json.dumps(req))
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["rsp"]["site_title"], "abc")
            self.assertTrue("not_work" not in d["rsp"])

    def test_admin_settings_rejects_inconsistent_chunk_sizes(self):
        """分片大小配置必须满足 总大小 ≥ 触发阈值 ≥ 单分片大小，否则保存被拒"""
        with mock.patch.object(loader.SettingsLoader, "set_store_path", return_value="/tmp/"):
            # 单分片大小大于触发阈值，违反约束，应返回 params.upload_size_order
            req = {
                "UPLOAD_CHUNK_ENABLED": True,
                "UPLOAD_CHUNK_THRESHOLD": "8MB",
                "UPLOAD_CHUNK_SIZE": "50MB",
                "MAX_UPLOAD_SIZE": "100MB",
            }
            d = self.json("/api/admin/settings", method="POST", body=json.dumps(req))
            self.assertEqual(d["err"], "params.upload_size_order")

    def test_admin_settings_accepts_consistent_chunk_sizes(self):
        """总大小 ≥ 阈值 ≥ 单分片 的合法配置应保存成功"""
        with mock.patch.object(loader.SettingsLoader, "set_store_path", return_value="/tmp/"):
            req = {
                "UPLOAD_CHUNK_ENABLED": True,
                "UPLOAD_CHUNK_THRESHOLD": "8MB",
                "UPLOAD_CHUNK_SIZE": "4MB",
                "MAX_UPLOAD_SIZE": "100MB",
            }
            d = self.json("/api/admin/settings", method="POST", body=json.dumps(req))
            self.assertEqual(d["err"], "ok")

    def test_admin_settings_saves_upload_book_limit_for_the_upload_dialog(self):
        conf = loader.get_settings()
        with (
            mock.patch.dict(conf, {"MAX_UPLOAD_BOOKS": 10}),
            mock.patch.object(loader.SettingsLoader, "set_store_path", return_value="/tmp/"),
            mock.patch.object(loader.SettingsLoader, "dumpfile") as dump,
            mock.patch("webserver.handlers.admin.SettingsSaverLogic.update_nuxtjs_env"),
        ):
            saved = self.json("/api/admin/settings", method="POST", body=json.dumps({"MAX_UPLOAD_BOOKS": "3"}))
            self.assertEqual(saved["err"], "ok")
            self.assertEqual(saved["rsp"]["MAX_UPLOAD_BOOKS"], 3)
            dump.assert_called_once()
            self.assertEqual(self.json("/api/admin/settings")["settings"]["MAX_UPLOAD_BOOKS"], 3)
            self.assertEqual(self.json("/api/user/info")["sys"]["upload"]["max_books"], 3)

    def test_admin_settings_rejects_invalid_upload_book_limits(self):
        conf = loader.get_settings()
        with mock.patch.dict(conf, {"MAX_UPLOAD_BOOKS": 10}), mock.patch.object(loader.SettingsLoader, "dumpfile") as dump:
            for value in (0, -2, 1.5, True, None, "", "2.5", 2**53):
                with self.subTest(value=value):
                    rejected = self.json("/api/admin/settings", method="POST", body=json.dumps({"MAX_UPLOAD_BOOKS": value}))
                    self.assertEqual(rejected["err"], "params.max_upload_books")
            self.assertEqual(conf["MAX_UPLOAD_BOOKS"], 10)
            dump.assert_not_called()


class TestOpds(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        settings = mock.patch.dict(main.CONF, {"OPDS_ENABLED": True})
        settings.start()
        self.addCleanup(settings.stop)

    def parse_xml(self, text):
        from xml.parsers.expat import ParserCreate

        ParserCreate().Parse(text, True)

    def opds_v1_urls(self):
        return [
            "/opds/",
            "/opds/nav/%s" % b"Otitle".hex(),
            "/opds/category/%s/%s" % (b"tags".hex(), b"I71:tags".hex()),
            "/opds/categorygroup/%s/%s" % (b"tags".hex(), b"C".hex()),
            "/opds/search/%s" % urllib.parse.quote("韩寒"),
        ]

    def test_opds(self):
        rsp = self.fetch("/opds/")
        self.assertEqual(rsp.code, 200)
        self.parse_xml(rsp.body)

    def test_opds_nav(self):
        rsp = self.fetch("/opds/nav/4e617574686f7273?offset=1")
        self.assertEqual(rsp.code, 200)
        self.parse_xml(rsp.body)

    def test_opds_nav2(self):
        main.CONF["opds_max_ungrouped_items"] = 2
        navs = [
            b"Nauthors",
            b"Nlanguages",
            b"Npublisher",
            b"Nrating",
            b"Nseries",
            b"Ntags",
            b"Onewest",
            b"Otitle",
        ]
        groups = [
            2,
            main.CONF["opds_max_ungrouped_items"],
        ]
        for nav in navs:
            url = "/opds/nav/%s" % nav.hex()
            for g in groups:
                main.CONF["opds_max_ungrouped_items"] = g
                rsp = self.fetch(url)
                self.assertEqual(rsp.code, 200)
                self.parse_xml(rsp.body)

    def test_opds_category(self):
        a = b"tags".hex()
        b = b"I71:tags".hex()
        rsp = self.fetch("/opds/category/%s/%s" % (a, b))
        self.assertEqual(rsp.code, 200)
        self.parse_xml(rsp.body)

    @unittest.skip("category里的search功能暂时搞不懂，以后考虑删掉")
    def test_opds_category_search(self):
        b = ("I" + urllib.parse.quote("韩寒") + ":authors").encode("UTF-8").hex()
        a = b"search".hex()
        b = b"I5:authors".hex()
        b = "I文学:tags".encode("UTF-8").hex()
        rsp = self.fetch("/opds/category/%s/%s" % (a, b))
        self.assertEqual(rsp.code, 200, rsp.body)
        self.parse_xml(rsp.body)

    def test_opds_category_group(self):
        a = b"tags".hex()
        b = b"C".hex()
        rsp = self.fetch("/opds/categorygroup/%s/%s" % (a, b))
        self.assertEqual(rsp.code, 200)
        self.parse_xml(rsp.body)

    def test_opds_search(self):
        rsp = self.fetch("/opds/search/%s" % urllib.parse.quote("韩寒"))
        self.assertEqual(rsp.code, 200)
        self.parse_xml(rsp.body)

    def test_opds_search_not_found(self):
        rsp = self.fetch("/opds/search/%s" % urllib.parse.quote("TALEBOOK_NOEXIST_QUERY_XYZ"))
        self.assertEqual(rsp.code, 404)

    def test_opds_without_login(self):
        with mock.patch.dict(main.CONF, {"INVITE_MODE": True, "OPDS_ENABLED": False}):
            rsp = self.fetch("/opds/nav/%s" % b"Otitle".hex())
            self.assertEqual(rsp.code, 401)

    def test_opds_v1_routes_rejected_when_disabled(self):
        with mock.patch.dict(main.CONF, {"OPDS_ENABLED": False, "INVITE_MODE": False}):
            for url in self.opds_v1_urls():
                with self.subTest(url=url):
                    rsp = self.fetch(url, follow_redirects=False)
                    self.assertEqual(rsp.code, 302)
                    self.assertIn("err=opds_disabled", rsp.headers["Location"])

    def test_opds_v1_routes_available_when_enabled(self):
        with mock.patch.dict(main.CONF, {"OPDS_ENABLED": True, "INVITE_MODE": False}):
            for url in self.opds_v1_urls():
                with self.subTest(url=url):
                    rsp = self.fetch(url)
                    self.assertEqual(rsp.code, 200, rsp.body)
                    self.parse_xml(rsp.body)


class TestOpds2(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        settings = mock.patch.dict(main.CONF, {"OPDS_ENABLED": True, "opds_max_ungrouped_items": 100})
        settings.start()
        self.addCleanup(settings.stop)

    def opds_feed(self, url):
        response = self.fetch(url.removeprefix(self.get_url("")))
        self.assertEqual(response.code, 200, response.body)
        self.assertEqual(response.headers["Content-Type"], "application/opds+json")
        return json.loads(response.body)

    def test_catalog_navigation_pagination_and_legacy_atom(self):
        with mock.patch.dict(main.CONF, {"opds_max_items": 1}):
            root = self.opds_feed("/opds/v2/")
            self.assertEqual(root["links"][0]["href"], self.get_url("/opds/v2/"))
            title_url = next(link["href"] for link in root["navigation"] if link["href"].endswith(b"Otitle".hex()))
            first = self.opds_feed(title_url)
            links = {link["rel"]: link["href"] for link in first["links"]}
            page2 = self.opds_feed(links["next"])
            self.assertEqual(page2["metadata"]["currentPage"], 2)
            self.assertEqual(len(page2["publications"]), 1)
            self.assertNotEqual(first["publications"], page2["publications"])
            last = self.opds_feed(links["last"])
            self.assertEqual(last["metadata"]["currentPage"], first["metadata"]["numberOfItems"])
            self.assertFalse(any(link["rel"] == "next" for link in last["links"]))
            authors_url = next(link["href"] for link in root["navigation"] if link["href"].endswith(b"Nauthors".hex()))
            categories = self.opds_feed(authors_url)
            category = self.opds_feed(categories["navigation"][0]["href"])
            self.assertIn("publications", category)

        legacy = self.fetch("/opds/")
        self.assertEqual(legacy.code, 200)
        self.assertTrue(legacy.headers["Content-Type"].startswith("application/atom+xml"))
        self.assertIn(b"/opds/nav/", legacy.body)

    def test_category_groups_link_to_category_navigation(self):
        with mock.patch.dict(main.CONF, {"opds_max_ungrouped_items": 2}):
            groups = self.opds_feed("/opds/v2/nav/" + b"Nauthors".hex())
            group = self.opds_feed(groups["navigation"][0]["href"])
            category = self.opds_feed(group["navigation"][0]["href"])
            self.assertTrue(category["publications"])

    def test_search_template_and_empty_results(self):
        root = self.opds_feed("/opds/v2/")
        search = next(link for link in root["links"] if link["rel"] == "search")
        self.assertTrue(search["templated"])
        self.assertEqual(search["href"], self.get_url("/opds/v2/search{?query}"))
        search_url = "/opds/v2/search?" + urllib.parse.urlencode({"query": "韩寒"})
        result = self.opds_feed(search_url)
        self.assertGreater(result["metadata"]["numberOfItems"], 0)
        self.assertEqual(result["links"][0]["href"], self.get_url(search_url))
        traditional_url = "/opds/v2/search?" + urllib.parse.urlencode({"query": "韓寒"})
        self.assertEqual(self.opds_feed(traditional_url)["publications"], result["publications"])
        empty = self.opds_feed("/opds/v2/search?query=TALEBOOK_NOEXIST_QUERY_XYZ%2B")
        self.assertEqual(empty["publications"], [])
        self.assertEqual(empty["metadata"]["numberOfItems"], 0)
        self.assertTrue(empty["links"][0]["href"].endswith("TALEBOOK_NOEXIST_QUERY_XYZ%2B"))

    def test_epub_publication_links_and_byte_range(self):
        with mock.patch.dict(main.CONF, {"ALLOW_GUEST_DOWNLOAD": True}):
            feed = self.opds_feed("/opds/v2/nav/" + b"Otitle".hex())
            book = next(
                item
                for item in feed["publications"]
                if any(link["href"] == self.get_url(f"/api/book/{BID_EPUB}.epub?from=opds") for link in item["links"])
            )
            self.assertEqual(book["images"][0]["href"], self.get_url(f"/get/cover/{BID_EPUB}.jpg"))
            self.assertTrue(all(link["rel"] == "http://opds-spec.org/acquisition" for link in book["links"]))
            download = next(link for link in book["links"] if link["type"] == "application/epub+zip")
            url = download["href"].removeprefix(self.get_url(""))
            head = self.fetch(url, method="HEAD")
            self.assertEqual(head.code, 200)
            self.assertEqual(head.headers["Accept-Ranges"], "bytes")
            response = self.fetch(url, headers={"Range": "bytes=0-0"})
            self.assertEqual(response.code, 206, response.body)
            self.assertEqual(response.body, b"P")
            self.assertEqual(response.headers["Content-Range"], f"bytes 0-0/{head.headers['Content-Length']}")
            self.assertTrue(response.headers["Content-Disposition"].startswith("attachment;"))

    def test_private_books_are_filtered_and_link_prefix_is_applied(self):
        with (
            mock.patch.object(BaseHandler, "_get_private_book_ids", return_value={BID_EPUB}),
            mock.patch.dict(main.CONF, {"opds_url_prefix": "/library"}),
        ):
            root = self.opds_feed("/opds/v2/")
            self.assertEqual(root["links"][0]["href"], self.get_url("/library/opds/v2/"))
            self.assertTrue(all(link["href"].startswith(self.get_url("/library/opds/v2/")) for link in root["navigation"]))
            feed = self.opds_feed("/opds/v2/nav/" + b"Otitle".hex())
            links = [link["href"] for book in feed["publications"] for link in book["links"]]
            self.assertTrue(links)
            self.assertTrue(all(href.startswith(self.get_url("/library/")) for href in links))
            self.assertNotIn(self.get_url(f"/library/api/book/{BID_EPUB}.epub?from=opds"), links)
            self.assertTrue(any(href.endswith(".epub?from=opds") for href in links))

    def test_v2_checks_invitation_and_service_setting(self):
        with mock.patch.dict(main.CONF, {"INVITE_MODE": True}):
            response = self.fetch("/opds/v2/", follow_redirects=False)
            self.assertEqual(response.code, 401)
            self.assertEqual(response.headers["WWW-Authenticate"], "Basic")
        with mock.patch.dict(main.CONF, {"OPDS_ENABLED": False}):
            for url in (
                "/opds/v2/",
                "/opds/v2/nav/" + b"Otitle".hex(),
                "/opds/v2/category/" + b"tags".hex() + "/" + b"I71:tags".hex(),
                "/opds/v2/categorygroup/" + b"tags".hex() + "/" + b"C".hex(),
                "/opds/v2/search?query=" + urllib.parse.quote("韩寒"),
            ):
                with self.subTest(url=url):
                    self.assertEqual(self.fetch(url, follow_redirects=False).code, 404)
        self.assertEqual(self.fetch("/opds/v2/nav/f").code, 404)

    def test_v2_links_prefer_explicit_site_url(self):
        with mock.patch.dict(main.CONF, {"SITE_URL": "https://books.example.com/"}):
            root = self.opds_feed("/opds/v2/")
        self.assertEqual(root["links"][0]["href"], "https://books.example.com/opds/v2/")
        self.assertTrue(all(link["href"].startswith("https://books.example.com/opds/v2/") for link in root["navigation"]))

    def test_v2_links_use_public_proxy_host(self):
        response = self.fetch("/opds/v2/", headers={"X-Forwarded-Host": "books.example.test:8443"})
        self.assertEqual(response.code, 200)
        root = json.loads(response.body)
        self.assertEqual(root["links"][0]["href"], "http://books.example.test:8443/opds/v2/")
        self.assertTrue(root["navigation"])
        for link in root["navigation"]:
            with self.subTest(href=link["href"]):
                url = urllib.parse.urlsplit(link["href"])
                self.assertEqual(url.scheme, "http")
                self.assertEqual(url.hostname, "books.example.test")
                self.assertEqual(url.port, 8443)


class TestJsonResponse(TestApp):
    def raise_(self, err):
        raise err

    def run_js(self, handler, func):
        asyncio.run(webserver.handlers.base.js(func)(handler))

    def test_err_returns_generic_message_and_logs_exception(self):
        f = FakeHandler()
        f.request.headers = {"Origin": "https://evil.example"}
        f.request.host = "talebook.example"
        f.site_url = "http://talebook.example"
        with mock.patch("webserver.handlers.base.logging.exception") as log_exception:
            self.run_js(f, lambda x: self.raise_(RuntimeError("secret /srv/app/db.sqlite")))
        self.assertEqual(f.rsp["err"], "exception")
        self.assertEqual(f.rsp["msg"], webserver.i18n.gettext("系统异常"))
        self.assertNotIn("RuntimeError", json.dumps(f.rsp))
        self.assertNotIn("/srv/app", json.dumps(f.rsp))
        log_exception.assert_called_once()
        self.assertEqual(
            f.rsp_headers,
            {"Cache-Control": "max-age=0"},
        )

    def test_cors_rejects_arbitrary_origin(self):
        f = FakeHandler()
        f.request.headers = {"Origin": "https://evil.example"}
        f.request.host = "talebook.example"
        f.site_url = "http://talebook.example"
        f.set_cors_headers()
        self.assertEqual(f.rsp_headers, {})

    def test_cors_rejects_same_host_with_different_scheme(self):
        for scheme, other in (("https", "http"), ("http", "https")):
            with self.subTest(scheme=scheme):
                handler = FakeHandler()
                handler.request.protocol = scheme
                handler.request.host = "talebook.example"
                handler.site_url = f"{scheme}://talebook.example/base"
                handler.request.headers = {"Origin": f"{other}://talebook.example"}
                handler.set_cors_headers()
                self.assertEqual(handler.rsp_headers, {})

    def test_cors_allows_only_site_origin(self):
        f = FakeHandler()
        f.request.headers = {"Origin": "http://talebook.example"}
        f.request.host = "talebook.example"
        f.site_url = "http://talebook.example/base"
        f.set_cors_headers()
        self.assertEqual(
            f.rsp_headers,
            {
                "Access-Control-Allow-Origin": "http://talebook.example",
                "Access-Control-Allow-Credentials": "true",
            },
        )

    def test_finish(self):
        f = FakeHandler()
        with mock.patch("traceback.format_exc", return_value=""):
            self.run_js(f, lambda x: self.raise_(web.Finish()))
        self.assertEqual(f.rsp, None)
        self.assertEqual(f.rsp_headers, {})


class TestCorsHeaders(TestWithUserLogin):
    evil_origin = "https://evil.example"

    def test_api_does_not_reflect_arbitrary_origin(self):
        response = self.fetch("/api/index", headers={"Origin": self.evil_origin})
        self.assertEqual(response.code, 200)
        self.assertIsNone(response.headers.get("Access-Control-Allow-Origin"))
        self.assertIsNone(response.headers.get("Access-Control-Allow-Credentials"))
        self.assertNotIn(self.evil_origin, response.body.decode("utf-8"))

    def test_api_allows_only_same_origin(self):
        origin = self.get_url("").rstrip("/")
        response = self.fetch("/api/index", headers={"Origin": origin})
        self.assertEqual(response.code, 200)
        self.assertEqual(response.headers.get("Access-Control-Allow-Origin"), origin)
        self.assertEqual(response.headers.get("Access-Control-Allow-Credentials"), "true")

    def test_streaming_list_does_not_reflect_arbitrary_origin(self):
        response = self.fetch(
            "/api/library?stream=1", headers={"Origin": self.evil_origin}, request_timeout=60
        )
        self.assertEqual(response.code, 200)
        self.assertIsNone(response.headers.get("Access-Control-Allow-Origin"))
        self.assertIsNone(response.headers.get("Access-Control-Allow-Credentials"))

    def test_streaming_scoped_books_does_not_reflect_arbitrary_origin(self):
        response = self.fetch(
            "/api/scopedbooks?stream=1", headers={"Origin": self.evil_origin}, request_timeout=60
        )
        self.assertEqual(response.code, 200)
        self.assertIsNone(response.headers.get("Access-Control-Allow-Origin"))
        self.assertIsNone(response.headers.get("Access-Control-Allow-Credentials"))

    def test_streaming_refer_does_not_reflect_arbitrary_origin(self):
        with mock.patch.object(webserver.handlers.book.BookRefer, "_build_search_tasks", return_value={}):
            response = self.fetch(
                "/api/book/1/refer?stream=1", headers={"Origin": self.evil_origin}, request_timeout=60
            )
        self.assertEqual(response.code, 200)
        self.assertIsNone(response.headers.get("Access-Control-Allow-Origin"))
        self.assertIsNone(response.headers.get("Access-Control-Allow-Credentials"))

    def test_unhandled_exception_returns_generic_error_and_logs_traceback(self):
        with (
            mock.patch.object(
                webserver.handlers.book.utils.BookFormatter,
                "format",
                side_effect=RuntimeError("secret /srv/app/database.db"),
            ),
            mock.patch("webserver.handlers.base.logging.exception") as log_exception,
        ):
            response = self.fetch("/api/book/1")
        self.assertEqual(response.code, 200)
        data = json.loads(response.body)
        self.assertEqual(data["err"], "exception")
        self.assertEqual(data["msg"], webserver.i18n.gettext("系统异常"))
        self.assertNotIn("RuntimeError", response.body.decode("utf-8"))
        self.assertNotIn("/srv/app", response.body.decode("utf-8"))
        self.assertNotIn("Traceback", response.body.decode("utf-8"))
        log_exception.assert_called_once()


class TestInviteMode(TestApp):
    def setUp(self):
        self._previous_opds_enabled = main.CONF.get("OPDS_ENABLED", True)
        main.CONF["INVITE_MODE"] = True
        main.CONF["OPDS_ENABLED"] = True
        TestApp.setUp(self)

    def tearDown(self):
        main.CONF["OPDS_ENABLED"] = self._previous_opds_enabled
        main.CONF["INVITE_MODE"] = False
        TestApp.tearDown(self)

    def test_index(self):
        d = self.json("/api/index")
        self.assertEqual(d["err"], "not_invited")

        d = self.json("/api/book/1")
        self.assertEqual(d["err"], "not_invited")

        r = self.fetch("/api/book/1.epub")
        self.assertEqual(r.code, 401)

    def test_opds_index(self):
        r = self.fetch("/opds/")
        self.assertEqual(r.code, 401)

        r = self.fetch("/opds/nav/4e617574686f7273?offset=1")
        self.assertEqual(r.code, 401)


class TestBookDetailScope(TestApp):
    """私有书籍详情页访问权限测试"""

    def test_guest_cannot_access_private_book(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            d = self.json("/api/book/%d" % BID_EPUB)
            self.assertEqual(d["err"], "book.not_found")

    def test_owner_can_access_private_book(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                d = self.json("/api/book/%d" % BID_EPUB)
                self.assertEqual(d["err"], "ok")

    def test_other_user_cannot_access_private_book(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                d = self.json("/api/book/%d" % BID_EPUB)
                self.assertEqual(d["err"], "book.not_found")

    def test_admin_can_access_private_book_owned_by_other_user(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=2):
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                d = self.json("/api/book/%d" % BID_EPUB)
                self.assertEqual(d["err"], "ok")

    def test_private_book_resources_use_authenticated_origin_when_static_host_is_set(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=2):
            with temporary_static_host("cdn.example"):
                with mock.patch.object(BaseHandler, "user_id", return_value=1):
                    d = self.json(
                        "/api/book/%d" % BID_EPUB,
                        headers={"X-Forwarded-Host": "books.example"},
                    )
            self.assertEqual(urllib.parse.urlsplit(d["book"]["img"]).netloc, "books.example")
            self.assertEqual(urllib.parse.urlsplit(d["book"]["thumb"]).netloc, "books.example")
            self.assertTrue(d["book"]["files"])
            for item in d["book"]["files"]:
                self.assertEqual(urllib.parse.urlsplit(item["href"]).netloc, "books.example")

    def test_public_book_resources_keep_using_static_host(self):
        with temporary_book_scope(BID_EPUB, "public", collector_id=1):
            with temporary_static_host("cdn.example"):
                d = self.json(
                    "/api/book/%d" % BID_EPUB,
                    headers={"X-Forwarded-Host": "books.example"},
                )
            self.assertEqual(urllib.parse.urlsplit(d["book"]["img"]).netloc, "cdn.example")
            self.assertEqual(urllib.parse.urlsplit(d["book"]["thumb"]).netloc, "cdn.example")
            self.assertTrue(d["book"]["files"])
            for item in d["book"]["files"]:
                self.assertEqual(urllib.parse.urlsplit(item["href"]).netloc, "cdn.example")

    def test_guest_can_access_public_book(self):
        with temporary_book_scope(BID_EPUB, "public", collector_id=1):
            d = self.json("/api/book/%d" % BID_EPUB)
            self.assertEqual(d["err"], "ok")

    def test_library_hides_private_book_from_guest(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            d = self.json("/api/library")
            self.assertEqual(d["err"], "ok")
            ids = [b["id"] for b in d["books"]]
            self.assertNotIn(BID_EPUB, ids)

    def test_library_shows_private_book_to_owner(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                d = self.json("/api/library")
                self.assertEqual(d["err"], "ok")
                ids = [b["id"] for b in d["books"]]
                self.assertIn(BID_EPUB, ids)

    def test_library_hides_private_book_from_other_user(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                d = self.json("/api/library")
                self.assertEqual(d["err"], "ok")
                ids = [b["id"] for b in d["books"]]
                self.assertNotIn(BID_EPUB, ids)

    def test_filtered_library_count_and_book_detail_share_book_visibility(self):
        library_url = "/api/library?format=TXT&size=1&query=" + Q("自由路")
        detail_url = "/api/book/%d" % BID_TXT
        with temporary_book_scope(BID_TXT, "private", collector_id=2):
            for user_id in (None, 3):
                with self.subTest(user_id=user_id), mock.patch.object(BaseHandler, "user_id", return_value=user_id):
                    result = self.json(library_url)
                    self.assertEqual((result["err"], result["total"], result["books"]), ("ok", 0, []))
                    self.assertEqual(self.json(detail_url)["err"], "book.not_found")

            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                result = self.json(library_url)
                detail = self.json(detail_url)
                self.assertEqual((result["err"], result["total"]), ("ok", 1))
                self.assertEqual([book["id"] for book in result["books"]], [BID_TXT])
                self.assertEqual(detail["err"], "ok")
                self.assertEqual([file["format"].upper() for file in detail["book"]["files"]], ["TXT"])

    def test_admin_search_shows_private_book_owned_by_other_user(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=2):
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                d = self.json("/api/search?name=A")
                self.assertEqual(d["err"], "ok")
                ids = [book["id"] for book in d["books"]]
                self.assertIn(BID_EPUB, ids)

    def test_other_user_cannot_download_private_book_by_direct_url(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                rsp = self.fetch("/api/book/%d.epub" % BID_EPUB)
                self.assertEqual(rsp.code, 404)

    def test_admin_can_download_private_book_owned_by_other_user(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=2):
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                rsp = self.fetch("/api/book/%d.epub" % BID_EPUB)
                self.assertEqual(rsp.code, 200)
                self.assertGreater(len(rsp.body), 0)
                self.assertNotEqual(rsp.headers.get("Content-Type"), "application/json; charset=UTF-8")

    def test_other_user_cannot_read_private_book_by_direct_url(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                rsp = self.fetch("/read/%d" % BID_EPUB)
                self.assertEqual(rsp.code, 404)

    def test_other_user_cannot_read_private_epub_content_by_direct_url(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                rsp = self.fetch("/get/extract/%d/content.opf" % BID_EPUB)
                self.assertEqual(rsp.code, 404)

    def test_guest_cannot_get_private_book_cover_by_direct_url(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            rsp = self.fetch("/get/cover/%d.jpg" % BID_EPUB)
            self.assertEqual(rsp.code, 404)


def setUpModule():
    os.environ["ASYNC_TEST_TIMEOUT"] = "60"
    if _app is None:
        setup_server()
        setup_mock_user()
        setup_mock_sendmail()
        setup_mock_service()


class TestGetUploadSize(unittest.TestCase):
    """Tornado max_buffer_size 应覆盖所有接口最大的合法单请求。"""

    def test_uses_max_upload_size_when_larger_than_chunk(self):
        from webserver import main
        from webserver.handlers.book import CONF

        with mock.patch.dict(
            CONF,
            {"UPLOAD_CHUNK_ENABLED": True, "MAX_UPLOAD_SIZE": "100MB", "UPLOAD_CHUNK_SIZE": "4MB"},
        ):
            self.assertEqual(main.get_upload_size(), 100 * 1024 * 1024)

    def test_uses_chunk_size_when_larger_than_max_upload(self):
        from webserver import main
        from webserver.handlers.book import CONF

        with mock.patch.dict(
            CONF,
            {"UPLOAD_CHUNK_ENABLED": True, "MAX_UPLOAD_SIZE": "100MB", "UPLOAD_CHUNK_SIZE": "200MB"},
        ):
            self.assertEqual(main.get_upload_size(), 200 * 1024 * 1024)


if __name__ == "__main__":
    """
    logging.basicConfig(
        level=logging.DEBUG,
        datefmt="%Y-%m-%d %H:%M:%S",
        filename="/data/log/unittest.log",
        format="%(asctime)s %(levelname)7s %(pathname)s:%(lineno)d %(message)s",
    )"""
    unittest.main()
