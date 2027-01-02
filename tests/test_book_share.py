#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""HTTP integration tests for external book share links."""

import datetime
import json
import urllib.parse
from unittest import mock

from tests.test_main import (
    BID_EPUB,
    BID_PDF,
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

    def test_admin_share_payload_uses_explicit_site_url(self):
        with mock.patch.dict("webserver.handlers.base.CONF", {"SITE_URL": "https://books.example.com/team/books/"}):
            created = self.create_share()
            detail = self.json(f"/api/admin/share/book/{BID_EPUB}")
            listing = self.json("/api/admin/shares?start=0&limit=10")
        token = created["share"]["token"]
        expected = f"https://books.example.com/team/books/s/{token}"
        self.assertEqual(created["share"]["url"], expected)
        self.assertEqual(detail["share"]["url"], expected)
        row = next(item for item in listing["shares"] if item["id"] == created["share"]["id"])
        self.assertEqual(row["url"], expected)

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
        self.assertEqual(self.create_share(max_views="not-a-number")["err"], "params.invalid")
        self.assertEqual(self.create_share(password="x" * 33)["err"], "params.invalid")
        self.assertEqual(self.create_share(expire_days=-2)["err"], "params.invalid")
        self.assertEqual(self.create_share(expire_days=-1)["err"], "params.invalid")
        self.assertEqual(self.create_share(expire_days=10**9)["err"], "params.invalid")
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
            # The browser that consumed the only slot keeps its grant for info, read and download.
            info_same = self.json(f"/api/share/{token}", headers={"Cookie": cookie})
            self.assertEqual(info_same["err"], "ok")
            self.assertTrue(info_same["granted"])
            self.assertEqual(info_same["book_id"], BID_EPUB)
            self.assertIn("files", info_same)
            reused = self.verify(token, "s3cret", headers={"Cookie": cookie})
            self.assertEqual(self.json_response(reused)["err"], "ok")
            self.assertTrue(self.json_response(reused)["granted"])
            self.assertEqual(self.share_cookie(reused), "")
            self.assertEqual(self.fetch(f"/read/{BID_EPUB}", follow_redirects=False, headers={"Cookie": cookie}).code, 200)
            download = self.fetch(f"/api/book/{BID_EPUB}.epub", follow_redirects=False, headers={"Cookie": cookie})
            self.assertEqual(download.code, 200)
            self.assertIn("attachment", download.headers.get("Content-Disposition", ""))

            # A different browser without the cookie is rejected without consuming or issuing anything.
            other = self.fetch(f"/api/share/{token}")
            self.assertEqual(self.json_response(other)["err"], "share.invalid")
            other_verify = self.verify(token, "s3cret")
            self.assertEqual(self.json_response(other_verify)["err"], "share.invalid")
            self.assertEqual(self.share_cookie(other_verify), "")
            self.assertEqual(self.fetch(f"/read/{BID_EPUB}", follow_redirects=False).code, 302)
            self.assertEqual(self.fetch(f"/api/book/{BID_EPUB}.epub", follow_redirects=False).code, 302)
        detail = self.json(f"/api/admin/share/book/{BID_EPUB}")["share"]
        self.assertEqual(detail["view_count"], 1)
        self.assertEqual(detail["state"], "exhausted")

    def test_active_browser_grant_is_reused_without_extra_count(self):
        share = self.create_share(max_views=2, password="pw")["share"]
        token = share["token"]
        with self.as_guest():
            first = self.verify(token, "pw")
            cookie = self.share_cookie(first)
            self.assertEqual(self.json_response(first)["err"], "ok")
            self.assertEqual(get_db().get(BookShare, share["id"]).view_count, 1)

            reused = self.verify(token, "pw", headers={"Cookie": cookie})
            self.assertEqual(self.json_response(reused)["err"], "ok")
            self.assertEqual(get_db().get(BookShare, share["id"]).view_count, 1)
            self.assertTrue(self.json(f"/api/share/{token}", headers={"Cookie": cookie})["granted"])
            self.assertEqual(self.fetch(f"/read/{BID_EPUB}", follow_redirects=False, headers={"Cookie": cookie}).code, 200)

            second = self.verify(token, "pw")
            self.assertEqual(self.json_response(second)["err"], "ok")
            self.assertEqual(get_db().get(BookShare, share["id"]).view_count, 2)
            second_cookie = self.share_cookie(second)
            self.assertTrue(second_cookie)
            for grant_cookie in (cookie, second_cookie):
                existing = self.json(f"/api/share/{token}", headers={"Cookie": grant_cookie})
                self.assertEqual(existing["err"], "ok")
                self.assertTrue(existing["granted"])
                self.assertEqual(
                    self.fetch(f"/read/{BID_EPUB}", follow_redirects=False, headers={"Cookie": grant_cookie}).code,
                    200,
                )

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

    def test_read_only_share_inline_bypass_is_limited_to_pdf_stream(self):
        read_only = self.create_share(BID_EPUB, allow_read=True, allow_download=False)["share"]
        with self.as_guest():
            cookie = self.share_cookie(self.verify(read_only["token"]))
            self.assertTrue(cookie)
            inline_epub = self.fetch(
                f"/api/book/{BID_EPUB}.epub?inline=1",
                follow_redirects=False,
                headers={"Cookie": cookie},
            )
            self.assertEqual(inline_epub.code, 302)
            self.assertIn("/login", inline_epub.headers["Location"])
            self.assertEqual(
                self.fetch(f"/read/{BID_EPUB}", follow_redirects=False, headers={"Cookie": cookie}).code,
                200,
            )

        pdf_share = self.create_share(BID_PDF, allow_read=True, allow_download=False)["share"]
        with self.as_guest():
            cookie = self.share_cookie(self.verify(pdf_share["token"]))
            self.assertTrue(cookie)
            reader = self.fetch(f"/read/{BID_PDF}", follow_redirects=False, headers={"Cookie": cookie})
            self.assertEqual(reader.code, 302)
            self.assertIn(urllib.parse.quote_plus(f"/api/book/{BID_PDF}.PDF?inline=1"), reader.headers["Location"])
            inline_pdf = self.fetch(
                f"/api/book/{BID_PDF}.pdf?inline=1",
                follow_redirects=False,
                headers={"Cookie": cookie},
            )
            self.assertEqual(inline_pdf.code, 200)
            self.assertIn("inline", inline_pdf.headers.get("Content-Disposition", ""))
            download_pdf = self.fetch(
                f"/api/book/{BID_PDF}.pdf",
                follow_redirects=False,
                headers={"Cookie": cookie},
            )
            self.assertEqual(download_pdf.code, 302)
            self.assertIn("/login", download_pdf.headers["Location"])

    def test_cancel_and_expiry_revoke_grant_immediately(self):
        for action in ("cancel", "expire"):
            share = self.create_share(allow_read=True, allow_download=True, max_views=1)["share"]
            token = share["token"]
            with self.as_guest():
                cookie = self.share_cookie(self.verify(token))
                self.assertTrue(cookie)
                self.assertEqual(self.fetch(f"/read/{BID_EPUB}", follow_redirects=False, headers={"Cookie": cookie}).code, 200)
            if action == "cancel":
                cancelled = self.json(f"/api/admin/share/{share['id']}/cancel", method="POST", body="")
                self.assertEqual(cancelled["err"], "ok")
            else:
                session = get_db()
                row = session.get(BookShare, share["id"])
                row.expire_time = datetime.datetime.now() - datetime.timedelta(seconds=5)
                session.commit()
            with self.as_guest():
                revoked_info = self.fetch(f"/api/share/{token}", headers={"Cookie": cookie})
                self.assertEqual(self.json_response(revoked_info)["err"], "share.invalid")
                self.assertEqual(self.fetch(f"/read/{BID_EPUB}", follow_redirects=False, headers={"Cookie": cookie}).code, 302)
                self.assertEqual(
                    self.fetch(f"/api/book/{BID_EPUB}.epub", follow_redirects=False, headers={"Cookie": cookie}).code,
                    302,
                )

    def test_private_book_share_is_not_visible_to_anonymous(self):
        share = self.create_share(max_views=5, password="pw")["share"]
        before = get_db().get(BookShare, share["id"])
        before_token, before_update = before.token, before.update_time
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            with self.as_guest():
                info = self.json(f"/api/share/{share['token']}")
                self.assertEqual(info["err"], "share.invalid")
                verify_rsp = self.verify(share["token"], "pw")
                self.assertEqual(self.json_response(verify_rsp)["err"], "share.invalid")
                self.assertEqual(self.share_cookie(verify_rsp), "")
            session = get_db()
            row = session.get(BookShare, share["id"])
            self.assertEqual(row.view_count, 0)
            self.assertEqual(row.token, before_token)
            self.assertEqual(row.update_time, before_update)
        with self.as_guest():
            ok = self.verify(share["token"], "pw")
            self.assertEqual(self.json_response(ok)["err"], "ok")
            self.assertTrue(self.share_cookie(ok))
        self.assertEqual(get_db().get(BookShare, share["id"]).view_count, 1)

    def test_private_book_cannot_create_or_reactivate_share(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            created = self.create_share()
            self.assertEqual(created["err"], "share.private_book")
            self.assertIsNone(self.json(f"/api/admin/share/book/{BID_EPUB}")["share"])

        share = self.create_share(allow_download=True)["share"]
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            updated = self.create_share(allow_download=False)
            self.assertEqual(updated["err"], "share.private_book")
            detail = self.json(f"/api/admin/share/book/{BID_EPUB}")["share"]
            self.assertEqual(detail["token"], share["token"])
            self.assertTrue(detail["allow_download"])
            self.assertEqual(detail["state"], "active")

            cancelled = self.json(f"/api/admin/share/{share['id']}/cancel", method="POST", body="")
            self.assertEqual(cancelled["err"], "ok")
            reactivated = self.create_share()
            self.assertEqual(reactivated["err"], "share.private_book")
            self.assertEqual(self.json(f"/api/admin/share/book/{BID_EPUB}")["share"]["state"], "cancelled")

        restored = self.create_share()
        self.assertEqual(restored["err"], "ok")
        self.assertEqual(restored["share"]["state"], "active")

    def test_verify_rejects_deleted_book_before_counting_or_issuing_cookie(self):
        share = self.create_share(max_views=5)["share"]
        session = get_db()
        row = session.get(BookShare, share["id"])
        row.book_id = 999999
        session.commit()
        with self.as_guest():
            info = self.json(f"/api/share/{share['token']}")
            self.assertEqual(info["err"], "share.invalid")
            verify_rsp = self.verify(share["token"])
            self.assertEqual(self.json_response(verify_rsp)["err"], "share.invalid")
            self.assertEqual(self.share_cookie(verify_rsp), "")
        self.assertEqual(get_db().get(BookShare, share["id"]).view_count, 0)

    def test_verify_rejects_invalid_body_before_counting_or_issuing_cookie(self):
        share = self.create_share(max_views=5, password="pw")["share"]
        with self.as_guest():
            for body in ("not json", "[]", json.dumps({"password": 123}), json.dumps({"password": "x" * 33})):
                rsp = self.fetch(
                    f"/api/share/{share['token']}/verify",
                    method="POST",
                    body=body,
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(self.json_response(rsp)["err"], "params.invalid", body)
                self.assertEqual(self.share_cookie(rsp), "", body)
            self.assertEqual(get_db().get(BookShare, share["id"]).view_count, 0)
            ok = self.verify(share["token"], "pw")
            self.assertEqual(self.json_response(ok)["err"], "ok")
            self.assertTrue(self.share_cookie(ok))
        self.assertEqual(get_db().get(BookShare, share["id"]).view_count, 1)

    def test_max_views_one_sole_browser_stays_usable_after_verification(self):
        share = self.create_share(allow_read=True, allow_download=True, max_views=1)["share"]
        token = share["token"]
        with self.as_guest():
            verify_rsp = self.verify(token)
            verify_data = self.json_response(verify_rsp)
            self.assertEqual(verify_data["err"], "ok")
            self.assertEqual(verify_data["book_id"], BID_EPUB)
            cookie = self.share_cookie(verify_rsp)
            self.assertTrue(cookie)
            self.assertEqual(get_db().get(BookShare, share["id"]).view_count, 1)

            info = self.json(f"/api/share/{token}", headers={"Cookie": cookie})
            self.assertEqual(info["err"], "ok")
            self.assertTrue(info["granted"])
            self.assertEqual(info["book_id"], BID_EPUB)
            self.assertTrue(info["files"])
            read_rsp = self.fetch(f"/read/{BID_EPUB}", headers={"Cookie": cookie}, follow_redirects=False)
            self.assertEqual(read_rsp.code, 200)
            download_rsp = self.fetch(f"/api/book/{BID_EPUB}.epub", headers={"Cookie": cookie}, follow_redirects=False)
            self.assertEqual(download_rsp.code, 200)
            self.assertIn("attachment", download_rsp.headers.get("Content-Disposition", ""))

            new_visitor_info = self.fetch(f"/api/share/{token}")
            self.assertEqual(self.json_response(new_visitor_info)["err"], "share.invalid")
            rejected = self.verify(token)
            self.assertEqual(self.json_response(rejected)["err"], "share.invalid")
            self.assertEqual(self.share_cookie(rejected), "")
            self.assertEqual(self.fetch(f"/read/{BID_EPUB}", follow_redirects=False).code, 302)
            self.assertEqual(self.fetch(f"/api/book/{BID_EPUB}.epub", follow_redirects=False).code, 302)
        self.assertEqual(get_db().get(BookShare, share["id"]).view_count, 1)
        self.assertEqual(self.json(f"/api/admin/share/book/{BID_EPUB}")["share"]["state"], "exhausted")

    def test_max_views_two_browsers_stay_usable_and_third_browser_rejected(self):
        share = self.create_share(allow_read=True, allow_download=True, max_views=2, password="pw")["share"]
        token = share["token"]
        with self.as_guest():
            first = self.verify(token, "pw")
            self.assertEqual(self.json_response(first)["err"], "ok")
            first_cookie = self.share_cookie(first)
            self.assertTrue(first_cookie)
            self.assertEqual(get_db().get(BookShare, share["id"]).view_count, 1)

            second = self.verify(token, "pw")
            self.assertEqual(self.json_response(second)["err"], "ok")
            second_cookie = self.share_cookie(second)
            self.assertTrue(second_cookie)
            self.assertEqual(get_db().get(BookShare, share["id"]).view_count, 2)

            for cookie in (first_cookie, second_cookie):
                info = self.json(f"/api/share/{token}", headers={"Cookie": cookie})
                self.assertEqual(info["err"], "ok")
                self.assertTrue(info["granted"])
                self.assertEqual(info["book_id"], BID_EPUB)
                self.assertTrue(info["files"])
                read_rsp = self.fetch(f"/read/{BID_EPUB}", headers={"Cookie": cookie}, follow_redirects=False)
                self.assertEqual(read_rsp.code, 200)
                download_rsp = self.fetch(f"/api/book/{BID_EPUB}.epub", headers={"Cookie": cookie}, follow_redirects=False)
                self.assertEqual(download_rsp.code, 200)
                self.assertIn("attachment", download_rsp.headers.get("Content-Disposition", ""))

            third = self.verify(token, "pw")
            self.assertEqual(self.json_response(third)["err"], "share.invalid")
            self.assertEqual(self.share_cookie(third), "")
            self.assertEqual(self.json_response(self.fetch(f"/api/share/{token}"))["err"], "share.invalid")
            self.assertEqual(self.fetch(f"/read/{BID_EPUB}", follow_redirects=False).code, 302)
            self.assertEqual(self.fetch(f"/api/book/{BID_EPUB}.epub", follow_redirects=False).code, 302)
        self.assertEqual(get_db().get(BookShare, share["id"]).view_count, 2)
        self.assertEqual(self.json(f"/api/admin/share/book/{BID_EPUB}")["share"]["state"], "exhausted")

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
