#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""设备推送的 SSRF 防护回归测试：设备地址校验与上传出口。"""

import socket
from types import SimpleNamespace
from unittest import mock

import pytest

from webserver.plugins.push.base import (
    BaseUploader,
    DeviceAddressBlocked,
    DevicePushProvider,
    _manifest,
    normalize_device_url,
    validate_device_url,
)
from webserver.plugins.push.boox import BooxUploader
from webserver.plugins.push.dangdang import DangdangUploader
from webserver.plugins.push.duokan import DuokanUploader
from webserver.plugins.push.hanwang import HanwangUploader
from webserver.plugins.push.ireader import IReaderUploader
from webserver.plugins.push.purelibro import PureLibroUploader
from webserver.plugins.runtime.protocol import UpstreamError


def resolver_for(*addresses):
    """构造一个只返回指定地址的 getaddrinfo 替身。"""

    def resolve(host, port, type=socket.SOCK_STREAM):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)) for address in addresses]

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


def test_upload_post_disables_redirects(book_file):
    uploader = BaseUploader(book_file)
    response = SimpleNamespace(status_code=200, raise_for_status=lambda: None)
    with mock.patch("webserver.plugins.push.base.requests.post", return_value=response) as post:
        assert uploader.post("http://192.168.1.10:12121/files") is response
    assert post.call_args.kwargs["allow_redirects"] is False
    assert post.call_args.kwargs["timeout"] == 60


def test_upload_post_rejects_redirect_responses(book_file):
    uploader = BaseUploader(book_file)
    redirect = SimpleNamespace(status_code=302)
    with mock.patch("webserver.plugins.push.base.requests.post", return_value=redirect):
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
        PureLibroUploader,
    ],
)
def test_uploaders_never_follow_redirects(uploader_class, book_file):
    """每个设备上传器都必须走共享出口：重定向视为失败，请求不会跟到新目标。"""
    uploader = uploader_class(book_file)
    with mock.patch(
        "webserver.plugins.push.base.requests.post",
        return_value=SimpleNamespace(status_code=302),
    ) as post:
        result = uploader.upload("http://192.168.1.10:12121")

    assert result["success"] is False
    assert post.call_args.kwargs["allow_redirects"] is False
