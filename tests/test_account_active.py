import base64
import datetime
import hashlib
import json
import time
from unittest import mock

from tornado.web import create_signed_value

from tests.test_main import BID_EPUB, TestApp, get_db
from tests.test_main import setUpModule as init_test_app
from webserver.models import Reader
from webserver.services.mail import MailService


def setUpModule():
    init_test_app()


def password_hash(salt, password):
    first = hashlib.sha256(password.encode("utf-8")).hexdigest()
    return hashlib.sha256((salt + first).encode("utf-8")).hexdigest()


class AccountActiveTest(TestApp):
    """Regression coverage for enforcing Reader.active during login and session restore."""

    def setUp(self):
        super().setUp()
        self.secret = self.get_app().settings["cookie_secret"]
        self.created_users = []

    def tearDown(self):
        session = get_db()
        for user_id in self.created_users:
            user = session.get(Reader, user_id)
            if user is not None:
                session.delete(user)
        session.commit()
        super().tearDown()

    def add_reader(self, user_id, *, active=True, admin=False, permission="lrsuvdpe", password="secret123"):
        salt = "tb672salt"
        now = datetime.datetime.now()
        session = get_db()
        user = Reader(
            id=user_id,
            username="tb672_%d" % user_id,
            name="TB-672 %d" % user_id,
            email="tb672_%d@example.invalid" % user_id,
            password=password_hash(salt, password),
            salt=salt,
            admin=admin,
            active=active,
            permission=permission,
            create_time=now,
            update_time=now,
            access_time=now,
            extra={},
        )
        session.add(user)
        session.commit()
        self.created_users.append(user_id)
        return user_id

    def set_active(self, user_id, active):
        session = get_db()
        user = session.get(Reader, user_id)
        self.assertIsNotNone(user)
        user.active = active
        session.commit()

    def cookie_header(self, user_id, admin_id=None):
        values = [
            ("user_id", create_signed_value(self.secret, "user_id", str(user_id)).decode("ascii")),
            ("lt", create_signed_value(self.secret, "lt", str(int(time.time()))).decode("ascii")),
        ]
        if admin_id is not None:
            values.append(("admin_id", create_signed_value(self.secret, "admin_id", str(admin_id)).decode("ascii")))
        return "; ".join("%s=%s" % item for item in values)

    def request_json(self, url, *, user_id=None, admin_id=None, method="GET", body=None, headers=None):
        request_headers = dict(headers or {})
        if user_id is not None:
            request_headers["Cookie"] = self.cookie_header(user_id, admin_id)
        response = self.fetch(url, method=method, body=body, headers=request_headers, follow_redirects=False)
        data = json.loads(response.body) if response.body else None
        return response, data

    def test_inactive_login_is_rejected_until_activated(self):
        user_id = self.add_reader(672101, active=False, permission="l")
        username = "tb672_%d" % user_id

        d = self.json("/api/user/sign_in", method="POST", body="username=%s&password=wrongpass" % username)
        self.assertEqual(d["err"], "params.invalid")

        response = self.fetch(
            "/api/user/sign_in",
            method="POST",
            body="username=%s&password=secret123" % username,
        )
        self.assertEqual(response.code, 200)
        self.assertEqual(json.loads(response.body)["err"], "user.activation_required")
        self.assertFalse(any(cookie.startswith("user_id=") for cookie in response.headers.get_list("Set-Cookie")))

        self.set_active(user_id, True)
        response = self.fetch(
            "/api/user/sign_in",
            method="POST",
            body="username=%s&password=secret123" % username,
        )
        self.assertEqual(json.loads(response.body)["err"], "ok")
        self.assertTrue(any(cookie.startswith("user_id=") for cookie in response.headers.get_list("Set-Cookie")))

    def test_inactive_session_is_rejected_then_recovers_after_reactivation(self):
        user_id = self.add_reader(672102, active=True, admin=True)
        cookie = self.cookie_header(user_id)

        d = self.json("/api/user/info", headers={"Cookie": cookie})
        self.assertTrue(d["user"]["is_login"])
        self.assertTrue(d["user"]["is_active"])

        self.set_active(user_id, False)

        d = self.json("/api/user/info", headers={"Cookie": cookie})
        self.assertFalse(d["user"]["is_login"])

        for url, method, body in (
            ("/api/user/update", "POST", "{}"),
            ("/api/user/devices", "GET", None),
            ("/api/admin/users", "GET", None),
            ("/api/admin/settings", "GET", None),
            ("/api/book/%d/progress" % BID_EPUB, "GET", None),
            ("/api/book/%d/progress/conditional/EPUB" % BID_EPUB, "GET", None),
            ("/api/book/%d/annotations" % BID_EPUB, "GET", None),
            ("/api/book/%d/comic/progress" % BID_EPUB, "GET", None),
            ("/api/reading-progress/conditional", "GET", None),
            ("/api/network/status?book_id=%d" % BID_EPUB, "GET", None),
        ):
            d = self.json(url, method=method, body=body, headers={"Cookie": cookie})
            self.assertEqual(d["err"], "user.activation_required", url)

        response, d = self.request_json(
            "/api/plugins/talebook.tool.text-replace/exec/tool.describe",
            user_id=user_id,
            method="POST",
            body="{}",
        )
        self.assertEqual(response.code, 403)
        self.assertEqual(d["err"], "user.activation_required")

        self.set_active(user_id, True)
        d = self.json("/api/user/info", headers={"Cookie": cookie})
        self.assertTrue(d["user"]["is_login"])
        d = self.json("/api/user/devices", headers={"Cookie": cookie})
        self.assertEqual(d["err"], "ok")
        d = self.json("/api/admin/users", headers={"Cookie": cookie})
        self.assertEqual(d["err"], "ok")

    def test_inactive_session_cannot_use_reader_comic_or_upload_paths(self):
        user_id = self.add_reader(672103, active=True)
        self.set_active(user_id, False)
        cookie = self.cookie_header(user_id)

        for url in (
            "/read/%d" % BID_EPUB,
            "/read/resource/%d.epub" % BID_EPUB,
            "/get/extract/%d/index.html" % BID_EPUB,
            "/api/book/%d.epub" % BID_EPUB,
            "/read-comic/%d" % BID_EPUB,
            "/api/book/%d/comic/pages/0?revision=stale" % BID_EPUB,
            "/read-online-comic?source_id=missing",
        ):
            response = self.fetch(url, headers={"Cookie": cookie}, follow_redirects=False)
            self.assertEqual(response.code, 403, url)

        for url, method, body in (
            ("/api/book-sources/comic/pages", "GET", None),
            ("/api/book/%d/comic/pages" % BID_EPUB, "GET", None),
            ("/api/book/%d/mailto" % BID_EPUB, "POST", json.dumps({"email": "reader@example.invalid"})),
            (
                "/api/book/%d/send_to_device" % BID_EPUB,
                "POST",
                json.dumps({"device_type": "boox", "device_url": "192.168.1.1:8080"}),
            ),
            ("/api/book/upload", "POST", ""),
            ("/api/book/upload/chunk", "POST", ""),
            ("/api/book/upload/complete", "POST", ""),
        ):
            response, d = self.request_json(url, user_id=user_id, method=method, body=body)
            self.assertEqual(response.code, 200, url)
            self.assertEqual(d["err"], "user.activation_required", url)

    def test_basic_auth_rejects_inactive_account(self):
        user_id = self.add_reader(672104, active=False)
        token = base64.b64encode(("tb672_%d:secret123" % user_id).encode("utf-8")).decode("ascii")
        headers = {"Authorization": "Basic " + token}

        response, d = self.request_json("/api/user/devices", headers=headers)
        self.assertEqual(response.code, 200)
        self.assertEqual(d["err"], "user.activation_required")
        self.assertFalse(any(cookie.startswith("user_id=") for cookie in response.headers.get_list("Set-Cookie")))
        self.assertFalse(any(cookie.startswith("lt=") for cookie in response.headers.get_list("Set-Cookie")))

        self.set_active(user_id, True)
        response = self.fetch("/api/user/devices", headers=headers)
        self.assertEqual(response.code, 200)
        self.assertEqual(json.loads(response.body)["err"], "ok")

    def test_social_callback_rejects_inactive_and_anonymous_sessions(self):
        user_id = self.add_reader(672105, active=False)

        response = self.fetch("/api/done/", headers={"Cookie": self.cookie_header(user_id)}, follow_redirects=False)
        self.assertEqual(response.code, 403)
        self.assertIn("账号尚未激活", response.body.decode("utf-8"))

        self.set_active(user_id, True)
        response = self.fetch("/api/done/", headers={"Cookie": self.cookie_header(user_id)}, follow_redirects=False)
        self.assertEqual(response.code, 403)
        self.assertIn("请先登录", response.body.decode("utf-8"))

        response = self.fetch("/api/done/", follow_redirects=False)
        self.assertEqual(response.code, 403)
        self.assertIn("请先登录", response.body.decode("utf-8"))

    def test_inactive_session_can_resend_activation_and_sign_out(self):
        user_id = self.add_reader(672106, active=False)
        cookie = self.cookie_header(user_id)

        with mock.patch.object(MailService, "send_mail", return_value=None) as send_mail:
            d = self.json("/api/user/active/send", headers={"Cookie": cookie})
        self.assertEqual(d["err"], "ok")
        send_mail.assert_called_once()

        response = self.fetch("/api/user/sign_out", headers={"Cookie": cookie}, follow_redirects=False)
        self.assertEqual(response.code, 200)
        self.assertEqual(json.loads(response.body)["err"], "ok")
        self.assertTrue(any(cookie.startswith("user_id=") for cookie in response.headers.get_list("Set-Cookie")))

    def test_inactive_admin_cookie_does_not_grant_admin_access(self):
        admin_id = self.add_reader(672107, active=True, admin=True)
        user_id = self.add_reader(672108, active=True, admin=False, permission="lrs")
        cookie = self.cookie_header(user_id, admin_id)

        d = self.json("/api/admin/users", headers={"Cookie": cookie})
        self.assertEqual(d["err"], "ok")

        self.set_active(admin_id, False)
        d = self.json("/api/admin/users", headers={"Cookie": cookie})
        self.assertEqual(d["err"], "permission.not_admin")

        self.set_active(user_id, False)
        d = self.json("/api/admin/users", headers={"Cookie": cookie})
        self.assertEqual(d["err"], "user.activation_required")
