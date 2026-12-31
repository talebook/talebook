import json
import socket
from unittest import mock

from tests.test_main import TestWithUserLogin, mock_permission
from tests.test_main import setUpModule as init
from webserver.handlers.base import BaseHandler


def setUpModule():
    init()


class TestKOSyncProxy(TestWithUserLogin):
    def request_proxy(self, payload=None, headers=None):
        return self.json(
            "/api/kosync",
            method="POST",
            headers={"Content-Type": "application/json", "X-Talebook-KOSync": "1", **(headers or {})},
            body=json.dumps(
                payload
                if payload is not None
                else {
                    "serverUrl": "https://sync.example",
                    "method": "GET",
                    "endpoint": "/users/auth",
                    "headers": {"X-Auth-User": "alice", "X-Auth-Key": "secret"},
                }
            ),
        )

    @mock.patch("webserver.kosync.proxy_request", new_callable=mock.AsyncMock)
    def test_guest_cannot_use_proxy(self, upstream):
        with mock.patch.object(BaseHandler, "get_current_user", return_value=None):
            assert self.request_proxy()["err"] == "user.need_login"
        upstream.assert_not_called()

    @mock.patch("webserver.kosync.proxy_request", new_callable=mock.AsyncMock)
    def test_inactive_user_cannot_use_proxy(self, upstream):
        user = mock.Mock()
        user.is_active.return_value = False
        user.can_read.return_value = True
        with mock.patch.object(BaseHandler, "get_current_user", return_value=user):
            assert self.request_proxy()["err"] == "user.activation_required"
        upstream.assert_not_called()

    @mock.patch("webserver.kosync.proxy_request", new_callable=mock.AsyncMock)
    def test_user_without_read_permission_cannot_use_proxy(self, upstream):
        with mock_permission() as user:
            user.set_permission("R")
            assert self.request_proxy()["err"] == "user.no_permission"
        upstream.assert_not_called()

    def test_non_public_server_is_rejected_without_network_connection(self):
        cases = [
            ("http://127.0.0.1:8080", socket.AF_INET, "127.0.0.1"),
            ("http://10.1.2.3", socket.AF_INET, "10.1.2.3"),
            ("http://169.254.169.254", socket.AF_INET, "169.254.169.254"),
            ("http://[::1]:8080", socket.AF_INET6, "::1"),
            ("http://[fe80::1]:8080", socket.AF_INET6, "fe80::1"),
            ("http://[::ffff:192.168.1.1]", socket.AF_INET6, "::ffff:192.168.1.1"),
        ]
        with mock.patch("webserver.kosync.SimpleAsyncHTTPClient") as client_cls:
            for server, family, address in cases:
                sockaddr = (address, 8080, 0, 0) if family == socket.AF_INET6 else (address, 8080)
                addresses = [(family, sockaddr)]
                resolver = mock.Mock()
                resolver.resolve = mock.AsyncMock(return_value=addresses)
                with mock.patch("webserver.kosync.DefaultLoopResolver", return_value=resolver):
                    rsp = self.request_proxy({"serverUrl": server, "method": "GET", "endpoint": "/users/auth"})
                assert rsp["err"] == "kosync.upstream"
                assert "public address" in rsp["msg"]
            client_cls.assert_not_called()

    @mock.patch("webserver.kosync.proxy_request", new_callable=mock.AsyncMock)
    def test_cross_origin_is_rejected_before_upstream(self, upstream):
        for headers in [
            {"Origin": "https://evil.example"},
            {"Sec-Fetch-Site": "cross-site"},
            {"X-Talebook-KOSync": ""},
            {"Content-Type": "text/plain"},
        ]:
            assert self.request_proxy(headers=headers)["err"] == "kosync.origin"
        upstream.assert_not_called()

    @mock.patch("webserver.kosync.proxy_request", new_callable=mock.AsyncMock)
    def test_malformed_and_oversized_payloads_are_rejected(self, upstream):
        for value in [[], "invalid", {"serverUrl": "file:///etc/passwd"}, {"data": "x" * 17000}]:
            assert self.request_proxy(value)["err"] == "kosync.params"
        upstream.assert_not_called()

    @mock.patch("webserver.kosync.proxy_request", new_callable=mock.AsyncMock)
    def test_preserves_upstream_status_and_disables_response_caching(self, upstream):
        upstream.return_value = {"err": "ok", "status": 401, "data": {"message": "Invalid credentials"}}
        response = self.fetch(
            "/api/kosync",
            method="POST",
            headers={"Content-Type": "application/json", "X-Talebook-KOSync": "1"},
            body=json.dumps({"serverUrl": "https://sync.example", "method": "GET", "endpoint": "/users/auth"}),
        )
        assert response.code == 200
        assert json.loads(response.body)["status"] == 401
        assert response.headers["Cache-Control"] == "private, no-store"
        assert "Set-Cookie" not in response.headers
        upstream.assert_awaited_once()
