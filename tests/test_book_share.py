#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""HTTP integration tests for external book share links."""

import datetime
import json
from unittest import mock

from tests.test_main import (
    BID_EPUB,
    BID_TXT,
    TestWithUserLogin,
    get_db,
    mock_permission,
    temporary_book_scope,
)
from tests.test_main import setUpModule as init
from webserver.handlers.base import BaseHandler
from webserver.models import BookShare
from webserver.services.book_share_service import BookShareService


def setUpModule():
    init()


class TestBookShareAPI(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        self.session = get_db()
        self.session.query(BookShare).delete()
        self.session.commit()
        BookShareService.invalidate_cache()
        BookShareService._failures.clear()
        self.config = mock.patch.dict(
            "webserver.services.book_access_service.CONF",
            {"ALLOW_GUEST_READ": False, "ALLOW_GUEST_DOWNLOAD": False},
        )
        self.config.start()
        self.addCleanup(self.config.stop)

    def tearDown(self):
        session = get_db()
        session.query(BookShare).delete()
        session.commit()
        BookShareService.invalidate_cache()
        BookShareService._failures.clear()
        super().tearDown()

    def create_share(self, book_id=BID_EPUB, **overrides):
        payload = {
            "allow_read": True,
            "allow_download": False,
            "expire_days": 0,
            "max_views": 0,
            "password": "",
        }
        payload.update(overrides)
        return self.json(
            f"/api/admin/share/book/{book_id}",
            method="POST",
            body=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )

    def verify(self, token, password="", headers=None):
        return self.fetch(
            f"/api/share/{token}/verify",
            method="POST",
            body=json.dumps({"password": password}),
            headers={"Content-Type": "application/json", **(headers or {})},
        )

    @staticmethod
    def json_response(response):
        return json.loads(response.body)

    @staticmethod
    def share_cookie(response):
        for value in response.headers.get_list("Set-Cookie"):
            pair = value.split(";", 1)[0]
            if pair.startswith("share_grants="):
                return pair
        return ""

    def as_guest(self):
        return mock.patch.object(BaseHandler, "user_id", return_value=None)

    def test_admin_crud_one_share_per_book(self):
        first = self.create_share(BID_EPUB, allow_download=True, expire_days=7, password="pw1")
        self.assertEqual(first["err"], "ok")
        share = first["share"]
        self.assertEqual(share["state"], "active")
        self.assertTrue(share["allow_download"])
        self.assertEqual(share["password"], "pw1")

        second = self.create_share(BID_EPUB, allow_read=False, allow_download=True, expire_days=0, max_views=3, password="")
        self.assertEqual(second["err"], "ok")
        self.assertEqual(second["share"]["id"], share["id"])
        self.assertEqual(second["share"]["token"], share["token"])
        self.assertFalse(second["share"]["allow_read"])
        self.assertEqual(second["share"]["max_views"], 3)
        self.assertEqual(second["share"]["password"], "")

        detail = self.json(f"/api/admin/share/book/{BID_EPUB}")
        self.assertEqual(detail["err"], "ok")
        self.assertEqual(detail["share"]["id"], share["id"])

        listing = self.json("/api/admin/shares?start=0&limit=10")
        self.assertEqual(listing["err"], "ok")
        self.assertGreaterEqual(listing["total"], 1)
        row = next(item for item in listing["shares"] if item["id"] == share["id"])
        self.assertEqual(row["book_id"], BID_EPUB)
        self.assertTrue(row["title"])
        public_info = self.json(f"/api/share/{share['token']}")
        self.assertNotIn("password", public_info)

        cancelled = self.json(f"/api/admin/share/{share['id']}/cancel", method="POST", body="")
        self.assertEqual(cancelled["err"], "ok")
        detail = self.json(f"/api/admin/share/book/{BID_EPUB}")
        self.assertEqual(detail["share"]["state"], "cancelled")

        deleted = self.json(f"/api/admin/share/{share['id']}/delete", method="POST", body="")
        self.assertEqual(deleted["err"], "ok")
        self.assertIsNone(self.json(f"/api/admin/share/book/{BID_EPUB}")["share"])
        self.assertEqual(self.json(f"/api/admin/share/{share['id']}/delete", method="POST", body="")["err"], "share.not_found")

    def test_admin_endpoints_require_admin(self):
        share = self.create_share()["share"]
        with self.as_guest():
            self.assertEqual(self.json(f"/api/admin/share/book/{BID_EPUB}")["err"], "user.need_login")
            self.assertEqual(self.json("/api/admin/shares")["err"], "user.need_login")
            self.assertEqual(
                self.json(f"/api/admin/share/{share['id']}/cancel", method="POST", body="")["err"], "user.need_login"
            )
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            self.assertEqual(self.json(f"/api/admin/share/book/{BID_EPUB}")["err"], "permission.not_admin")
            self.assertEqual(self.json("/api/admin/shares")["err"], "permission.not_admin")

    def test_invalid_share_params_rejected(self):
        self.assertEqual(self.create_share(allow_read=False, allow_download=False)["err"], "params.invalid")
        self.assertEqual(self.create_share(max_views=-1)["err"], "params.invalid")
        self.assertEqual(self.create_share(password="x" * 33)["err"], "params.invalid")
        self.assertEqual(self.json("/api/admin/share/book/999999")["err"], "ok")
        self.assertEqual(self.create_share(999999)["err"], "params.book.invalid")

    def test_password_verify_grant_and_browser_isolation(self):
        share = self.create_share(password="s3cret", allow_download=True, max_views=1)["share"]
        token = share["token"]

        with self.as_guest():
            info = self.json(f"/api/share/{token}")
            self.assertEqual(info["err"], "ok")
            self.assertTrue(info["title"])
            self.assertTrue(info["need_password"])
            self.assertFalse(info["granted"])
            self.assertNotIn("book_id", info)
            self.assertNotIn("files", info)
            self.assertNotIn("password", info)
            self.assertIn("expire_time", info)

            wrong = self.json_response(self.verify(token, "bad"))
            self.assertEqual(wrong["err"], "share.bad_password")
            self.assertEqual(get_db().get(BookShare, share["id"]).view_count, 0)

        ok = self.verify(token, "s3cret")
        data = self.json_response(ok)
        self.assertEqual(data["err"], "ok")
        self.assertTrue(data["granted"])
        self.assertEqual(data["book_id"], BID_EPUB)
        self.assertIn("files", data)
        cookie = self.share_cookie(ok)
        self.assertTrue(cookie)
        self.assertIn("HttpOnly", ok.headers.get("Set-Cookie", ""))

        with self.as_guest():
            # Same browser reuses the grant and does not count another view.
            again = self.json_response(self.verify(token, "s3cret", headers={"Cookie": cookie}))
            self.assertEqual(again["err"], "ok")
            info_same = self.json(f"/api/share/{token}", headers={"Cookie": cookie})
            self.assertTrue(info_same["granted"])

            # A different browser without the cookie is rejected because the share is exhausted.
            other = self.fetch(f"/api/share/{token}")
            self.assertEqual(self.json_response(other)["err"], "share.invalid")
            other_verify = self.verify(token, "s3cret")
            self.assertEqual(self.json_response(other_verify)["err"], "share.invalid")
        self.assertEqual(self.json(f"/api/admin/share/book/{BID_EPUB}")["share"]["view_count"], 1)

    def test_password_lockout_after_five_failures(self):
        token = self.create_share(password="s3cret")["share"]["token"]
        with self.as_guest():
            for _ in range(5):
                rsp = self.json_response(self.verify(token, "bad"))
                self.assertEqual(rsp["err"], "share.bad_password")
            locked = self.json_response(self.verify(token, "s3cret"))
            self.assertEqual(locked["err"], "share.locked")

    def test_read_and_download_permissions_are_enforced(self):
        read_only = self.create_share(allow_read=True, allow_download=False)["share"]
        with self.as_guest():
            no_grant = self.fetch(f"/api/book/{BID_EPUB}.epub", follow_redirects=False)
            self.assertEqual(no_grant.code, 302)
            self.assertIn("/login", no_grant.headers["Location"])
            no_read = self.fetch(f"/read/{BID_EPUB}", follow_redirects=False)
            self.assertEqual(no_read.code, 302)
            self.assertIn("/login", no_read.headers["Location"])

            verify = self.verify(read_only["token"])
            cookie = self.share_cookie(verify)
            read_rsp = self.fetch(f"/read/{BID_EPUB}", follow_redirects=False, headers={"Cookie": cookie})
            self.assertEqual(read_rsp.code, 200)

            download_rsp = self.fetch(f"/api/book/{BID_EPUB}.epub", follow_redirects=False, headers={"Cookie": cookie})
            self.assertEqual(download_rsp.code, 302)
            self.assertIn("/login", download_rsp.headers["Location"])

        download_only = self.create_share(allow_read=False, allow_download=True, password="pw")["share"]
        with self.as_guest():
            verify = self.verify(download_only["token"], "pw")
            cookie = self.share_cookie(verify)
            # A grant for book 1 must not unlock reading book 2.
            other_read = self.fetch(f"/read/{BID_TXT}", follow_redirects=False, headers={"Cookie": cookie})
            self.assertEqual(other_read.code, 302)
            read_rsp = self.fetch(f"/read/{BID_EPUB}", follow_redirects=False, headers={"Cookie": cookie})
            self.assertEqual(read_rsp.code, 302)
            self.assertIn("/login", read_rsp.headers["Location"])
            download_rsp = self.fetch(f"/api/book/{BID_EPUB}.epub", follow_redirects=False, headers={"Cookie": cookie})
            self.assertEqual(download_rsp.code, 200)
            self.assertIn("attachment", download_rsp.headers.get("Content-Disposition", ""))

    def test_cancel_and_expiry_revoke_grant_immediately(self):
        share = self.create_share(allow_read=True, allow_download=True)["share"]
        with self.as_guest():
            cookie = self.share_cookie(self.verify(share["token"]))
            self.assertEqual(self.fetch(f"/read/{BID_EPUB}", follow_redirects=False, headers={"Cookie": cookie}).code, 200)

            session = get_db()
            row = session.get(BookShare, share["id"])
            row.expire_time = datetime.datetime.now() - datetime.timedelta(seconds=5)
            session.commit()
            expired = self.fetch(f"/api/share/{share['token']}", headers={"Cookie": cookie})
            self.assertEqual(self.json_response(expired)["err"], "share.invalid")
            self.assertEqual(self.fetch(f"/read/{BID_EPUB}", follow_redirects=False, headers={"Cookie": cookie}).code, 302)

            self.create_share(expire_days=0)
            self.json(f"/api/admin/share/{share['id']}/cancel", method="POST", body="")
            self.assertEqual(self.json(f"/api/share/{share['token']}", headers={"Cookie": cookie})["err"], "share.invalid")
            self.assertEqual(self.fetch(f"/read/{BID_EPUB}", follow_redirects=False, headers={"Cookie": cookie}).code, 302)

    def test_private_book_share_is_not_visible_to_anonymous(self):
        share = self.create_share()["share"]
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            with self.as_guest():
                info = self.json(f"/api/share/{share['token']}")
                self.assertEqual(info["err"], "share.invalid")
                verify = self.json_response(self.verify(share["token"]))
                self.assertEqual(verify["err"], "share.invalid")

    def test_deleting_book_removes_shares(self):
        share = self.create_share()["share"]
        with mock.patch.object(self.get_app().settings["legacy"], "delete_book", return_value="Yo"):
            with mock_permission() as user:
                user.set_permission("d")
                self.assertEqual(self.json(f"/api/book/{BID_EPUB}/delete", method="POST", body="")["err"], "ok")
        session = get_db()
        self.assertIsNone(session.get(BookShare, share["id"]))

    def test_disabled_feature_rejects_requests(self):
        share = self.create_share()["share"]
        with mock.patch.dict("webserver.services.book_access_service.CONF", {"ENABLE_SHARE_LINK": False}):
            with self.as_guest():
                self.assertEqual(self.json(f"/api/share/{share['token']}")["err"], "share.invalid")
                self.assertEqual(self.json_response(self.verify(share["token"]))["err"], "share.invalid")
            self.assertEqual(self.create_share()["err"], "share.disabled")

    def test_plaintext_password_not_written_to_logs(self):
        secret = "plain-secret-987"
        with self.assertLogs(level="INFO") as logs:
            share = self.create_share(password=secret)["share"]
            with self.as_guest():
                self.verify(share["token"], secret)
        self.assertNotIn(secret, "\n".join(logs.output))


if __name__ == "__main__":
    import unittest

    unittest.main()
