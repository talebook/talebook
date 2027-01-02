#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

"""反爬 challenge 模式的 HTTP 级集成测试（P3）。"""

import json
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlencode

from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application, decode_signed_value

from tests.test_fingerprint_binding import COOKIE_SECRET, TestSessionInvalidation
from webserver.handlers import captcha as captcha_handlers
from webserver.handlers import user as user_handlers
from webserver.handlers.admin import AdminOwnerMode, AdminUsers
from webserver.services import crawl_risk

USER_AGENT = "python-requests/2.31.0"


class TestCrawlPolicyHttp(TestSessionInvalidation):
    def get_app(self):
        routes = (
            user_handlers.routes()
            + captcha_handlers.routes()
            + [
                (r"/api/admin/users", AdminUsers),
                (r"/api/admin/users/owner", AdminOwnerMode),
            ]
        )
        return Application(
            routes,
            SessionMaker=self.SessionMaker,
            legacy=SimpleNamespace(new_api=None),
            build_time=0,
            default_cover=None,
            cookie_secret=COOKIE_SECRET,
        )

    def setUp(self):
        super().setUp()
        crawl_risk.reset_state_for_tests()

    def tearDown(self):
        crawl_risk.reset_state_for_tests()
        super().tearDown()

    def fetch_challenged(self, headers, cookies=None):
        merged = {"User-Agent": USER_AGENT}
        merged.update(headers or {})
        if cookies:
            cookie_header = "; ".join(f"{k}={v}" for k, v in cookies.items())
            merged["Cookie"] = cookie_header
        return self.fetch(
            "/api/user/devices",
            method="GET",
            headers=merged,
            follow_redirects=False,
        )

    def test_monitor_logs_sanitized_path_without_token(self):
        with mock.patch.dict(self.conf, {"SECURITY_CRAWL_ENABLED": True, "SECURITY_CRAWL_MODE": "monitor"}):
            with self.assertLogs(level="WARNING") as captured:
                response = self.fetch(
                    "/api/user/sign_out?token=SECRET_SIGNED_TOKEN",
                    method="GET",
                    headers={"User-Agent": USER_AGENT},
                    follow_redirects=False,
                )
            self.assertEqual(response.code, 200)
            joined = "\n".join(captured.output)
            self.assertIn("SECURITY: crawl risk", joined)
            self.assertNotIn("SECRET_SIGNED_TOKEN", joined)
            self.assertNotIn("/api/user/sign_out?token=", joined)

    def test_challenge_fails_closed_when_captcha_unconfigured(self):
        with mock.patch.dict(
            self.conf,
            {
                "SECURITY_CRAWL_ENABLED": True,
                "SECURITY_CRAWL_MODE": "challenge",
                "CAPTCHA_PROVIDER": "",
            },
        ):
            response = self.fetch_challenged({})
            self.assertEqual(response.code, 403)
            data = json.loads(response.body)
            self.assertEqual(data["err"], "captcha.required")
            self.assertEqual(data["scene"], "crawl")
            self.assertIs(data.get("available"), False)

    def test_challenge_issues_allowance_and_then_allows_request(self):
        with mock.patch.dict(
            self.conf,
            {
                "SECURITY_CRAWL_ENABLED": True,
                "SECURITY_CRAWL_MODE": "challenge",
                "CAPTCHA_PROVIDER": "image",
            },
        ):
            with mock.patch("webserver.handlers.captcha.check_captcha", return_value=(True, "")):
                first = self.fetch_challenged({})
                self.assertEqual(first.code, 200)
                self.assertNotEqual(json.loads(first.body).get("err"), "captcha.required")
                cookies = self.response_cookies(first)
                self.assertIn("crawl_allowance", cookies)
                second = self.fetch_challenged({}, cookies=cookies)
                self.assertEqual(second.code, 200)
                self.assertNotEqual(json.loads(second.body).get("err"), "captcha.required")

    def test_challenge_challenger_with_valid_allowance_is_not_rechallenged(self):
        with mock.patch.dict(
            self.conf,
            {
                "SECURITY_CRAWL_ENABLED": True,
                "SECURITY_CRAWL_MODE": "challenge",
                "CAPTCHA_PROVIDER": "image",
            },
        ):
            with mock.patch("webserver.handlers.captcha.check_captcha", return_value=(True, "")):
                first = self.fetch_challenged({})
                cookies = self.response_cookies(first)
                self.assertIn("crawl_allowance", cookies)
            with mock.patch(
                "webserver.handlers.captcha.check_captcha",
                side_effect=AssertionError("should not re-run captcha for allowance holder"),
            ):
                second = self.fetch_challenged({}, cookies=cookies)
                self.assertEqual(second.code, 200)

    def test_monitor_allows_request_without_captcha(self):
        with mock.patch.dict(self.conf, {"SECURITY_CRAWL_ENABLED": True, "SECURITY_CRAWL_MODE": "monitor"}):
            response = self.fetch_challenged({})
            self.assertEqual(response.code, 200)
            data = json.loads(response.body)
            self.assertNotEqual(data.get("err"), "captcha.required")

    def test_exempt_path_never_challenged(self):
        with mock.patch.dict(self.conf, {"SECURITY_CRAWL_ENABLED": True, "SECURITY_CRAWL_MODE": "challenge"}):
            response = self.fetch(
                "/api/user/reset",
                method="POST",
                body="",
                headers={"User-Agent": USER_AGENT},
                follow_redirects=False,
            )
            self.assertNotEqual(response.code, 403)

    def test_polling_endpoints_exempt_even_when_challenged_mode_fails_closed(self):
        with mock.patch.dict(
            self.conf,
            {
                "SECURITY_CRAWL_ENABLED": True,
                "SECURITY_CRAWL_MODE": "challenge",
                "CAPTCHA_PROVIDER": "",
            },
        ):
            for path, method in (("/api/user/messages", "POST"), ("/api/user/info", "GET")):
                response = self.fetch(
                    path,
                    method=method,
                    body="{}" if method == "POST" else None,
                    headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
                    follow_redirects=False,
                )
                self.assertEqual(response.code, 200, path)
                self.assertNotEqual(json.loads(response.body).get("err"), "captcha.required")

    def test_captcha_verify_crawl_issues_allowance_then_retry_passes(self):
        with mock.patch.dict(
            self.conf,
            {
                "SECURITY_CRAWL_ENABLED": True,
                "SECURITY_CRAWL_MODE": "challenge",
                "CAPTCHA_PROVIDER": "image",
            },
        ):
            # 首次高风险请求被挑战（未配置放行凭据）
            first = self.fetch_challenged({})
            self.assertEqual(first.code, 403)
            data = json.loads(first.body)
            self.assertEqual(data["err"], "captcha.required")
            self.assertIs(data.get("available"), True)

            # 获取图形验证码（服务端签名 cookie 中带答案）
            captcha_rsp = self.fetch("/api/captcha/image", method="GET", headers={"User-Agent": USER_AGENT}, follow_redirects=False)
            self.assertEqual(captcha_rsp.code, 200)
            jar = self.response_cookies(captcha_rsp)
            self.assertIn("captcha_answer", jar)
            decoded = decode_signed_value(COOKIE_SECRET, "captcha_answer", jar["captcha_answer"])
            answer = decoded.decode("utf-8") if isinstance(decoded, bytes) else str(decoded)

            # 提交验证码：/api/captcha/verify 以 scene=crawl 签发放行凭据
            body = urlencode({"provider": "image", "scene": "crawl", "captcha_code": answer})
            cookie_header = "; ".join(f"{k}={v}" for k, v in jar.items())
            verify = self.fetch(
                "/api/captcha/verify",
                method="POST",
                body=body,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Cookie": cookie_header,
                    "User-Agent": USER_AGENT,
                },
                follow_redirects=False,
            )
            verify_data = json.loads(verify.body)
            self.assertEqual(verify_data["err"], "ok")
            updates = self.response_cookies(verify)
            self.assertIn("crawl_allowance", updates)
            jar.update({k: v for k, v in updates.items() if v})

            # 携带放行凭据重试原请求：不再被挑战
            retry = self.fetch_challenged({}, cookies=jar)
            self.assertEqual(retry.code, 200)
            self.assertNotEqual(json.loads(retry.body).get("err"), "captcha.required")
