"""登录会话版本校验：密码重置或修改后旧 cookie 立即失效。"""

import base64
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
from tornado.web import Application, create_signed_value, decode_signed_value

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

    def request(self, jar, path, *, method="GET", body=None, content_type=None, headers=None):
        merged = {}
        cookie = "; ".join(f"{name}={value}" for name, value in jar.items())
        if cookie:
            merged["Cookie"] = cookie
        if content_type:
            merged["Content-Type"] = content_type
        if headers:
            merged.update(headers)
        return self.fetch(path, method=method, body=body, headers=merged, follow_redirects=False)

    def json_response(self, response, expected_code=200):
        self.assertEqual(response.code, expected_code, response.body)
        return json.loads(response.body)

    def sign_in(self, username, password, headers=None):
        body = urlencode({"username": username, "password": password})
        merged = {"Content-Type": "application/x-www-form-urlencoded"}
        if headers:
            merged.update(headers)
        response = self.fetch(
            "/api/user/sign_in",
            method="POST",
            body=body,
            headers=merged,
            follow_redirects=False,
        )
        return self.json_response(response), self.response_cookies(response)

    def protected(self, jar, headers=None):
        return self.request(
            jar,
            "/api/user/messages",
            method="POST",
            body="{}",
            content_type="application/json",
            headers=headers,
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

    def create_reader(self, username, *, admin=False):
        now = datetime.datetime.now()
        with self.SessionMaker.begin() as session:
            reader = models.Reader(
                username=username,
                name=username,
                email=f"{username}@example.com",
                active=True,
                admin=admin,
                permission="",
                create_time=now,
                update_time=now,
                access_time=now,
                extra={"kindle_email": ""},
            )
            reader.set_secure_password(OLD_PASSWORD)
            session.add(reader)
            session.flush()
            return reader.id

    def signed_cookie_value(self, name, value):
        decoded = decode_signed_value(COOKIE_SECRET, name, value)
        return decoded.decode("utf-8") if isinstance(decoded, bytes) else decoded

    def test_syncdb_adds_session_version_to_existing_readers_table(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        models.Base.metadata.create_all(engine)
        with engine.begin() as conn:
            conn.exec_driver_sql("ALTER TABLE readers DROP COLUMN session_version")
            conn.exec_driver_sql(
                "INSERT INTO readers (username, name, email, active, admin, permission, extra, allow_review) "
                "VALUES ('legacy_user', 'Legacy', 'legacy@example.com', 1, 0, '', '{}', 1)"
            )

        with engine.connect() as conn:
            columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(readers)")}
        self.assertNotIn("session_version", columns)

        models.user_syncdb(engine)
        models.user_syncdb(engine)

        with engine.connect() as conn:
            columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(readers)")}
            version = conn.exec_driver_sql("SELECT session_version FROM readers WHERE username = 'legacy_user'").scalar_one()
        self.assertIn("session_version", columns)
        self.assertEqual(version, 0)

        session = sessionmaker(bind=engine)()
        try:
            reader = session.query(models.Reader).filter_by(username="legacy_user").one()
            self.assertEqual(reader.session_version, 0)
        finally:
            session.close()

    def test_cross_account_session_version_cookie_rejected_after_reset(self):
        attacker_id = self.create_reader("tb674_attacker")
        self.assertNotEqual(attacker_id, self.reader_id)
        _, attacker_cookies = self.sign_in("tb674_attacker", OLD_PASSWORD)
        self.assertEqual(self.json_response(self.protected(attacker_cookies))["err"], "params.invalid")
        attacker_response, attacker_data = self.change_password(attacker_cookies, OLD_PASSWORD, NEW_PASSWORD)
        self.assertEqual(attacker_data["err"], "ok")
        self.apply_cookies(attacker_cookies, attacker_response)

        _, victim_cookies = self.sign_in("tb674_reader", OLD_PASSWORD)
        victim_old_cookies = dict(victim_cookies)
        body = urlencode({"username": "tb674_reader", "email": "tb674_reader@example.com"})
        with mock.patch("webserver.models.secrets.token_urlsafe", return_value=RESET_PASSWORD):
            response = self.request(
                victim_cookies,
                "/api/user/reset",
                method="POST",
                body=body,
                content_type="application/x-www-form-urlencoded",
            )
        self.assertEqual(self.json_response(response)["err"], "ok")

        with self.SessionMaker() as session:
            victim = session.get(models.Reader, self.reader_id)
            attacker = session.get(models.Reader, attacker_id)
            self.assertEqual(victim.session_version, 1)
            self.assertEqual(attacker.session_version, 1)

        # Both accounts share the numeric version 1; only the user binding differs.
        attacker_claim = self.signed_cookie_value("session_version", attacker_cookies["session_version"])
        victim_claim = self.signed_cookie_value("session_version", victim_old_cookies["session_version"])
        self.assertEqual(attacker_claim, f"{attacker_id}:1")
        self.assertEqual(victim_claim, f"{self.reader_id}:0")
        self.assertEqual(attacker_claim.split(":")[1], "1")
        mixed_cookies = {
            "user_id": victim_old_cookies["user_id"],
            "lt": victim_old_cookies["lt"],
            "session_version": attacker_cookies["session_version"],
        }
        response = self.protected(mixed_cookies)
        data = self.json_response(response)
        self.assertEqual(data["err"], "user.need_login")
        updates = self.response_cookies(response)
        for key in ("user_id", "lt", "session_version"):
            self.assertEqual(updates.get(key), "")

        fresh_login, fresh_cookies = self.sign_in("tb674_reader", RESET_PASSWORD)
        self.assertEqual(fresh_login["err"], "ok")
        self.assertEqual(self.json_response(self.protected(fresh_cookies))["err"], "params.invalid")
        self.assertEqual(self.json_response(self.protected(attacker_cookies))["err"], "params.invalid")

    def test_cross_account_admin_session_version_cookie_rejected(self):
        second_admin_id = self.create_reader("tb674_admin2", admin=True)
        first_admin_id = self.create_reader("tb674_admin1", admin=True)
        target_id = self.create_reader("tb674_target2")
        _, first_admin_cookies = self.sign_in("tb674_admin1", OLD_PASSWORD)
        _, second_admin_cookies = self.sign_in("tb674_admin2", OLD_PASSWORD)

        for jar in (first_admin_cookies, second_admin_cookies):
            response = self.request(jar, f"/api/admin/users/owner?user_id={target_id}")
            self.assertIn(response.code, (301, 302))
            self.apply_cookies(jar, response)
            self.assertTrue(jar.get("admin_session_version"))
        self.assertEqual(self.signed_cookie_value("admin_id", first_admin_cookies["admin_id"]), str(first_admin_id))
        self.assertEqual(self.signed_cookie_value("admin_id", second_admin_cookies["admin_id"]), str(second_admin_id))
        self.assertEqual(
            self.signed_cookie_value("admin_session_version", first_admin_cookies["admin_session_version"]),
            f"{first_admin_id}:0",
        )
        self.assertEqual(
            self.signed_cookie_value("admin_session_version", second_admin_cookies["admin_session_version"]),
            f"{second_admin_id}:0",
        )

        mixed_cookies = dict(first_admin_cookies)
        mixed_cookies["admin_session_version"] = second_admin_cookies["admin_session_version"]
        response = self.request(mixed_cookies, "/api/admin/users")
        data = self.json_response(response)
        self.assertEqual(data["err"], "user.need_login")
        updates = self.response_cookies(response)
        for key in ("user_id", "admin_id", "admin_session_version", "lt", "session_version"):
            self.assertEqual(updates.get(key), "")

        response = self.request(first_admin_cookies, "/api/admin/users")
        self.assertEqual(self.json_response(response)["err"], "ok")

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


class TestFingerprintBinding(TestSessionInvalidation):
    """SECURITY_FINGERPRINT_BINDING 开启：会话绑定客户端指纹，缺失/不匹配的会话被拒绝。"""

    def test_invalid_fingerprint_rejected(self):
        from webserver.handlers.base import BaseHandler

        self.assertFalse(BaseHandler.fingerprint_valid(""))
        self.assertFalse(BaseHandler.fingerprint_valid("x" * 129))
        self.assertFalse(BaseHandler.fingerprint_valid("fp\x01bad"))
        self.assertFalse(BaseHandler.fingerprint_valid("fp\x7fbad"))
        # 长度按 UTF-8 字节计数：42 个汉字 126 字节通过，43 个汉字 129 字节拒绝
        self.assertTrue(BaseHandler.fingerprint_valid("中" * 42))
        self.assertFalse(BaseHandler.fingerprint_valid("中" * 43))
        with mock.patch.dict(self.conf, {"SECURITY_FINGERPRINT_BINDING": True}):
            login_data, _ = self.sign_in(
                "tb674_reader", OLD_PASSWORD, headers={"X-Talebook-Fingerprint": "x" * 129}
            )
            self.assertEqual(login_data["err"], "params.fingerprint_invalid")

    def test_session_level_binding_allows_same_account_multiple_devices(self):
        with mock.patch.dict(self.conf, {"SECURITY_FINGERPRINT_BINDING": True}):
            first, cookies_phone = self.sign_in(
                "tb674_reader", OLD_PASSWORD, headers={"X-Talebook-Fingerprint": "device-phone-0001"}
            )
            self.assertEqual(first["err"], "ok")
            second, cookies_laptop = self.sign_in(
                "tb674_reader", OLD_PASSWORD, headers={"X-Talebook-Fingerprint": "device-laptop-0002"}
            )
            self.assertEqual(second["err"], "ok")
            # 指纹绑定是会话级的：同一账号不同设备各自会话均有效
            self.assertEqual(
                self.json_response(
                    self.protected(cookies_phone, headers={"X-Talebook-Fingerprint": "device-phone-0001"})
                )["err"],
                "params.invalid",
            )
            self.assertEqual(
                self.json_response(
                    self.protected(cookies_laptop, headers={"X-Talebook-Fingerprint": "device-laptop-0002"})
                )["err"],
                "params.invalid",
            )

    def test_basic_auth_skips_fingerprint_binding(self):
        with mock.patch.dict(self.conf, {"SECURITY_FINGERPRINT_BINDING": True}):
            token = base64.b64encode(f"tb674_reader:{OLD_PASSWORD}".encode()).decode()
            response = self.fetch(
                "/api/user/messages",
                method="POST",
                body="{}",
                headers={"Content-Type": "application/json", "Authorization": "Basic " + token},
                follow_redirects=False,
            )
            # HTTP Basic 认证（OPDS/KOReader 等外部客户端）不因缺少指纹被拒绝
            self.assertEqual(self.json_response(response)["err"], "params.invalid")

    def test_social_login_binds_fingerprint(self):
        with mock.patch.dict(self.conf, {"SECURITY_FINGERPRINT_BINDING": True}):
            with self.SessionMaker() as session:
                reader = session.get(models.Reader, self.reader_id)
                with mock.patch.object(user_handlers.Done, "update_userinfo", return_value=reader):
                    denied = self.fetch("/api/done/", method="GET", follow_redirects=False)
            self.assertEqual(denied.code, 403)

            with self.SessionMaker() as session:
                reader = session.get(models.Reader, self.reader_id)
                with mock.patch.object(user_handlers.Done, "update_userinfo", return_value=reader):
                    ok_response = self.fetch("/api/done/?fp=social-fp-0001", method="GET", follow_redirects=False)
            self.assertIn(ok_response.code, (301, 302))
            social_cookies = {}
            self.apply_cookies(social_cookies, ok_response)
            self.assertEqual(
                self.json_response(
                    self.protected(social_cookies, headers={"X-Talebook-Fingerprint": "social-fp-0001"})
                )["err"],
                "params.invalid",
            )
            self.assertEqual(
                self.json_response(
                    self.protected(social_cookies, headers={"X-Talebook-Fingerprint": "other-fp-0002"})
                )["err"],
                "user.need_login",
            )

    def test_fingerprint_not_exposed_in_public_extra_or_user_info(self):
        with self.SessionMaker.begin() as session:
            reader = session.get(models.Reader, self.reader_id)
            reader.extra["fingerprint"] = "secret-session-fingerprint"
        with self.SessionMaker() as session:
            reader = session.get(models.Reader, self.reader_id)
            self.assertNotIn("fingerprint", reader.public_extra())
        with mock.patch.dict(self.conf, {"SECURITY_FINGERPRINT_BINDING": True}):
            login_data, cookies = self.sign_in(
                "tb674_reader", OLD_PASSWORD, headers={"X-Talebook-Fingerprint": "web-fp-0001"}
            )
            self.assertEqual(login_data["err"], "ok")
            detail = self.json_response(
                self.request(cookies, "/api/user/info?detail=1", headers={"X-Talebook-Fingerprint": "web-fp-0001"})
            )
            self.assertEqual(detail["err"], "ok")
            self.assertNotIn("fingerprint", detail["user"].get("extra", {}))
        with self.SessionMaker() as session:
            reader = session.get(models.Reader, self.reader_id)
            self.assertNotIn("fingerprint", reader.extra or {})

    def test_fingerprint_rejection_log_does_not_leak_token(self):
        with mock.patch.dict(self.conf, {"SECURITY_FINGERPRINT_BINDING": True}):
            login_data, cookies = self.sign_in(
                "tb674_reader", OLD_PASSWORD, headers={"X-Talebook-Fingerprint": "web-fp-login-0001"}
            )
            self.assertEqual(login_data["err"], "ok")
            with self.assertLogs(level="WARNING") as captured:
                response = self.protected(cookies, headers={"X-Talebook-Fingerprint": "wrong-fp-0002"})
            self.assertEqual(self.json_response(response)["err"], "user.need_login")
            joined = "\n".join(captured.output)
            self.assertIn("fingerprint", joined)
            self.assertNotIn("user_id", joined)
            self.assertNotIn(cookies.get("session_version", "missing-token"), joined)

    def test_login_without_fingerprint_rejected_when_binding_enabled(self):
        with mock.patch.dict(self.conf, {"SECURITY_FINGERPRINT_BINDING": True}):
            login_data, cookies = self.sign_in("tb674_reader", OLD_PASSWORD)
            self.assertEqual(login_data["err"], "params.fingerprint_invalid")
            login_data, cookies = self.sign_in(
                "tb674_reader", OLD_PASSWORD, headers={"X-Talebook-Fingerprint": "fp-1"}
            )
            self.assertEqual(login_data["err"], "ok")

    def test_session_accepted_with_bound_fingerprint_and_rejected_on_missing_or_mismatch(self):
        with mock.patch.dict(self.conf, {"SECURITY_FINGERPRINT_BINDING": True}):
            login_data, cookies = self.sign_in(
                "tb674_reader", OLD_PASSWORD, headers={"X-Talebook-Fingerprint": "fp-1"}
            )
            self.assertEqual(login_data["err"], "ok")
            # 携带正确指纹的请求仍被认证
            response = self.protected(cookies, headers={"X-Talebook-Fingerprint": "fp-1"})
            self.assertEqual(self.json_response(response)["err"], "params.invalid")
            # 缺少指纹：会话被拒绝并清理 cookie
            self.assert_session_rejected_and_cleared(cookies)
            # 指纹不匹配：同样被拒绝
            login_data, cookies2 = self.sign_in(
                "tb674_reader", OLD_PASSWORD, headers={"X-Talebook-Fingerprint": "fp-1"}
            )
            self.assertEqual(login_data["err"], "ok")
            response = self.protected(cookies2, headers={"X-Talebook-Fingerprint": "fp-2"})
            data = self.json_response(response)
            self.assertEqual(data["err"], "user.need_login")

    def test_fp_query_param_only_accepted_on_social_callback(self):
        """fp 查询参数仅在 /api/done/ 回调路径被接受，其他路由忽略。"""
        from webserver.handlers.base import BaseHandler

        with mock.patch.dict(self.conf, {"SECURITY_FINGERPRINT_BINDING": True}):
            body = urlencode({"username": "tb674_reader", "password": OLD_PASSWORD})
            response = self.fetch(
                "/api/user/sign_in?fp=query-fp-0001",
                method="POST",
                body=body,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                follow_redirects=False,
            )
            self.assertEqual(self.json_response(response)["err"], "params.fingerprint_invalid")

        self.assertEqual(
            BaseHandler._redact_sensitive_uri("/api/done/?redirect=/&fp=secret-value"),
            "/api/done/?redirect=/&fp=[redacted]",
        )
        self.assertEqual(
            BaseHandler._redact_sensitive_uri("/api/user/info?x=1&fp=secret-value&y=2"),
            "/api/user/info?x=1&fp=[redacted]&y=2",
        )
