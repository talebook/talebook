#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""KOReader 设备推送插件单元测试。"""

import contextlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from webserver.plugins.push.koreader import KoreaderProvider, KoreaderUploader
from webserver.plugins.register import PROVIDER_GROUPS, PUSH_PROVIDERS_BY_DEVICE
from webserver.plugins.runtime.protocol import UpstreamError


def _response(ok=True, status=200, text="", json_data=None):
    response = mock.Mock()
    response.ok = ok
    response.status_code = status
    response.text = text
    if json_data is None:
        response.json.side_effect = ValueError("not json")
    else:
        response.json.return_value = json_data
    if ok:
        response.raise_for_status.return_value = None
    else:
        error = requests.exceptions.HTTPError(f"HTTP {status}")
        error.response = response
        response.raise_for_status.side_effect = error
    return response


@contextlib.contextmanager
def fake_sessions(*outcomes):
    """按顺序为每次设备请求创建一个独立 Session，并记录调用。"""
    sessions = []
    queue = list(outcomes)

    class FakeSession:
        def __init__(self):
            self.trust_env = True
            self.mounts = {}
            self.calls = []
            self.closed = False
            sessions.append(self)

        def mount(self, prefix, adapter):
            self.mounts[prefix] = adapter

        def _call(self, method, url, **kwargs):
            self.calls.append((method, url, kwargs))
            outcome = queue.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        def post(self, url, **kwargs):
            return self._call("post", url, **kwargs)

        def patch(self, url, **kwargs):
            return self._call("patch", url, **kwargs)

        def close(self):
            self.closed = True

    with mock.patch("webserver.plugins.push.base.requests.Session", FakeSession):
        yield sessions


def _calls(sessions, method=None):
    calls = [(name, url, kwargs) for session in sessions for name, url, kwargs in session.calls]
    if method is None:
        return calls
    return [call for call in calls if call[0] == method]


class KoreaderPushTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.epub = Path(self.tmp.name) / "测试 书.epub"
        self.epub.write_bytes(b"epub-content")
        self.txt = Path(self.tmp.name) / "book.txt"
        self.txt.write_bytes(b"text")

    def test_provider_registered_with_koreader_device_type(self):
        self.assertIn("koreader", PUSH_PROVIDERS_BY_DEVICE)
        provider = PUSH_PROVIDERS_BY_DEVICE["koreader"]
        self.assertIsInstance(provider, KoreaderProvider)
        self.assertIn(provider, PROVIDER_GROUPS["push"])
        self.assertEqual(provider.manifest["id"], "talebook.push.koreader")
        self.assertEqual(provider.manifest["name"], "KOReader")
        self.assertEqual(provider.manifest["ui"]["device_type"], "koreader")
        self.assertEqual(provider.manifest["ui"]["default_port"], 80)
        self.assertEqual(provider.manifest["connection_owners"], ["user"])
        self.assertEqual(provider.manifest["ui"]["manage_route"], "/me/devices")
        self.assertFalse(provider.manifest["ui"]["brand_icon"])

    def test_only_epub_is_allowed(self):
        uploader = KoreaderUploader(self.epub)
        self.assertEqual(uploader.filename, self.epub.name)
        with self.assertRaises(ValueError):
            KoreaderUploader(self.txt)
        with self.assertRaises(FileNotFoundError):
            KoreaderUploader(Path(self.tmp.name) / "missing.epub")

    def test_upload_url_quotes_filename(self):
        uploader = KoreaderUploader(self.epub, file_name="测试 书.epub")
        url = uploader.get_upload_url("http://device.local/")
        self.assertTrue(url.startswith("http://device.local/api/tus/mnt/us/documents/"))
        self.assertNotIn(" ", url)
        self.assertIn("%E6%B5%8B%E8%AF%95%20%E4%B9%A6.epub", url)

    def test_upload_logs_in_and_sends_tus_requests(self):
        uploader = KoreaderUploader(self.epub, file_name="测试 书.epub", timeout=12)
        login = _response(text="secret-token\n")
        created = _response(status=201, text="")
        patched = _response(status=204, text="", json_data={"ok": True})
        with fake_sessions(login, created, patched) as sessions:
            result = uploader.upload("http://192.168.1.10/")

        self.assertEqual(result, {"success": True, "data": {"ok": True}})
        self.assertEqual(len(sessions), 3)
        for session in sessions:
            self.assertFalse(session.trust_env)
            self.assertTrue(session.closed)
        login_call = _calls(sessions, "post")[0]
        self.assertEqual(login_call[1], "http://192.168.1.10/api/login")
        self.assertEqual(login_call[2]["json"], {"username": "", "password": "", "recaptcha": ""})
        self.assertEqual(login_call[2]["timeout"], 12)
        self.assertTrue(login_call[2]["allow_redirects"] is False)
        create_call = _calls(sessions, "post")[1]
        self.assertIn("?override=true", create_call[1])
        self.assertEqual(create_call[2]["headers"]["Tus-Resumable"], "1.0.0")
        self.assertEqual(create_call[2]["headers"]["Upload-Length"], str(self.epub.stat().st_size))
        self.assertEqual(create_call[2]["headers"]["X-Auth"], "secret-token")
        self.assertEqual(create_call[2]["cookies"], {"auth": "secret-token"})
        patch_call = _calls(sessions, "patch")[0]
        self.assertEqual(patch_call[2]["headers"]["Upload-Offset"], "0")
        self.assertEqual(patch_call[2]["headers"]["Content-Type"], "application/offset+octet-stream")
        self.assertEqual(patch_call[2]["cookies"], {"auth": "secret-token"})

    def test_upload_without_login_still_attempts(self):
        uploader = KoreaderUploader(self.epub)
        login = _response(ok=False, status=401, text="")
        created = _response(status=201)
        patched = _response(status=204, text="done")
        with fake_sessions(login, created, patched) as sessions:
            result = uploader.upload("http://192.168.1.10")
        self.assertEqual(result, {"success": True, "data": "done"})
        create_call = _calls(sessions, "post")[1]
        self.assertNotIn("X-Auth", create_call[2]["headers"])
        self.assertIsNone(create_call[2]["cookies"])
        self.assertIsNone(_calls(sessions, "patch")[0][2]["cookies"])

    def test_upload_login_exception_is_ignored(self):
        uploader = KoreaderUploader(self.epub)
        created = _response(status=201)
        patched = _response(status=204, text="")
        with fake_sessions(requests.exceptions.ConnectionError("refused"), created, patched):
            result = uploader.upload("http://192.168.1.10")
        self.assertTrue(result["success"])

    def test_upload_http_error_redacts_token(self):
        uploader = KoreaderUploader(self.epub)
        login = _response(text="secret-token")
        created = _response(ok=False, status=401, text="bad auth secret-token")
        with fake_sessions(login, created):
            result = uploader.upload("http://192.168.1.10")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_type"], "http")
        self.assertEqual(result["status_code"], 401)
        self.assertNotIn("secret-token", result["response_text"])
        self.assertIn("***", result["response_text"])

    def test_upload_timeout_and_connection_errors(self):
        uploader = KoreaderUploader(self.epub)
        login = _response(text="token")
        created = _response(status=201)
        with fake_sessions(login, created, requests.exceptions.Timeout("token timed out")):
            result = uploader.upload("http://192.168.1.10")
        self.assertEqual(result["error_type"], "timeout")
        self.assertNotIn("token", result["response_text"].replace("***", ""))

        with fake_sessions(
            requests.exceptions.ConnectionError("unreachable"),
            requests.exceptions.ConnectionError("unreachable"),
        ):
            result = uploader.upload("http://192.168.1.10:9")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_type"], "connection")

    def test_provider_push_uses_device_address_and_returns_result(self):
        provider = KoreaderProvider()
        login = _response(text="secret-token")
        created = _response(status=201)
        patched = _response(status=204, text="", json_data={"ok": True})
        with fake_sessions(login, created, patched) as sessions:
            result = provider.push(
                {"path": str(self.epub), "name": self.epub.name},
                "192.168.1.10:8080",
                {"config": {}},
            )
        self.assertEqual(result, {"success": True, "data": {"ok": True}})
        post_calls = _calls(sessions, "post")
        self.assertEqual(post_calls[0][1], "http://192.168.1.10:8080/api/login")
        self.assertIn("/api/tus/mnt/us/documents/", post_calls[1][1])

    def test_upload_blocks_internal_address_before_any_request(self):
        uploader = KoreaderUploader(self.epub)
        with fake_sessions() as sessions:
            result = uploader.upload("http://127.0.0.1:8085")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_type"], "blocked")
        self.assertEqual(sessions, [])

    def test_provider_push_requires_address(self):
        with self.assertRaises(UpstreamError):
            KoreaderProvider().push({"path": str(self.epub)}, " ", {"config": {}})

    def test_provider_push_raises_upstream_error_on_http_failure(self):
        provider = KoreaderProvider()
        login = _response(text="secret-token")
        created = _response(ok=False, status=500, text="secret-token exploded")
        with fake_sessions(login, created):
            with self.assertRaises(UpstreamError) as ctx:
                provider.push({"path": str(self.epub)}, "192.168.1.10", {"config": {}})
        self.assertEqual(ctx.exception.status_code, 500)
        self.assertNotIn("secret-token", str(ctx.exception))

    def test_provider_self_check_requires_device_url(self):
        provider = KoreaderProvider()
        self.assertTrue(provider.self_check({"config": {"device_url": "device.local"}}).healthy)
        self.assertFalse(provider.self_check({"config": {}}).healthy)


if __name__ == "__main__":
    unittest.main()
