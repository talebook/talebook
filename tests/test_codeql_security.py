"""Regression coverage for the security findings reported on PR #977."""

import re
import time
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

import pytest

from tests import test_main
from webserver import models
from webserver.handlers import meta as meta_module


def setUpModule():
    test_main.setUpModule()


@pytest.mark.parametrize("email", ["reader@example.com", "a+b@books.example.org", "读者@书库.中国"])
def test_email_accepts_supported_addresses(email):
    assert models.Reader.is_valid_email(email)


@pytest.mark.parametrize(
    "email",
    [
        "reader",
        "@example.com",
        "a@@example.com",
        "a@.com",
        "a@example..com",
        "a@example.com@evil",
        "a@exam ple.com",
        "a@example.com\nextra",
    ],
)
def test_email_rejects_malformed_addresses(email):
    assert not models.Reader.is_valid_email(email)


def test_email_long_invalid_input_has_bounded_runtime():
    email = "?" * 100000 + "@" + "?" * 100000
    started = time.monotonic()
    assert not models.Reader.is_valid_email(email)
    assert time.monotonic() - started < 5


def test_reset_password_without_account_timestamps():
    reader = models.Reader()
    password = reader.reset_password()
    assert len(password) == 16
    assert re.fullmatch(models.Reader.RE_PASSWORD, password)
    assert reader.salt == "__bcrypt__"
    assert reader.get_secure_password(password) == reader.password
    next_password = reader.reset_password()
    assert next_password != password
    assert reader.get_secure_password(password) != reader.password
    assert reader.get_secure_password(next_password) == reader.password


class TestSecurityEndpoints(test_main.TestWithUserLogin):
    def test_registration_rejects_invalid_email_before_saving_or_sending_mail(self):
        body = urlencode(dict(email="a@example.com@evil", nickname="security", username="security", password="Password123"))
        with mock.patch("webserver.handlers.user.check_captcha", return_value=(True, "")):
            with mock.patch.object(models.Reader, "save") as save:
                with mock.patch("webserver.handlers.user.SignUp.send_active_email") as send_mail:
                    result = self.json("/api/user/sign_up", method="POST", body=body)
        self.assertEqual(result["err"], "params.email.invalid")
        save.assert_not_called()
        send_mail.assert_not_called()

    def test_installation_rejects_invalid_email_before_saving(self):
        body = urlencode(dict(email="a@example.com@evil", username="security", password="Password123", title="Books"))
        with mock.patch.dict("webserver.handlers.admin.CONF", {"installed": False}):
            with mock.patch.object(models.Reader, "save") as save:
                result = self.json("/api/admin/install", method="POST", body=body)
        self.assertEqual(result["err"], "params.email.invalid")
        save.assert_not_called()


def test_legacy_metadata_update_routes_and_handlers_are_removed():
    patterns = {pattern for pattern, _handler in meta_module.routes()}
    assert r"/api/author/(.*)/update" not in patterns
    assert r"/api/publisher/(.*)/update" not in patterns
    assert not hasattr(meta_module, "AuthorBooksUpdate")
    assert not hasattr(meta_module, "PubBooksUpdate")
    source = Path(meta_module.__file__).read_text(encoding="utf-8")
    assert "do_book_update" not in source


class TestLegacyMetadataUpdateRoutes(test_main.TestWithUserLogin):
    def test_legacy_metadata_update_posts_are_rejected_with_existing_books(self):
        authors = self.json("/api/author?page=1&page_size=100")["items"]
        publishers = self.json("/api/publisher?page=1&page_size=100")["items"]
        targets = [
            ("author", next(item["name"] for item in authors if item["count"] > 0)),
            ("publisher", next(item["name"] for item in publishers if item["count"] > 0)),
        ]
        for category, name in targets:
            with self.subTest(category=category, name=name):
                page = self.json("/api/%s/%s" % (category, test_main.Q(name)))
                self.assertGreater(page["total"], 0)
                for user_id in (None, 1, 2):
                    with self.subTest(category=category, user_id=user_id):
                        with mock.patch.object(test_main.BaseHandler, "user_id", return_value=user_id):
                            response = self.fetch(
                                "/api/%s/%s/update" % (category, test_main.Q(name)),
                                method="POST",
                                body="",
                                follow_redirects=False,
                            )
                        self.assertEqual(response.code, 405)
