#!/usr/bin/python
# -*- coding: UTF-8 -*-
"""Tests for the WebDAV service endpoint (/books/).

These tests require the optional ``wsgidav`` dependency. When it is not
installed (e.g. local dev without the extra), the whole module is skipped so
it never blocks the default test run.

Run with the dependency installed: ``pip install -r requirements.txt``.
"""

import logging
import urllib.parse
from unittest import mock

import pytest


pytest.importorskip("wsgidav")

from tests.test_main import TestApp  # noqa: E402
from tests.test_main import setUpModule as init, get_db, temporary_book_scope  # noqa: E402


logger = logging.getLogger(__name__)


def setUpModule():
    init()
    # ponytail: WebDAV auth queries DB directly, mock user_id patch doesn't help;
    # seed a real admin user so tests can authenticate via Basic Auth.
    from datetime import datetime
    from webserver.models import Reader

    session = get_db()
    user = session.query(Reader).filter(Reader.username == "admin").first()
    if not user:
        user = Reader()
        user.username = "admin"
        user.name = "Admin"
        user.email = "admin@talebook.local"
        user.permission = ""
        user.create_time = datetime.now()
        user.set_secure_password("admin")
        session.add(user)
    user.admin = True
    session.commit()

    other = session.query(Reader).filter(Reader.username == "other_dav").first()
    if not other:
        other = Reader()
        other.username = "other_dav"
        other.name = "Other DAV"
        other.email = "other_dav@talebook.local"
        other.permission = ""
        other.create_time = datetime.now()
        other.set_secure_password("other_dav")
        session.add(other)
    other.active = True
    session.commit()


class TestWebDav(TestApp):
    def _auth_header(self, username, password):
        token = "%s:%s" % (username, password)
        # Use base64 (urlsafe not required here).
        import base64

        encoded = base64.b64encode(token.encode("utf-8")).decode("ascii")
        return "Basic %s" % encoded

    def test_disabled_returns_404(self):
        """When ENABLE_WEBDAV_SERVICE is False, /books/ returns 404."""
        from webserver import loader

        loader.get_settings()["ENABLE_WEBDAV_SERVICE"] = False
        try:
            rsp = self.fetch("/books/")
            self.assertEqual(rsp.code, 404)
        finally:
            loader.get_settings()["ENABLE_WEBDAV_SERVICE"] = True

    def test_enabled_requires_auth(self):
        """When enabled, an unauthenticated PROPFIND is challenged (401)."""
        from webserver import loader

        loader.get_settings()["ENABLE_WEBDAV_SERVICE"] = True
        rsp = self.fetch("/books/", method="PROPFIND", allow_nonstandard_methods=True)
        # WsgiDAV responds 401 with a WWW-Authenticate header when unauthenticated.
        self.assertEqual(rsp.code, 401)
        self.assertIn("WWW-Authenticate", rsp.headers)

    def test_enabled_with_valid_auth(self):
        """A valid site account can authenticate and reach the WebDAV root."""
        from webserver import loader

        loader.get_settings()["ENABLE_WEBDAV_SERVICE"] = True
        # The mock user created by setUpModule uses username/password "admin"/"admin".
        username, password = "admin", "admin"
        rsp = self.fetch(
            "/books/",
            method="PROPFIND",
            headers={"Authorization": self._auth_header(username, password)},
            allow_nonstandard_methods=True,
        )
        # 207 Multi-Status is the WebDAV success code for PROPFIND.
        self.assertEqual(rsp.code, 207)

    def test_core_webdav_methods_are_dispatchable(self):
        """RFC 4918 sync methods must pass Tornado's method gate."""
        from webserver.webdav.handler import WEBDAV_METHODS, WebDAVHandler

        for method in WEBDAV_METHODS:
            with self.subTest(method=method):
                self.assertIn(method, WebDAVHandler.SUPPORTED_METHODS)
                self.assertTrue(callable(getattr(WebDAVHandler, method.lower(), None)))

    def test_inactive_account_is_rejected(self):
        from webserver import loader
        from webserver.models import Reader

        loader.get_settings()["ENABLE_WEBDAV_SERVICE"] = True
        session = get_db()
        other = session.query(Reader).filter(Reader.username == "other_dav").first()
        original_active = other.active
        other.active = False
        session.commit()
        try:
            rsp = self.fetch(
                "/books/",
                method="PROPFIND",
                headers={"Authorization": self._auth_header("other_dav", "other_dav")},
                allow_nonstandard_methods=True,
            )
            self.assertEqual(rsp.code, 401)
        finally:
            session = get_db()
            session.query(Reader).filter(Reader.username == "other_dav").one().active = original_active
            session.commit()

    def test_demo_mode_allows_only_configured_account(self):
        from webserver import loader

        conf = loader.get_settings()
        original_mode = conf.get("DEMO_MODE")
        original_username = conf.get("DEMO_USERNAME")
        conf["DEMO_MODE"] = True
        conf["DEMO_USERNAME"] = "admin"
        try:
            allowed = self.fetch(
                "/books/",
                method="PROPFIND",
                headers={"Authorization": self._auth_header("admin", "admin")},
                allow_nonstandard_methods=True,
            )
            self.assertEqual(allowed.code, 207)

            denied = self.fetch(
                "/books/",
                method="PROPFIND",
                headers={"Authorization": self._auth_header("other_dav", "other_dav")},
                allow_nonstandard_methods=True,
            )
            self.assertEqual(denied.code, 401)
        finally:
            conf["DEMO_MODE"] = original_mode
            conf["DEMO_USERNAME"] = original_username

    def test_demo_mode_rejects_webdav_writes(self):
        from webserver import loader

        conf = loader.get_settings()
        original_mode = conf.get("DEMO_MODE")
        original_username = conf.get("DEMO_USERNAME")
        conf["DEMO_MODE"] = True
        conf["DEMO_USERNAME"] = "admin"
        try:
            rsp = self.fetch(
                "/books/reader/demo.txt",
                method="PUT",
                body=b"demo",
                headers={"Authorization": self._auth_header("admin", "admin")},
            )
            self.assertEqual(rsp.code, 403)
            self.assertEqual(rsp.body, b"Demo mode is read-only")
        finally:
            conf["DEMO_MODE"] = original_mode
            conf["DEMO_USERNAME"] = original_username

    def test_admin_has_no_invisible_private_books(self):
        """WebDAV 管理员应能看到其他用户的私藏书。"""
        from webserver.models import Item, Reader
        from webserver.webdav.dav_provider import MyBooksDavProvider

        session = get_db()
        admin = session.query(Reader).filter(Reader.username == "admin").first()
        item = session.query(Item).filter(Item.book_id == 1).first()
        original_scope = item.scope
        original_collector_id = item.collector_id
        item.scope = "private"
        item.collector_id = 2
        session.commit()

        try:
            provider = MyBooksDavProvider(mock.Mock(), get_session_func=get_db)
            self.assertNotIn(1, provider._get_other_private_book_ids(admin.id))
        finally:
            session = get_db()
            item = session.query(Item).filter(Item.book_id == 1).first()
            item.scope = original_scope
            item.collector_id = original_collector_id
            session.commit()

    def test_forbidden_view_user_has_no_webdav_books_or_categories(self):
        from webserver.models import Reader
        from webserver.webdav.dav_provider import MyBooksDavProvider

        session = get_db()
        user = session.query(Reader).filter(Reader.username == "other_dav").first()
        original_permission = user.permission
        user.set_permission("V")
        session.commit()
        try:
            provider = MyBooksDavProvider(mock.Mock(), get_session_func=get_db)
            provider.cache.all_book_ids.return_value = {1, 2, 3}
            self.assertEqual(provider._get_other_private_book_ids(user.id), {1, 2, 3})
            self.assertFalse(provider._user_can_view_books(user.id))
            environ = {"wsgidav.auth.user_name": user.username}
            self.assertIsNone(provider.get_resource_inst("/标签", environ))
            self.assertIsNone(provider.get_resource_inst("/最新/1.unknown.epub", environ))
        finally:
            session = get_db()
            user = session.get(Reader, user.id)
            user.permission = original_permission
            session.commit()

    PRIVATE_SECTIONS = ("最新", "我的收藏", "我的待读", "我的在读", "我的已读")

    def _webdav_provider(self):
        from webserver.webdav.dav_provider import MyBooksDavProvider

        return MyBooksDavProvider(self.get_app().settings["cache"], get_session_func=get_db)

    def _fetch_webdav_book(self, section, filename, username, password):
        url = "/books/%s/%s" % (urllib.parse.quote(section), filename)
        return self.fetch(url, headers={"Authorization": self._auth_header(username, password)})

    def test_private_book_direct_access_denied_for_other_user_in_all_sections(self):
        """普通用户不能通过五个目录直达下载他人私有书籍。"""
        from webserver import loader
        from webserver.models import Reader

        session = get_db()
        admin = session.query(Reader).filter(Reader.username == "admin").one()
        provider = self._webdav_provider()
        environ = {"wsgidav.auth.user_name": "other_dav", "wsgidav.provider": provider}
        conf = loader.get_settings()
        original_enabled = conf.get("ENABLE_WEBDAV_SERVICE")
        conf["ENABLE_WEBDAV_SERVICE"] = True
        try:
            with temporary_book_scope(1, "private", collector_id=admin.id):
                for section in self.PRIVATE_SECTIONS:
                    with self.subTest(section=section):
                        resource = provider.get_resource_inst("/%s/1.x.epub" % section, environ)
                        self.assertIsNone(resource)
                        rsp = self._fetch_webdav_book(section, "1.x.epub", "other_dav", "other_dav")
                        self.assertEqual(rsp.code, 404)
        finally:
            conf["ENABLE_WEBDAV_SERVICE"] = original_enabled

    def test_own_private_and_public_book_direct_access_allowed_in_all_sections(self):
        """自己的私有书籍与公开书籍仍可通过五个目录直达访问。"""
        from webserver import loader
        from webserver.models import Reader

        session = get_db()
        other = session.query(Reader).filter(Reader.username == "other_dav").one()
        provider = self._webdav_provider()
        environ = {"wsgidav.auth.user_name": "other_dav", "wsgidav.provider": provider}
        conf = loader.get_settings()
        original_enabled = conf.get("ENABLE_WEBDAV_SERVICE")
        conf["ENABLE_WEBDAV_SERVICE"] = True
        try:
            for scope, collector_id in (("private", other.id), ("public", other.id)):
                with temporary_book_scope(1, scope, collector_id=collector_id):
                    for section in self.PRIVATE_SECTIONS:
                        with self.subTest(scope=scope, section=section):
                            resource = provider.get_resource_inst("/%s/1.x.epub" % section, environ)
                            self.assertIsNotNone(resource)
                            rsp = self._fetch_webdav_book(section, "1.x.epub", "other_dav", "other_dav")
                            self.assertEqual(rsp.code, 200)
        finally:
            conf["ENABLE_WEBDAV_SERVICE"] = original_enabled

    def test_maintenance_mode_rejects_webdav_requests(self):
        """MAINTENANCE marker blocks WebDAV before any library/WSGI work."""
        from webserver import loader
        from webserver.handlers.base import BaseHandler
        from webserver.webdav.handler import WebDAVHandler

        loader.get_settings()["ENABLE_WEBDAV_SERVICE"] = True
        original_handle = WebDAVHandler._handle_request
        with (
            mock.patch("webserver.services.application_upgrade.MAINTENANCE") as maintenance,
            mock.patch.object(WebDAVHandler, "_handle_request", side_effect=AssertionError("WSGI must not run")),
        ):
            maintenance.exists.return_value = True
            rsp = self.fetch(
                "/books/",
                method="PROPFIND",
                headers={"Authorization": self._auth_header("admin", "admin")},
                allow_nonstandard_methods=True,
            )
        self.assertEqual(rsp.code, 503)
        self.assertIn(b"maintenance", rsp.body)

        # Marker removed: requests work again and the counter returns to baseline.
        baseline = BaseHandler.upgrade_requests
        with mock.patch.object(WebDAVHandler, "_handle_request", original_handle):
            rsp = self.fetch(
                "/books/",
                method="PROPFIND",
                headers={"Authorization": self._auth_header("admin", "admin")},
                allow_nonstandard_methods=True,
            )
        self.assertEqual(rsp.code, 207)
        self.assertEqual(BaseHandler.upgrade_requests, baseline)

    def test_invite_mode_challenges_webdav_without_invite(self):
        """INVITE_MODE rejects anonymous WebDAV access with a Basic challenge."""
        from webserver import loader

        conf = loader.get_settings()
        original_mode = conf.get("INVITE_MODE")
        conf["INVITE_MODE"] = True
        try:
            rsp = self.fetch("/books/", method="PROPFIND", allow_nonstandard_methods=True)
            self.assertEqual(rsp.code, 401)
            self.assertIn("WWW-Authenticate", rsp.headers)
        finally:
            conf["INVITE_MODE"] = original_mode

    def test_invite_mode_accepts_webdav_basic_credentials(self):
        """INVITE_MODE accepts valid WebDAV credentials with WsgiDAV's username normalization."""
        from webserver import loader

        conf = loader.get_settings()
        original_mode = conf.get("INVITE_MODE")
        conf["INVITE_MODE"] = True
        try:
            for username in ("admin", "Admin"):
                with self.subTest(username=username):
                    rsp = self.fetch(
                        "/books/",
                        method="PROPFIND",
                        headers={"Authorization": self._auth_header(username, "admin")},
                        allow_nonstandard_methods=True,
                    )
                    self.assertEqual(rsp.code, 207)

            wrong = self.fetch(
                "/books/",
                method="PROPFIND",
                headers={"Authorization": self._auth_header("Admin", "wrong")},
                allow_nonstandard_methods=True,
            )
            self.assertEqual(wrong.code, 401)
            self.assertIn("WWW-Authenticate", wrong.headers)
        finally:
            conf["INVITE_MODE"] = original_mode

    def test_webdav_requests_are_counted_for_upgrade_probe(self):
        """In-flight WebDAV requests increment upgrade_requests and always release it."""
        from webserver.handlers.base import BaseHandler
        from webserver.webdav.handler import WebDAVHandler

        baseline = BaseHandler.upgrade_requests
        observed = []
        original_handle = WebDAVHandler._handle_request

        def spy(handler):
            observed.append(BaseHandler.upgrade_requests)
            return original_handle(handler)

        with mock.patch.object(WebDAVHandler, "_handle_request", spy):
            rsp = self.fetch(
                "/books/",
                method="PROPFIND",
                headers={"Authorization": self._auth_header("admin", "admin")},
                allow_nonstandard_methods=True,
            )
        self.assertEqual(rsp.code, 207)
        self.assertEqual(observed, [baseline + 1])
        self.assertEqual(BaseHandler.upgrade_requests, baseline)

        with mock.patch.object(WebDAVHandler, "_handle_request", side_effect=RuntimeError("boom")):
            rsp = self.fetch(
                "/books/",
                method="PROPFIND",
                headers={"Authorization": self._auth_header("admin", "admin")},
                allow_nonstandard_methods=True,
            )
        self.assertEqual(rsp.code, 500)
        self.assertEqual(BaseHandler.upgrade_requests, baseline)

    def test_malformed_basic_header_gets_challenge_not_500(self):
        """Malformed Basic Authorization gets a 401 challenge instead of a 500."""
        from webserver import loader

        loader.get_settings()["ENABLE_WEBDAV_SERVICE"] = True
        for header in ("Basic", "Basic !!!", "Basic ", "basic !!!", "Basic dXNlcg", "Basic /w==", "Basic \xff"):
            with self.subTest(header=header):
                rsp = self.fetch(
                    "/books/",
                    method="PROPFIND",
                    headers={"Authorization": header},
                    allow_nonstandard_methods=True,
                )
                self.assertEqual(rsp.code, 401)
                self.assertIn("WWW-Authenticate", rsp.headers)


if __name__ == "__main__":
    import unittest

    unittest.main()
