import datetime
from unittest import mock
from urllib.parse import urlencode

from tests.test_main import TestWithUserLogin, get_db
from tests.test_main import setUpModule as init
from webserver import models
from webserver.handlers.base import BaseHandler
from webserver.i18n import _
from webserver.services import AsyncService
from webserver.services.mail import MailService


def setUpModule():
    init()


class TestUserMailFailure(TestWithUserLogin):
    def delete_user(self, username):
        session = get_db()
        users = session.query(models.Reader).filter(models.Reader.username == username).all()
        user_ids = [user.id for user in users]
        if user_ids:
            session.query(models.Message).filter(models.Message.reader_id.in_(user_ids)).delete(synchronize_session=False)
            session.query(models.Reader).filter(models.Reader.id.in_(user_ids)).delete(synchronize_session=False)
        session.commit()

    def create_user(self, user_id, username, email, password="OldPass123", active=True):
        self.delete_user(username)
        session = get_db()
        user = models.Reader(
            id=user_id,
            username=username,
            email=email,
            name="Mail Test",
            active=active,
            create_time=datetime.datetime(2026, 1, 2, 3, 4, 5),
        )
        user.set_secure_password(password)
        session.add(user)
        session.commit()
        return user.password

    def test_signup_keeps_account_and_returns_friendly_error_when_activation_mail_fails(self):
        username = "tb668_signup"
        email = "tb668_signup@example.com"
        self.delete_user(username)
        body = urlencode(
            {
                "email": email,
                "nickname": "Mail Fail",
                "username": username,
                "password": "Password123",
            }
        )
        try:
            with mock.patch.object(MailService, "send_mail", side_effect=RuntimeError("smtp unreachable")):
                d = self.json("/api/user/sign_up", method="POST", body=body)
            self.assertEqual(d["err"], "email.server_error")
            self.assertEqual(d["msg"], _("账号已创建，但激活邮件发送失败，请稍后重发激活邮件或联系管理员"))
            self.assertNotIn("Traceback", d["msg"])
            self.assertNotIn("Exception", d["msg"])
            user = get_db().query(models.Reader).filter(models.Reader.username == username).first()
            self.assertIsNotNone(user)
            self.assertFalse(user.active)
        finally:
            self.delete_user(username)

    def test_signup_creates_account_and_sends_activation_email_when_mail_works(self):
        username = "tb668_signup_ok"
        email = "tb668_signup_ok@example.com"
        self.delete_user(username)
        body = urlencode(
            {
                "email": email,
                "nickname": "Mail Ok",
                "username": username,
                "password": "Password123",
            }
        )
        try:
            with mock.patch.object(MailService, "send_mail", return_value=None) as send_mail:
                d = self.json("/api/user/sign_up", method="POST", body=body)
            self.assertEqual(d["err"], "ok")
            send_mail.assert_called_once()
            self.assertEqual(send_mail.call_args.args[1], email)
            user = get_db().query(models.Reader).filter(models.Reader.username == username).first()
            self.assertIsNotNone(user)
            self.assertFalse(user.active)
        finally:
            self.delete_user(username)

    def test_signup_activation_email_prefers_explicit_site_url(self):
        username = "tb761_site_url"
        email = "tb761_site_url@example.com"
        self.delete_user(username)
        body = urlencode(
            {
                "email": email,
                "nickname": "Site URL",
                "username": username,
                "password": "Password123",
            }
        )
        try:
            with (
                mock.patch.dict("webserver.handlers.base.CONF", {"SITE_URL": "https://books.example.com/"}),
                mock.patch.object(MailService, "send_mail", return_value=None) as send_mail,
            ):
                d = self.json(
                    "/api/user/sign_up",
                    method="POST",
                    body=body,
                    headers={"X-Forwarded-Host": "internal.example:8080"},
                )
            self.assertEqual(d["err"], "ok")
            send_mail.assert_called_once()
            mail_body = send_mail.call_args.args[3]
            self.assertIn("https://books.example.com/api/active/%s/" % username, mail_body)
            self.assertNotIn("internal.example", mail_body)
        finally:
            self.delete_user(username)

    def test_resend_activation_returns_friendly_error_when_mail_fails(self):
        username = "tb668_active_fail"
        self.create_user(668003, username, "tb668_active_fail@example.com", active=False)
        try:
            with (
                mock.patch.object(BaseHandler, "user_id", return_value=668003),
                mock.patch.object(MailService, "send_mail", side_effect=RuntimeError("smtp unreachable")) as send_mail,
            ):
                d = self.json("/api/user/active/send")
            self.assertEqual(d["err"], "email.server_error")
            self.assertEqual(d["msg"], _("激活邮件发送失败，请稍后重试或联系管理员"))
            self.assertNotIn("Traceback", d["msg"])
            send_mail.assert_called_once()
        finally:
            self.delete_user(username)

    def test_resend_activation_succeeds_when_mail_works(self):
        username = "tb668_active_ok"
        self.create_user(668004, username, "tb668_active_ok@example.com", active=False)
        try:
            with (
                mock.patch.object(BaseHandler, "user_id", return_value=668004),
                mock.patch.object(MailService, "send_mail", return_value=None) as send_mail,
            ):
                d = self.json("/api/user/active/send")
            self.assertEqual(d["err"], "ok")
            send_mail.assert_called_once()
        finally:
            self.delete_user(username)

    def test_reset_keeps_old_password_when_mail_fails(self):
        username = "tb668_reset_fail"
        email = "tb668_reset_fail@example.com"
        password = "OldPass123"
        old_hash = self.create_user(668001, username, email, password)
        try:
            with mock.patch.object(MailService, "send_mail", side_effect=RuntimeError("smtp unreachable")):
                d = self.json("/api/user/reset", method="POST", body=urlencode({"username": username, "email": email}))
            self.assertEqual(d["err"], "email.server_error")
            self.assertEqual(d["msg"], _("邮件发送失败，密码未重置，请稍后重试"))
            self.assertNotIn("Traceback", d["msg"])
            session = get_db()
            user = session.get(models.Reader, 668001)
            self.assertEqual(user.password, old_hash)
            self.assertEqual(user.get_secure_password(password), user.password)
            sign_in = self.json(
                "/api/user/sign_in",
                method="POST",
                body=urlencode({"username": username, "password": password}),
            )
            self.assertEqual(sign_in["err"], "ok")
        finally:
            self.delete_user(username)

    def test_reset_updates_password_when_mail_succeeds(self):
        username = "tb668_reset_ok"
        email = "tb668_reset_ok@example.com"
        password = "OldPass123"
        old_hash = self.create_user(668002, username, email, password)
        try:
            with (
                mock.patch.object(BaseHandler, "user_id", return_value=668002),
                mock.patch.object(MailService, "send_mail", return_value=None) as send_mail,
            ):
                d = self.json("/api/user/reset", method="POST", body=urlencode({"username": username, "email": email}))
            self.assertEqual(d["err"], "ok")
            send_mail.assert_called_once()
            call_args = send_mail.call_args.args
            self.assertEqual(call_args[1], email)
            session = get_db()
            user = session.get(models.Reader, 668002)
            self.assertNotEqual(user.password, old_hash)
            self.assertNotEqual(user.get_secure_password(password), user.password)
            message = (
                session.query(models.Message)
                .filter(models.Message.reader_id == 668002)
                .order_by(models.Message.id.desc())
                .first()
            )
            self.assertIsNotNone(message)
            self.assertEqual(message.status, "success")
            self.assertEqual(message.data.get("message"), _("你刚刚重置了密码"))
        finally:
            self.delete_user(username)

    def test_send_mail_propagates_failure_when_async_mode_enabled(self):
        with (
            mock.patch.object(AsyncService, "async_mode", return_value=True),
            mock.patch.object(MailService, "do_send_mail", side_effect=RuntimeError("smtp unreachable")),
        ):
            with self.assertRaises(RuntimeError):
                MailService().send_mail("from@example.com", "to@example.com", "subject", "body")

    def test_signup_real_async_mode_returns_friendly_error_when_send_fails(self):
        username = "tb668_async_sign"
        email = "tb668_async_sign@example.com"
        self.delete_user(username)
        body = urlencode(
            {
                "email": email,
                "nickname": "Mail Async Fail",
                "username": username,
                "password": "Password123",
            }
        )
        try:
            with (
                mock.patch.object(AsyncService, "async_mode", return_value=True),
                mock.patch.object(MailService, "do_send_mail", side_effect=RuntimeError("smtp unreachable")),
            ):
                d = self.json("/api/user/sign_up", method="POST", body=body)
            self.assertEqual(d["err"], "email.server_error")
            self.assertEqual(d["msg"], _("账号已创建，但激活邮件发送失败，请稍后重发激活邮件或联系管理员"))
            self.assertNotIn("Traceback", d["msg"])
            user = get_db().query(models.Reader).filter(models.Reader.username == username).first()
            self.assertIsNotNone(user)
            self.assertFalse(user.active)
        finally:
            self.delete_user(username)

    def test_resend_activation_real_async_mode_returns_friendly_error_when_send_fails(self):
        username = "tb668_async_active"
        self.create_user(668006, username, "tb668_async_active@example.com", active=False)
        try:
            with (
                mock.patch.object(BaseHandler, "user_id", return_value=668006),
                mock.patch.object(AsyncService, "async_mode", return_value=True),
                mock.patch.object(MailService, "do_send_mail", side_effect=RuntimeError("smtp unreachable")),
            ):
                d = self.json("/api/user/active/send")
            self.assertEqual(d["err"], "email.server_error")
            self.assertEqual(d["msg"], _("激活邮件发送失败，请稍后重试或联系管理员"))
            self.assertNotIn("Traceback", d["msg"])
        finally:
            self.delete_user(username)

    def test_reset_real_async_mode_keeps_old_password_when_send_fails(self):
        username = "tb668_async_reset"
        email = "tb668_async_reset@example.com"
        password = "OldPass123"
        old_hash = self.create_user(668005, username, email, password)
        try:
            with (
                mock.patch.object(AsyncService, "async_mode", return_value=True),
                mock.patch.object(MailService, "do_send_mail", side_effect=RuntimeError("smtp unreachable")),
            ):
                d = self.json("/api/user/reset", method="POST", body=urlencode({"username": username, "email": email}))
            self.assertEqual(d["err"], "email.server_error")
            self.assertEqual(d["msg"], _("邮件发送失败，密码未重置，请稍后重试"))
            self.assertNotIn("Traceback", d["msg"])
            session = get_db()
            user = session.get(models.Reader, 668005)
            self.assertEqual(user.password, old_hash)
            self.assertEqual(user.get_secure_password(password), user.password)
            sign_in = self.json(
                "/api/user/sign_in",
                method="POST",
                body=urlencode({"username": username, "password": password}),
            )
            self.assertEqual(sign_in["err"], "ok")
        finally:
            self.delete_user(username)
