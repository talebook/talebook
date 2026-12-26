#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Regression tests for the browse (v) capability permission."""

import contextlib
import json
from unittest import mock

from tests.test_main import (
    Q,
    TestApp,
    TestWithAdminUser,
    TestWithUserLogin,
    get_db,
    mock_permission,
)
from tests.test_main import setUpModule as init
from webserver import main
from webserver.handlers.base import BaseHandler
from webserver.models import Reader


def setUpModule():
    init()


@contextlib.contextmanager
def temporary_user_permission(user_id, permission):
    session = get_db()
    user = session.get(Reader, user_id)
    original = user.permission
    user.set_permission(permission)
    session.commit()
    try:
        yield
    finally:
        session = get_db()
        user = session.get(Reader, user_id)
        user.permission = original
        session.commit()


class TestViewPermissionGuest(TestApp):
    def test_guest_can_still_browse_library_and_metadata(self):
        library = self.json("/api/library")
        self.assertEqual(library["err"], "ok")
        self.assertGreater(library["total"], 0)

        search = self.json("/api/search?name=A")
        self.assertEqual(search["err"], "ok")
        self.assertGreater(search["total"], 0)

        detail = self.json("/api/book/1")
        self.assertEqual(detail["err"], "ok")

        tags = self.json("/api/tag")
        self.assertEqual(tags["err"], "ok")
        self.assertGreater(tags["total"], 0)

        nav = self.json("/api/book/nav")
        self.assertEqual(nav["err"], "ok")
        self.assertTrue(nav["navs"])


class TestViewPermission(TestWithUserLogin):
    def assert_browsing_hidden(self):
        library = self.json("/api/library")
        self.assertEqual(library["err"], "ok")
        self.assertEqual((library["total"], library["books"]), (0, []))

        search = self.json("/api/search?name=A")
        self.assertEqual(search["err"], "ok")
        self.assertEqual((search["total"], search["books"]), (0, []))

        detail = self.json("/api/book/1")
        self.assertEqual(detail["err"], "book.not_found")

        index = self.json("/api/index?random=7&recent=9")
        self.assertEqual(index["visible_books_count"], 0)
        self.assertEqual(index["random_books"], [])
        self.assertEqual(index["new_books"], [])

        for url in ("/api/recent", "/api/hot", "/api/scopedbooks"):
            with self.subTest(url=url):
                listing = self.json(url)
                self.assertEqual(listing["err"], "ok")
                self.assertEqual(listing["total"], 0)
                self.assertEqual(listing["books"], [])

        for meta in ("tag", "author", "publisher", "series", "rating", "format"):
            with self.subTest(meta=meta):
                categories = self.json(f"/api/{meta}")
                self.assertEqual(categories["err"], "ok")
                self.assertEqual((categories["total"], categories["items"]), (0, []))

        author_name = Q("Unknown Author")
        author_page = self.json("/api/author/" + author_name)
        self.assertEqual(author_page["err"], "ok")
        self.assertEqual((author_page["total"], author_page["books"]), (0, []))
        self.assertNotIn("canonical_author", author_page)
        self.assertNotIn("author_aliases", author_page)
        alias_page = self.json("/api/author/" + author_name + "/alias")
        self.assertEqual(alias_page["err"], "permission")
        self.assertNotIn("author", alias_page)

        stream = self.fetch("/api/scopedbooks?stream=1", headers={"Origin": "https://reader.example"})
        self.assertEqual(stream.code, 200)
        self.assertEqual(stream.headers.get("Access-Control-Allow-Origin"), "https://reader.example")
        self.assertEqual(stream.headers.get("Access-Control-Allow-Credentials"), "true")
        self.assertEqual(stream.headers.get("Content-Type"), "application/x-ndjson")
        self.assertEqual(json.loads(stream.body.splitlines()[0])["total"], 0)

        nav = self.json("/api/book/nav")
        self.assertEqual((nav["err"], nav["navs"]), ("ok", []))

        suggestions = self.json("/api/search/suggestions?name=A")
        self.assertEqual((suggestions["err"], suggestions["items"]), ("ok", []))

        info = self.json("/api/user/info")
        self.assertEqual(info["err"], "ok")
        for key in ("books", "tags", "authors", "publishers", "series", "formats"):
            with self.subTest(info_key=key):
                self.assertEqual(info["sys"][key], 0)

        cover = self.fetch("/get/cover/1.jpg")
        self.assertEqual(cover.code, 404)
        download = self.fetch("/api/book/1.epub")
        self.assertEqual(download.code, 404)
        wap_detail = self.fetch("/wap/book/1")
        self.assertEqual(wap_detail.code, 404)
        wap_library = self.fetch("/wap/")
        self.assertEqual(wap_library.code, 200)
        self.assertNotIn(b"/wap/book/1", wap_library.body)

        with mock.patch.dict(main.CONF, {"OPDS_ENABLED": True}):
            legacy_root = self.fetch("/opds/")
            self.assertEqual(legacy_root.code, 200)
            self.assertNotIn(b"calibre:category:", legacy_root.body)
            legacy_title = self.fetch("/opds/nav/" + b"Otitle".hex())
            self.assertEqual(legacy_title.code, 404)
            v2_title = self.fetch("/opds/v2/nav/" + b"Otitle".hex())
            self.assertEqual(v2_title.code, 200)
            self.assertEqual(json.loads(v2_title.body)["publications"], [])

    def test_admin_with_forbidden_view_cannot_browse(self):
        with mock_permission() as user:
            user.set_permission("V")
            self.assertFalse(user.can_view())
            self.assert_browsing_hidden()

    def test_regular_user_with_forbidden_view_cannot_browse(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            with temporary_user_permission(2, "V"):
                self.assertFalse(get_db().get(Reader, 2).can_view())
                self.assertEqual(self.json("/api/library")["total"], 0)
                self.assertEqual(self.json("/api/book/1")["err"], "book.not_found")
                self.assertEqual(self.json("/api/search?name=A")["total"], 0)
                self.assertEqual(self.json("/api/tag")["total"], 0)
                author_page = self.json("/api/author/" + Q("Unknown Author"))
                self.assertEqual(author_page["total"], 0)
                self.assertNotIn("canonical_author", author_page)
                self.assertEqual(self.json("/api/author/" + Q("Unknown Author") + "/alias")["err"], "permission")

    def test_default_and_explicit_allow_still_browse(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            self.assertTrue(get_db().get(Reader, 2).can_view())
            self.assertGreater(self.json("/api/library")["total"], 0)
            self.assertEqual(self.json("/api/book/1")["err"], "ok")

            with temporary_user_permission(2, "v"):
                self.assertTrue(get_db().get(Reader, 2).can_view())
                self.assertGreater(self.json("/api/library")["total"], 0)
                self.assertEqual(self.json("/api/book/1")["err"], "ok")
                self.assertGreater(self.json("/api/tag")["total"], 0)


class TestViewPermissionAdmin(TestWithAdminUser):
    def _delete_user(self, username):
        session = get_db()
        session.query(Reader).filter(Reader.username == username).delete(synchronize_session=False)
        session.commit()

    def test_admin_lists_can_view_and_toggles_permission_without_losing_bits(self):
        username = "viewperm"
        self._delete_user(username)
        try:
            created = self.json(
                "/api/admin/users",
                method="POST",
                body=json.dumps(
                    {
                        "username": username,
                        "password": "Passw0rd!",
                        "name": "View Permission",
                        "email": "viewperm@example.com",
                        "permission": "lr",
                    }
                ),
            )
            self.assertEqual(created["err"], "ok")

            session = get_db()
            user = session.query(Reader).filter(Reader.username == username).first()
            self.assertIsNotNone(user)
            uid = user.id

            users = self.json("/api/admin/users?num=0")
            item = next(row for row in users["users"]["items"] if row["id"] == uid)
            self.assertTrue(item["can_view"])

            disabled = self.json("/api/admin/users", method="POST", body=json.dumps({"id": uid, "permission": "V"}))
            self.assertEqual(disabled["err"], "ok")
            session = get_db()
            user = session.get(Reader, uid)
            self.assertEqual(user.permission, "Vlr")
            self.assertFalse(user.can_view())
            self.assertTrue(user.can_login())
            self.assertTrue(user.can_read())

            users = self.json("/api/admin/users?num=0")
            item = next(row for row in users["users"]["items"] if row["id"] == uid)
            self.assertFalse(item["can_view"])

            enabled = self.json("/api/admin/users", method="POST", body=json.dumps({"id": uid, "permission": "v"}))
            self.assertEqual(enabled["err"], "ok")
            session = get_db()
            user = session.get(Reader, uid)
            self.assertEqual(user.permission, "lrv")
            self.assertTrue(user.can_view())
            self.assertTrue(user.can_login())
            self.assertTrue(user.can_read())
        finally:
            self._delete_user(username)
