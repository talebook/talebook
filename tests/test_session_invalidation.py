"""登录会话版本校验：密码重置或修改后旧 cookie 立即失效。"""

import datetime
import json
import time
from http.cookies import SimpleCookie
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlencode

from social_sqlalchemy.storage import SQLAlchemyMixin
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application, create_signed_value

from webserver import loader, models
from webserver.handlers import user as user_handlers
from webserver.handlers.admin import AdminOwnerMode, AdminUsers


OLD_PASSWORD = "old-password-1"
NEW_PASSWORD = "new-password-2"
RESET_PASSWORD = "ResetPass1234567"
COOKIE_SECRET = "fixture-secret"


class TestSessionInvalidation(AsyncHTTPTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        models.user_syncdb(self.engine)
        self.SessionMaker = sessionmaker(bind=self.engine, autoflush=True, autocommit=False)
        scoped = scoped_session(self.SessionMaker)
        self.addCleanup(scoped.remove)
        self.enterContext(mock.patch.object(models.Base, "_session", create=True))
        self.enterContext(mock.patch.object(SQLAlchemyMixin, "_session"))
        self.enterContext(mock.patch.object(SQLAlchemyMixin, "_save_instance"))
        models.bind_session(scoped)

        self.conf = loader.get_settings()
        self.enterContext(
            mock.patch.dict(
                self.conf,
                {
                    "installed": True,
                    "INVITE_MODE": False,
                    "DEMO_MODE": False,
                    "ALLOW_REGISTER": True,
                    "CAPTCHA_PROVIDER": "",
                },
            )
        )
        self.enterContext(mock.patch("webserver.handlers.user.check_captcha", return_value=(True, "")))
        self.mail = self.enterContext(mock.patch("webserver.handlers.user.MailService.send_mail", return_value=None))

        now = datetime.datetime.now()
        with self.SessionMaker.begin() as session:
            reader = models.Reader(
                username="tb674_reader",
                name="TB674 Reader",
                email="tb674_reader@example.com",
                active=True,
                admin=False,
                permission="",
                create_time=now,
                update_time=now,
                access_time=now,
                extra={"kindle_email": ""},
            )
            reader.set_secure_password(OLD_PASSWORD)
            session.add(reader)
            session.flush()
            self.reader_id = reader.id
        super().setUp()

    def get_app(self):
        routes = user_handlers.routes() + [
            (r"/api/admin/users", AdminUsers),
            (r"/api/admin/users/owner", AdminOwnerMode),
        ]
        return Application(
            routes,
            SessionMaker=self.SessionMaker,
            legacy=SimpleNamespace(new_api=None),
            build_time=0,
            default_cover=None,
            cookie_secret=COOKIE_SECRET,
        )

    def response_cookies(self, response):
        cookies = {}
        for header in response.headers.get_list("Set-Cookie"):
            parsed = SimpleCookie()
            parsed.load(header)
            for name, morsel in parsed.items():
                cookies[name] = morsel.value
        return cookies

    def apply_cookies(self, jar, response):
        updates = self.response_cookies(response)
        for name, value in updates.items():
            if value:
                jar[name] = value
            else:
                jar.pop(name, None)
        return updates

    def request(self, jar, path, *, method="GET", body=None, content_type=None):
        headers = {}
        cookie = "; ".join(f"{name}={value}" for name, value in jar.items())
        if cookie:
            headers["Cookie"] = cookie
        if content_type:
            headers["Content-Type"] = content_type
        return self.fetch(path, method=method, body=body, headers=headers, follow_redirects=False)

    def json_response(self, response, expected_code=200):
        self.assertEqual(response.code, expected_code, response.body)
        return json.loads(response.body)

    def sign_in(self, username, password):
        body = urlencode({"username": username, "password": password})
        response = self.fetch(
            "/api/user/sign_in",
            method="POST",
            body=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            follow_redirects=False,
        )
        return self.json_response(response), self.response_cookies(response)

    def protected(self, jar):
        return self.request(
            jar,
            "/api/user/messages",
            method="POST",
            body="{}",
            content_type="application/json",
        )

    def change_password(self, jar, old_password, new_password):
        body = json.dumps(
            {
                "password0": old_password,
                "password1": new_password,
                "password2": new_password,
            }
        )
        response = self.request(
            jar,
            "/api/user/update",
            method="POST",
            body=body,
            content_type="application/json",
        )
        return response, self.json_response(response)

    def assert_session_rejected_and_cleared(self, jar):
        response = self.protected(jar)
        data = self.json_response(response)
        self.assertEqual(data["err"], "user.need_login")
        updates = self.response_cookies(response)
        for key in ("user_id", "lt", "session_version"):
            self.assertIn(key, updates)
            self.assertEqual(updates[key], "")
        return response

    def test_password_change_invalidates_other_sessions_and_refreshes_current_cookie(self):
        login_data, first_cookies = self.sign_in("tb674_reader", OLD_PASSWORD)
        self.assertEqual(login_data["err"], "ok")
        second_login, second_cookies = self.sign_in("tb674_reader", OLD_PASSWORD)
        self.assertEqual(second_login["err"], "ok")
        self.assertEqual(self.json_response(self.protected(first_cookies))["err"], "params.invalid")
        self.assertEqual(self.json_response(self.protected(second_cookies))["err"], "params.invalid")
        old_version = first_cookies["session_version"]

        response, data = self.change_password(first_cookies, OLD_PASSWORD, NEW_PASSWORD)
        self.assertEqual(data["err"], "ok")
        updates = self.apply_cookies(first_cookies, response)
        self.assertIn("session_version", updates)
        self.assertNotEqual(updates["session_version"], old_version)
        self.assertEqual(self.json_response(self.protected(first_cookies))["err"], "params.invalid")

        self.assert_session_rejected_and_cleared(second_cookies)

        old_login, _ = self.sign_in("tb674_reader", OLD_PASSWORD)
        self.assertEqual(old_login["err"], "params.invalid")
        new_login, new_cookies = self.sign_in("tb674_reader", NEW_PASSWORD)
        self.assertEqual(new_login["err"], "ok")
        self.assertEqual(self.json_response(self.protected(new_cookies))["err"], "params.invalid")

    def test_password_reset_invalidates_existing_sessions(self):
        login_data, cookies = self.sign_in("tb674_reader", OLD_PASSWORD)
        self.assertEqual(login_data["err"], "ok")
        self.assertEqual(self.json_response(self.protected(cookies))["err"], "params.invalid")

        body = urlencode({"username": "tb674_reader", "email": "tb674_reader@example.com"})
        with mock.patch("webserver.models.secrets.token_urlsafe", return_value=RESET_PASSWORD):
            response = self.request(
                cookies,
                "/api/user/reset",
                method="POST",
                body=body,
                content_type="application/x-www-form-urlencoded",
            )
        self.assertEqual(self.json_response(response)["err"], "ok")
        self.mail.assert_called_once()

        self.assert_session_rejected_and_cleared(cookies)

        old_login, _ = self.sign_in("tb674_reader", OLD_PASSWORD)
        self.assertEqual(old_login["err"], "params.invalid")
        new_login, new_cookies = self.sign_in("tb674_reader", RESET_PASSWORD)
        self.assertEqual(new_login["err"], "ok")
        self.assertEqual(self.json_response(self.protected(new_cookies))["err"], "params.invalid")

    def sign_legacy_cookie(self, name, value):
        signed = create_signed_value(COOKIE_SECRET, name, str(value))
        return signed.decode("utf-8") if isinstance(signed, bytes) else signed

    def test_legacy_cookie_without_version_survives_until_password_changes(self):
        legacy_cookies = {
            "user_id": self.sign_legacy_cookie("user_id", self.reader_id),
            "lt": self.sign_legacy_cookie("lt", int(time.time())),
        }
        self.assertEqual(self.json_response(self.protected(legacy_cookies))["err"], "params.invalid")

        response, data = self.change_password(legacy_cookies, OLD_PASSWORD, NEW_PASSWORD)
        self.assertEqual(data["err"], "ok")
        self.apply_cookies(legacy_cookies, response)
        self.assertEqual(self.json_response(self.protected(legacy_cookies))["err"], "params.invalid")

        stale_legacy = {
            "user_id": self.sign_legacy_cookie("user_id", self.reader_id),
            "lt": self.sign_legacy_cookie("lt", int(time.time())),
        }
        self.assert_session_rejected_and_cleared(stale_legacy)

    def test_owner_mode_admin_privilege_lost_after_admin_password_change(self):
        now = datetime.datetime.now()
        with self.SessionMaker.begin() as session:
            admin = models.Reader(
                username="tb674_admin",
                name="TB674 Admin",
                email="tb674_admin@example.com",
                active=True,
                admin=True,
                permission="",
                create_time=now,
                update_time=now,
                access_time=now,
                extra={"kindle_email": ""},
            )
            admin.set_secure_password(OLD_PASSWORD)
            target = models.Reader(
                username="tb674_target",
                name="TB674 Target",
                email="tb674_target@example.com",
                active=True,
                admin=False,
                permission="",
                create_time=now,
                update_time=now,
                access_time=now,
                extra={"kindle_email": ""},
            )
            target.set_secure_password(OLD_PASSWORD)
            session.add_all([admin, target])
            session.flush()
            target_id = target.id

        login_data, admin_cookies = self.sign_in("tb674_admin", OLD_PASSWORD)
        self.assertEqual(login_data["err"], "ok")
        _, second_admin_cookies = self.sign_in("tb674_admin", OLD_PASSWORD)

        response = self.request(admin_cookies, f"/api/admin/users/owner?user_id={target_id}")
        self.assertIn(response.code, (301, 302))
        self.apply_cookies(admin_cookies, response)
        self.assertTrue(admin_cookies.get("admin_id"))
        self.assertTrue(admin_cookies.get("admin_session_version"))
        self.assertTrue(admin_cookies.get("user_id"))
        admin_users = self.json_response(self.request(admin_cookies, "/api/admin/users"))
        self.assertEqual(admin_users["err"], "ok")

        response, data = self.change_password(second_admin_cookies, OLD_PASSWORD, NEW_PASSWORD)
        self.assertEqual(data["err"], "ok")
        self.apply_cookies(second_admin_cookies, response)

        response = self.request(admin_cookies, "/api/admin/users")
        data = self.json_response(response)
        self.assertEqual(data["err"], "user.need_login")
        updates = self.response_cookies(response)
        self.assertEqual(updates.get("admin_id"), "")
        self.assertEqual(updates.get("admin_session_version"), "")
        self.assertEqual(updates.get("user_id"), "")
