import time
from unittest import mock

from social_tornado.models import TornadoStorage
from tornado.web import create_signed_value

from tests.test_main import TestApp, get_db
from tests.test_main import setUpModule as init
from webserver import main, models


def setUpModule():
    init()


class TestDoneEmptyUser(TestApp):
    def _auth_headers(self, user_id):
        secret = main.CONF["cookie_secret"]
        user_cookie = create_signed_value(secret, "user_id", str(user_id)).decode()
        login_cookie = create_signed_value(secret, "lt", str(int(time.time()))).decode()
        return {"Cookie": "user_id=%s; lt=%s" % (user_cookie, login_cookie)}

    def _create_user_with_social(self, username, permission=""):
        session = get_db()
        user = models.Reader(
            username=username,
            name=username,
            email="%s@example.com" % username,
            active=True,
            admin=False,
            permission=permission,
            extra={"kindle_email": ""},
        )
        user.set_secure_password("tb683-password")
        session.add(user)
        session.commit()
        user_id = user.id
        social = TornadoStorage.user.create_social_auth(user, "tb683-%s" % username, "fixture")
        social.extra_data = {"username": username}
        social.save()
        return user_id

    def _delete_user(self, user_id):
        session = get_db()
        session.query(TornadoStorage.user).filter(TornadoStorage.user.user_id == user_id).delete(synchronize_session=False)
        user = session.get(models.Reader, user_id)
        if user:
            session.delete(user)
        session.commit()

    def test_anonymous_request_is_forbidden_without_server_error(self):
        rsp = self.fetch("/api/done/", follow_redirects=False)
        self.assertEqual(rsp.code, 403)

    def test_unknown_user_cookie_is_forbidden_without_server_error(self):
        rsp = self.fetch("/api/done/", headers=self._auth_headers(987654321), follow_redirects=False)
        self.assertEqual(rsp.code, 403)

    def test_auto_login_enabled_is_forbidden_without_server_error(self):
        with mock.patch.dict(main.CONF, {"auto_login": 1}):
            rsp = self.fetch("/api/done/", follow_redirects=False)
        self.assertEqual(rsp.code, 403)

    def test_demo_mode_anonymous_request_stays_forbidden(self):
        with mock.patch.dict(main.CONF, {"DEMO_MODE": True, "DEMO_USERNAME": "tb683_demo"}):
            rsp = self.fetch("/api/done/", follow_redirects=False)
        self.assertEqual(rsp.code, 403)

    def test_valid_social_user_cookie_still_completes_login(self):
        user_id = None
        try:
            user_id = self._create_user_with_social("tb683_done_valid")
            rsp = self.fetch("/api/done/", headers=self._auth_headers(user_id), follow_redirects=False)
            self.assertEqual(rsp.code, 302)
            self.assertEqual(rsp.headers["Location"], "/")
            self.assertTrue(any(header.startswith("user_id=") for header in rsp.headers.get_list("Set-Cookie")))
        finally:
            if user_id is not None:
                self._delete_user(user_id)

    def test_social_user_without_login_permission_stays_forbidden(self):
        user_id = None
        try:
            user_id = self._create_user_with_social("tb683_done_denied", permission="L")
            rsp = self.fetch("/api/done/", headers=self._auth_headers(user_id), follow_redirects=False)
            self.assertEqual(rsp.code, 403)
        finally:
            if user_id is not None:
                self._delete_user(user_id)
