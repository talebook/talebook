import json
from unittest import mock

from tests.test_main import TestApp, TestWithUserLogin, get_db
from tests.test_main import setUpModule as init
from webserver import models
from webserver.handlers.base import BaseHandler


def setUpModule():
    init()


class TestUserUpdateAuth(TestApp):
    def test_anonymous_request_requires_login(self):
        for body in (json.dumps({"nickname": "anonymous"}), "not json"):
            with self.subTest(body=body):
                d = self.json("/api/user/update", method="POST", body=body)
                self.assertEqual(d["err"], "user.need_login")


class TestUserUpdateValidation(TestWithUserLogin):
    def test_invalid_json_returns_params_invalid(self):
        d = self.json("/api/user/update", method="POST", body="not json")
        self.assertEqual(d["err"], "params.invalid")

    def test_non_object_or_non_string_fields_return_params_invalid(self):
        bodies = (
            json.dumps(["nickname"]),
            json.dumps("nickname"),
            json.dumps({"nickname": ["invalid"]}),
            json.dumps({"password0": 123}),
            json.dumps({"kindle_email": None}),
        )
        for body in bodies:
            with self.subTest(body=body):
                d = self.json("/api/user/update", method="POST", body=body)
                self.assertEqual(d["err"], "params.invalid")

    def test_profile_update_preserves_existing_behavior(self):
        session = get_db()
        user = models.Reader(id=999999, username="tb657_profile", email="tb657@example.com", name="Old Name")
        user.set_secure_password("OldPass123")
        session.add(user)
        session.commit()
        user_id = user.id
        try:
            body = json.dumps(
                {
                    "nickname": "New Name",
                    "password0": "OldPass123",
                    "password1": "NewPass123",
                    "password2": "NewPass123",
                    "kindle_email": "reader@example.com",
                }
            )
            with mock.patch.object(BaseHandler, "user_id", return_value=user_id):
                d = self.json("/api/user/update", method="POST", body=body)
            self.assertEqual(d["err"], "ok")

            session = get_db()
            user = session.get(models.Reader, user_id)
            self.assertEqual(user.name, "New Name")
            self.assertEqual(user.get_secure_password("NewPass123"), user.password)
            self.assertEqual(user.extra.get("kindle_email"), "reader@example.com")

            with mock.patch.object(BaseHandler, "user_id", return_value=user_id):
                d = self.json("/api/user/update", method="POST", body=json.dumps({"password0": "WrongPass123"}))
            self.assertEqual(d["err"], "params.password.error")
        finally:
            session = get_db()
            session.query(models.Message).filter(models.Message.reader_id == user_id).delete()
            user = session.get(models.Reader, user_id)
            if user:
                session.delete(user)
            session.commit()
