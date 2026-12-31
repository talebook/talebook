#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""设备推送的 SSRF 防护回归测试：设备地址校验、连接固定与上传出口。"""

import contextlib
import socket
from types import SimpleNamespace
from unittest import mock

import pytest
import requests

from webserver.plugins.push.base import (
    BaseUploader,
    DeviceAddressBlocked,
    DevicePushProvider,
    _manifest,
    _pinned_connection_classes,
    normalize_device_url,
    resolve_device_url,
    validate_device_url,
)
from webserver.plugins.push.boox import BooxUploader
from webserver.plugins.push.dangdang import DangdangUploader
from webserver.plugins.push.duokan import DuokanUploader
from webserver.plugins.push.hanwang import HanwangUploader
from webserver.plugins.push.ireader import IReaderUploader
from webserver.plugins.push.koreader import KoreaderUploader
from webserver.plugins.push.purelibro import PureLibroUploader
from webserver.plugins.runtime.protocol import UpstreamError


def resolver_for(*addresses):
    """构造一个只返回指定地址的 getaddrinfo 替身。"""

    def resolve(host, port, type=socket.SOCK_STREAM):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)) for address in addresses]

    return resolve


def rebinding_resolver(first, later, pass_count=1):
    """构造一个轮换解析结果的 getaddrinfo 替身：前 pass_count 次返回 first，之后返回 later。"""

    state = {"count": 0}

    def resolve(host, port, type=socket.SOCK_STREAM):
        state["count"] += 1
        address = first if state["count"] <= pass_count else later
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    resolve.calls = state
    return resolve


@pytest.mark.parametrize(
    "target",
    [
        "http://127.0.0.1:8085",
        "127.0.0.1:8085",
        "http://127.1.2.3:8085",
        "http://[::1]:8085",
        "http://[::ffff:127.0.0.1]:8085",
        "http://0.0.0.0:8085",
        "http://169.254.169.254/latest/meta-data/",
        "http://[fe80::1]:8085",
        "http://224.0.0.1:8085",
        "http://255.255.255.255:8085",
        "http://100.64.0.1:8085",
    ],
)
def test_validate_device_url_rejects_internal_targets(target):
    """回环、链路本地/云元数据、组播与非白名单内网地址都要被拒绝。"""
    with pytest.raises(DeviceAddressBlocked):
        validate_device_url(target)


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("192.168.1.10:8085", "http://192.168.1.10:8085"),
        ("http://10.0.0.5:12121/upload", "http://10.0.0.5:12121/upload"),
        ("https://172.16.8.9", "https://172.16.8.9"),
        ("http://[fd00::1]:8085", "http://[fd00::1]:8085"),
        ("http://[::ffff:192.168.1.7]:8085", "http://[::ffff:192.168.1.7]:8085"),
    ],
)
def test_validate_device_url_allows_lan_devices(target, expected):
    """局域网设备推送是既有能力：RFC1918 与 IPv6 ULA 仍然放行，并补全协议。"""
    assert validate_device_url(target) == expected


def test_validate_device_url_checks_every_resolved_address():
    """主机名解析出多个地址时，任何一个落在禁止网段都必须拒绝。"""
    with pytest.raises(DeviceAddressBlocked):
        validate_device_url("http://printer.lan:8085", resolver=resolver_for("192.168.1.20", "169.254.169.254"))


def test_validate_device_url_rejects_hostname_resolving_to_loopback():
    with pytest.raises(DeviceAddressBlocked):
        validate_device_url("http://printer.lan:8085", resolver=resolver_for("127.0.0.1"))


def test_validate_device_url_allows_public_hostname():
    target = validate_device_url("https://devices.example.com:8443", resolver=resolver_for("93.184.216.34"))
    assert target == "https://devices.example.com:8443"


def test_validate_device_url_rejects_unresolvable_hostname():
    def failing(_host, _port, type=socket.SOCK_STREAM):
        raise socket.gaierror("name or service not known")

    with pytest.raises(DeviceAddressBlocked):
        validate_device_url("http://kindle.local:8085", resolver=failing)


def test_resolve_device_url_returns_every_validated_address_once():
    url, addresses = resolve_device_url(
        "http://printer.lan:8085",
        resolver=resolver_for("192.168.1.20", "192.168.1.21", "192.168.1.20"),
    )
    assert url == "http://printer.lan:8085"
    assert addresses == ("192.168.1.20", "192.168.1.21")


def test_resolve_device_url_pins_ip_literals_without_resolving():
    def unexpected(*args, **kwargs):
        raise AssertionError("IP 字面量不应触发 getaddrinfo")

    url, addresses = resolve_device_url("http://192.168.1.10:8085/files", resolver=unexpected)
    assert url == "http://192.168.1.10:8085/files"
    assert addresses == ("192.168.1.10",)


@pytest.mark.parametrize(
    "target",
    [
        "",
        "ftp://192.168.1.10:21",
        "file:///etc/passwd",
        "http://user:pass@192.168.1.10:8085",
        "http://192.168.1.10:99999",
        "http://192.168.1.10:0",
    ],
)
def test_normalize_device_url_rejects_invalid_syntax(target):
    with pytest.raises(DeviceAddressBlocked):
        normalize_device_url(target)


def test_blocked_device_address_keeps_its_error_code():
    """handler 依赖 error code 识别被拒绝的地址，runtime redaction 必须保留类型。"""
    error = DeviceAddressBlocked("blocked")
    assert isinstance(error, UpstreamError)
    assert error.code == "push.device_address_blocked"


def _test_provider():
    uploader_class = mock.Mock()
    uploader_class.default_port.return_value = 12121
    provider = DevicePushProvider(_manifest("talebook.push.test", "Test", "测试设备", "mdi-test"), uploader_class)
    return provider, uploader_class


def test_provider_blocks_loopback_before_constructing_an_uploader():
    provider, uploader_class = _test_provider()
    with pytest.raises(DeviceAddressBlocked):
        provider.push({"path": "book.epub", "name": "book.epub"}, "http://127.0.0.1:12121", {})
    uploader_class.assert_not_called()


def test_provider_pushes_to_the_normalized_address():
    provider, uploader_class = _test_provider()
    uploader_class.return_value.upload.return_value = {"success": True}
    provider.push({"path": "book.epub", "name": "book.epub"}, "192.168.1.10:12121", {})
    uploader_class.assert_called_once()
    assert uploader_class.return_value.upload.call_args.args[0] == "http://192.168.1.10:12121"


@pytest.fixture
def book_file(tmp_path):
    path = tmp_path / "book.epub"
    path.write_bytes(b"PK\x03\x04")
    return path


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.trust_env = True
        self.mounts = {}
        self.post_call = None
        self.closed = False

    def mount(self, prefix, adapter):
        self.mounts[prefix] = adapter

    def post(self, url, **kwargs):
        self.post_call = (url, kwargs)
        return self.response

    def close(self):
        self.closed = True


@contextlib.contextmanager
def fake_requests_session(response):
    created = []

    class _Session(FakeSession):
        def __init__(self):
            super().__init__(response)
            created.append(self)

    with mock.patch("webserver.plugins.push.base.requests.Session", _Session):
        yield created


def test_upload_post_uses_isolated_pinned_session(book_file):
    """上传走独立 Session：不读环境代理、连接固定到已校验地址、不重试。"""
    uploader = BaseUploader(book_file)
    response = SimpleNamespace(status_code=200, raise_for_status=lambda: None)
    with fake_requests_session(response) as sessions:
        assert uploader.post("http://192.168.1.10:12121/files") is response

    session = sessions[0]
    assert session.trust_env is False
    assert session.closed is True
    assert session.post_call[1]["allow_redirects"] is False
    assert session.post_call[1]["timeout"] == 60
    adapter = session.mounts["http://"]
    assert adapter is session.mounts["https://"]
    assert adapter.max_retries.total == 0
    http_pool = adapter.poolmanager.pool_classes_by_scheme["http"]
    assert http_pool.ConnectionCls.__name__ == "PinnedHTTPConnection"
    assert adapter.poolmanager.pool_classes_by_scheme["https"].ConnectionCls.__name__ == "PinnedHTTPSConnection"


def test_upload_post_rejects_redirect_responses(book_file):
    uploader = BaseUploader(book_file)
    redirect = SimpleNamespace(status_code=302)
    with fake_requests_session(redirect):
        with pytest.raises(UpstreamError):
            uploader.post("http://192.168.1.10:12121/files")


@pytest.mark.parametrize(
    "uploader_class",
    [
        BooxUploader,
        DangdangUploader,
        DuokanUploader,
        HanwangUploader,
        IReaderUploader,
        KoreaderUploader,
        PureLibroUploader,
    ],
)
def test_uploaders_never_follow_redirects(uploader_class, book_file):
    """每个设备上传器都必须走共享出口：重定向视为失败，请求不会跟到新目标。"""
    uploader = uploader_class(book_file)
    with fake_requests_session(SimpleNamespace(status_code=302)) as sessions:
        result = uploader.upload("http://192.168.1.10:12121")

    assert result["success"] is False
    assert sessions[0].post_call[1]["allow_redirects"] is False


def test_upload_rejects_when_reresolution_returns_internal_address(book_file):
    """校验通过后重解析结果变成元数据地址：上传必须拒绝，且不建立连接。"""
    uploader = BaseUploader(book_file)
    target = "http://rebind.example:8085/files"
    assert validate_device_url(target, resolver=resolver_for("93.184.216.34")) == target

    opened = []
    with mock.patch(
        "webserver.plugins.push.base._open_pinned_socket",
        side_effect=lambda *args: opened.append(args),
    ):
        with pytest.raises(DeviceAddressBlocked):
            uploader.post(target, resolver=resolver_for("169.254.169.254"))

    assert opened == []


def test_upload_post_connects_to_validated_address_without_reresolving(book_file):
    """解析结果在第二次查询时变成回环地址：请求仍只连接第一次校验通过的地址。"""
    uploader = BaseUploader(book_file)
    resolver = rebinding_resolver("93.184.216.34", "127.0.0.1")
    opened = []

    def refuse(family, address, port, timeout, source_address, socket_options):
        opened.append((family, address, port))
        raise OSError("connection refused")

    with mock.patch("webserver.plugins.push.base._open_pinned_socket", side_effect=refuse):
        with pytest.raises(requests.exceptions.ConnectionError):
            uploader.post("http://rebind.example:8085/files", resolver=resolver)

    assert opened == [(socket.AF_INET, "93.184.216.34", 8085)]
    assert resolver.calls["count"] == 1


def test_pinned_connection_keeps_hostname_for_host_header_and_sni():
    """连接固定到 IP，但 Host 头与 TLS SNI 仍使用原主机名。"""
    http_connection, https_connection = _pinned_connection_classes(("93.184.216.34",))
    sentinel = object()
    for connection_class in (http_connection, https_connection):
        connection = connection_class("devices.example.com", 8443)
        assert connection.host == "devices.example.com"
        opened = []
        with mock.patch(
            "webserver.plugins.push.base._open_pinned_socket",
            side_effect=lambda *args, _opened=opened: _opened.append(args) or sentinel,
        ):
            assert connection._new_conn() is sentinel
        assert opened[0][1] == "93.184.216.34"
        assert opened[0][2] == 8443


def test_pinned_connection_falls_back_across_validated_addresses():
    http_connection, _ = _pinned_connection_classes(("93.184.216.34", "93.184.216.35"))
    connection = http_connection("devices.example.com", 8085)
    sentinel = object()
    opened = []

    def open_socket(family, address, port, *rest):
        opened.append(address)
        if address == "93.184.216.34":
            raise OSError("connection refused")
        return sentinel

    with mock.patch("webserver.plugins.push.base._open_pinned_socket", side_effect=open_socket):
        assert connection._new_conn() is sentinel

    assert opened == ["93.184.216.34", "93.184.216.35"]


def test_provider_rejects_dns_rebinding_between_validation_and_upload(book_file):
    """provider 校验通过后，上传阶段重解析出元数据地址：直接拒绝且不发起连接。"""
    provider = DevicePushProvider(_manifest("talebook.push.test", "Test", "测试设备", "mdi-test"), BooxUploader)
    resolver = rebinding_resolver("93.184.216.34", "169.254.169.254", pass_count=1)
    opened = []

    with (
        mock.patch("webserver.plugins.push.base.socket.getaddrinfo", resolver),
        mock.patch("webserver.plugins.push.base._open_pinned_socket", side_effect=lambda *args: opened.append(args)),
    ):
        with pytest.raises(DeviceAddressBlocked):
            provider.push({"path": str(book_file), "name": book_file.name}, "http://rebind.example:8085", {})

    assert opened == []
    assert resolver.calls["count"] == 2


def test_provider_pins_upload_to_validated_address(book_file):
    """校验与上传解析都返回公网地址后，连接只连该地址；之后的 DNS 变化不再被使用。"""
    provider = DevicePushProvider(_manifest("talebook.push.test", "Test", "测试设备", "mdi-test"), BooxUploader)
    resolver = rebinding_resolver("93.184.216.34", "127.0.0.1", pass_count=2)
    opened = []

    def refuse(family, address, port, timeout, source_address, socket_options):
        opened.append((address, port))
        raise OSError("connection refused")

    with (
        mock.patch("webserver.plugins.push.base.socket.getaddrinfo", resolver),
        mock.patch("webserver.plugins.push.base._open_pinned_socket", side_effect=refuse),
    ):
        with pytest.raises(UpstreamError) as excinfo:
            provider.push({"path": str(book_file), "name": book_file.name}, "http://rebind.example:8085", {})

    assert excinfo.value.error_type == "connection"
    assert opened == [("93.184.216.34", 8085)]
    # 两次：provider 校验一次 + 上传出口解析并固定一次；urllib3/requests 没有再解析。
    assert resolver.calls["count"] == 2


def test_uploader_reports_blocked_address_for_provider_mapping(book_file):
    """上传出口因重绑定拒绝时返回 blocked，provider 能还原成 DeviceAddressBlocked。"""
    uploader = BooxUploader(book_file)
    with mock.patch(
        "webserver.plugins.push.base.socket.getaddrinfo",
        resolver_for("127.0.0.1"),
    ):
        result = uploader.upload("http://rebind.example:8085")

    assert result["success"] is False
    assert result["error_type"] == "blocked"
