"""Exercise the real bounded HTTP transport without Calibre or external services."""

import json
import socket
from unittest import mock

import pytest
from tornado import web
from tornado.testing import AsyncHTTPTestCase, gen_test

from webserver.kosync import (
    KOSyncError,
    PinnedResolver,
    proxy_request,
    server_url,
    validate_payload,
    validate_resolved_addresses,
)


NON_PUBLIC_ADDRESSES = [
    ("127.0.0.1", socket.AF_INET),
    ("127.1.2.3", socket.AF_INET),
    ("10.0.0.1", socket.AF_INET),
    ("172.16.0.1", socket.AF_INET),
    ("192.168.1.1", socket.AF_INET),
    ("169.254.169.254", socket.AF_INET),
    ("0.0.0.0", socket.AF_INET),
    ("224.0.0.1", socket.AF_INET),
    ("::1", socket.AF_INET6),
    ("::", socket.AF_INET6),
    ("fc00::1", socket.AF_INET6),
    ("fd00::1", socket.AF_INET6),
    ("fe80::1", socket.AF_INET6),
    ("fe80::1%12", socket.AF_INET6),
    ("ff02::1", socket.AF_INET6),
    ("::ffff:127.0.0.1", socket.AF_INET6),
    ("::ffff:10.0.0.1", socket.AF_INET6),
    ("::ffff:169.254.169.254", socket.AF_INET6),
]

PUBLIC_ADDRESSES = [
    ("1.1.1.1", socket.AF_INET),
    ("93.184.216.34", socket.AF_INET),
    ("2606:2800:220:1:248:1893:25c8:1946", socket.AF_INET6),
    ("::ffff:93.184.216.34", socket.AF_INET6),
]


def sockaddr_for(address, family):
    if family == socket.AF_INET6:
        return (address, 443, 0, 0)
    return (address, 443)


def payload(server="https://sync.example", method="GET", endpoint="/users/auth", **kwargs):
    return {"serverUrl": server, "method": method, "endpoint": endpoint, **kwargs}


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "https://user:secret@sync.example",
        "https://sync.example?secret=x",
        "https://sync.example/#fragment",
        "https://sync.example/../admin",
        "https://sync.example/%2e%2e",
        "https://sync.example\\@127.0.0.1",
        "http://sync.example:0",
        "https://sync.example:invalid",
        "https://sync.example/\n",
        None,
    ],
)
def test_invalid_server_urls(url):
    with pytest.raises(KOSyncError):
        server_url(url)


def test_server_prefix_normalization():
    assert server_url("https://SYNC.EXAMPLE:443/kosync/") == "https://sync.example/kosync"
    assert server_url("http://[::1]:8080/sync/") == "http://[::1]:8080/sync"


@pytest.mark.parametrize(
    "method,endpoint",
    [
        ("DELETE", "/users/auth"),
        ("POST", "/users/auth"),
        ("GET", "//evil.example"),
        ("GET", "/users/auth?x=1"),
        ("PUT", "/syncs/progress/extra"),
        ("GET", "/syncs/progress/../../admin"),
        ([], []),
    ],
)
def test_only_kosync_operations(method, endpoint):
    with pytest.raises(KOSyncError):
        validate_payload(payload(method=method, endpoint=endpoint))


@pytest.mark.parametrize(
    "header",
    [
        "Cookie",
        "Host",
        "Connection",
        "Content-Length",
        "Proxy-Authorization",
        "X-Forwarded-For",
        "Sec-Fetch-Site",
        "Origin",
        "Content\nType",
    ],
)
def test_transport_headers_are_rejected(header):
    with pytest.raises(KOSyncError):
        validate_payload(payload(headers={header: "sensitive"}))


@pytest.mark.parametrize("value", ["secret\r\nHost: evil", None, "x" * 4097])
def test_header_values_are_validated(value):
    with pytest.raises(KOSyncError):
        validate_payload(payload(headers={"X-Custom-Token": value}))


class Upstream(web.RequestHandler):
    def prepare(self):
        self.application.seen.append(self.request)

    def get(self, endpoint):
        if self.application.mode == "redirect":
            self.redirect("http://127.0.0.1:1/private", status=307)
        elif self.application.mode in {"html", "empty"}:
            self.set_status(self.application.status)
            self.finish("<html>not a sync service</html>" if self.application.mode == "html" else "")
        elif self.application.mode == "large":
            self.finish({"data": "x" * 70000})
        else:
            self.set_status(self.application.status)
            self.set_cookie("upstream", "must-not-be-forwarded")
            self.finish({"authorized": "OK", "endpoint": endpoint})

    def post(self, endpoint):
        self.set_status(self.application.status)
        self.finish(json.loads(self.request.body))

    put = post


class TestKOSyncTransport(AsyncHTTPTestCase):
    def setUp(self):
        super().setUp()
        # This suite runs against a local loopback upstream; public-address
        # enforcement is exercised separately by TestKOSyncAddressPolicy.
        patcher = mock.patch("webserver.kosync.is_public_address", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get_app(self):
        app = web.Application([(r"/(.*)", Upstream)])
        app.mode, app.status, app.seen = "normal", 200, []
        return app

    async def call(self, method="GET", endpoint="/users/auth", **kwargs):
        base = self.get_url("/prefix").rstrip("/")
        return await proxy_request(payload(base, method, endpoint, **kwargs))

    @gen_test
    async def test_authentication_forwards_only_explicit_credentials(self):
        result = await self.call(headers={"X-Auth-User": "alice", "X-Auth-Key": "hash", "CF-Access-Client-Id": "id"})
        assert result == {"err": "ok", "status": 200, "data": {"authorized": "OK", "endpoint": "prefix/users/auth"}}
        request = self._app.seen[0]
        assert request.headers["X-Auth-User"] == "alice"
        assert request.headers["CF-Access-Client-Id"] == "id"
        assert request.headers["Accept"] == "application/vnd.koreader.v1+json"
        assert "Cookie" not in request.headers

    @gen_test
    async def test_preserves_auth_errors_registration_and_progress(self):
        for status in [400, 401, 402, 403, 404, 429, 500]:
            self._app.status = status
            assert (await self.call())["status"] == status
        self._app.status = 200
        registration = {"username": "alice", "password": "hash"}
        assert (await self.call("POST", "/users/create", body=registration))["data"] == registration
        progress = {"document": "a" * 32, "progress": "/body/DocFragment[1]", "percentage": 0.25}
        assert (await self.call("PUT", "/syncs/progress", body=progress))["data"] == progress
        await self.call(endpoint="/syncs/progress/" + "a" * 32, headers={"Authorization": "Basic YTpi"})
        assert self._app.seen[-1].headers["Authorization"] == "Basic YTpi"

    @gen_test
    async def test_non_json_auth_errors_preserve_retry_status_without_forwarding_html(self):
        for mode in ["html", "empty"]:
            self._app.mode = mode
            for status in [400, 401]:
                self._app.status = status
                result = await self.call()
                assert result == {
                    "err": "ok", "status": status,
                    "data": {"message": "KOSync authentication failed"},
                }
        self._app.mode, self._app.status = "html", 500
        with pytest.raises(KOSyncError, match="invalid JSON"):
            await self.call()

    @gen_test
    async def test_redirect_is_not_followed(self):
        self._app.mode = "redirect"
        with pytest.raises(KOSyncError, match="redirect"):
            await self.call()
        assert len(self._app.seen) == 1

    @gen_test
    async def test_invalid_and_oversized_responses(self):
        self._app.mode = "html"
        with pytest.raises(KOSyncError, match="invalid JSON"):
            await self.call()
        self._app.mode = "large"
        with pytest.raises(KOSyncError):
            await self.call()

    @gen_test
    async def test_empty_dns_response_is_a_resolution_error(self):
        with mock.patch("webserver.kosync.DefaultLoopResolver.resolve", new=mock.AsyncMock(return_value=[])):
            with pytest.raises(KOSyncError, match="could not be resolved"):
                await proxy_request(payload())

    @gen_test
    async def test_pinned_resolver_never_reresolves_or_changes_target(self):
        addresses = [(socket.AF_INET, ("1.1.1.1", 443))]
        pinned = PinnedResolver(hostname="sync.example", port=443, addresses=addresses)
        assert await pinned.resolve("sync.example", 443) == addresses
        with pytest.raises(KOSyncError):
            await pinned.resolve("other.example", 443)
        with pytest.raises(KOSyncError):
            await pinned.resolve("sync.example", 80)

    @gen_test
    async def test_dns_failure_does_not_expose_credentials(self):
        with mock.patch("webserver.kosync.DefaultLoopResolver.resolve", new=mock.AsyncMock(side_effect=OSError("secret"))):
            with pytest.raises(KOSyncError, match="could not be resolved") as exc:
                await proxy_request(payload(headers={"X-Auth-Key": "secret"}))
        assert "secret" not in str(exc.value)


@pytest.mark.parametrize("address,family", NON_PUBLIC_ADDRESSES)
def test_non_public_resolved_address_is_rejected(address, family):
    with pytest.raises(KOSyncError, match="public address"):
        validate_resolved_addresses([(family, sockaddr_for(address, family))])


@pytest.mark.parametrize("address,family", PUBLIC_ADDRESSES)
def test_public_resolved_address_is_allowed(address, family):
    validate_resolved_addresses([(family, sockaddr_for(address, family))])


class TestKOSyncAddressPolicy(AsyncHTTPTestCase):
    def get_app(self):
        return web.Application([])

    def test_mixed_public_and_private_dns_is_rejected(self):
        addresses = [
            (socket.AF_INET, sockaddr_for("1.1.1.1", socket.AF_INET)),
            (socket.AF_INET, sockaddr_for("127.0.0.1", socket.AF_INET)),
        ]
        with pytest.raises(KOSyncError, match="public address"):
            validate_resolved_addresses(addresses)

    def test_malformed_resolved_address_is_rejected(self):
        with pytest.raises(KOSyncError, match="invalid address"):
            validate_resolved_addresses([(socket.AF_INET, ("not-an-ip", 443))])

    @gen_test
    async def test_proxy_rejects_non_public_target_without_connecting(self):
        for address, family in NON_PUBLIC_ADDRESSES:
            addresses = [(family, sockaddr_for(address, family))]
            with (
                mock.patch("webserver.kosync.DefaultLoopResolver.resolve", new=mock.AsyncMock(return_value=addresses)),
                mock.patch("webserver.kosync.SimpleAsyncHTTPClient") as client_cls,
            ):
                with pytest.raises(KOSyncError, match="public address"):
                    await proxy_request(payload("https://sync.example"))
            client_cls.assert_not_called()

    @gen_test
    async def test_public_server_proxies_and_pins_resolved_address(self):
        addresses = [(socket.AF_INET, sockaddr_for("93.184.216.34", socket.AF_INET))]
        response = mock.Mock(code=200, body=b'{"authorized": "OK"}')
        with (
            mock.patch("webserver.kosync.DefaultLoopResolver.resolve", new=mock.AsyncMock(return_value=addresses)),
            mock.patch("webserver.kosync.SimpleAsyncHTTPClient") as client_cls,
        ):
            client = client_cls.return_value
            client.fetch = mock.AsyncMock(return_value=response)
            result = await proxy_request(payload("https://sync.example"))
        assert result == {"err": "ok", "status": 200, "data": {"authorized": "OK"}}
        pinned = client_cls.call_args.kwargs["resolver"]
        assert isinstance(pinned, PinnedResolver)
        assert pinned.addresses == addresses
        request = client.fetch.await_args.args[0]
        assert request.url == "https://sync.example/users/auth"
        assert client.fetch.await_args.kwargs == {"raise_error": False}


@pytest.mark.parametrize(
    "extra",
    [
        {"Origin": "https://evil.example"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Content-Type": "text/plain"},
        {"X-Talebook-KOSync": ""},
        {"Origin": "http://[invalid"},
    ],
)
def test_cross_origin_and_simple_requests_are_blocked(extra):
    from tornado.httputil import HTTPHeaders, HTTPServerRequest
    from webserver.kosync import KOSyncOriginError, parse_proxy_request

    request = HTTPServerRequest(
        method="POST",
        uri="/api/kosync",
        host="books.example",
        headers=HTTPHeaders(
            {
                "Content-Type": "application/json",
                "X-Talebook-KOSync": "1",
                **extra,
            }
        ),
        body=json.dumps(payload()).encode(),
    )
    with pytest.raises(KOSyncOriginError):
        parse_proxy_request(request)


def test_same_origin_and_bounded_json_request():
    from tornado.httputil import HTTPHeaders, HTTPServerRequest
    from webserver.kosync import parse_proxy_request

    request = HTTPServerRequest(
        method="POST",
        uri="/api/kosync",
        host="books.example",
        headers=HTTPHeaders(
            {
                "Origin": "https://books.example",
                "Content-Type": "application/json; charset=utf-8",
                "X-Talebook-KOSync": "1",
            }
        ),
        body=json.dumps(payload()).encode(),
    )
    assert parse_proxy_request(request) == payload()
    for body in [b"{invalid", b"[]", b"x" * 17000]:
        request.body = body
        with pytest.raises(KOSyncError):
            parse_proxy_request(request)
