#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

"""反爬 challenge 模式的 HTTP 级集成测试（P3）。"""

import json
from unittest import mock

from tests.test_fingerprint_binding import TestSessionInvalidation
from webserver.services import crawl_risk

USER_AGENT = "python-requests/2.31.0"


class TestCrawlPolicyHttp(TestSessionInvalidation):
    def setUp(self):
        super().setUp()
        crawl_risk.reset_state_for_tests()

    def tearDown(self):
        crawl_risk.reset_state_for_tests()
        super().tearDown()

    def fetch_messages(self, headers, cookies=None):
        merged = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
        merged.update(headers or {})
        if cookies:
            cookie_header = "; ".join(f"{k}={v}" for k, v in cookies.items())
            merged["Cookie"] = cookie_header
        return self.fetch(
            "/api/user/messages?token=SECRET_SIGNED_TOKEN",
            method="POST",
            body="{}",
            headers=merged,
            follow_redirects=False,
        )

    def test_monitor_logs_sanitized_path_without_token(self):
        with mock.patch.dict(self.conf, {"SECURITY_CRAWL_ENABLED": True, "SECURITY_CRAWL_MODE": "monitor"}):
            with self.assertLogs(level="WARNING") as captured:
                response = self.fetch_messages({})
            self.assertEqual(response.code, 200)
            joined = "\n".join(captured.output)
            self.assertIn("SECURITY: crawl risk", joined)
            self.assertNotIn("SECRET_SIGNED_TOKEN", joined)
            self.assertNotIn("/api/user/messages?token=", joined)

    def test_challenge_fails_closed_when_captcha_unconfigured(self):
        with mock.patch.dict(
            self.conf,
            {
                "SECURITY_CRAWL_ENABLED": True,
                "SECURITY_CRAWL_MODE": "challenge",
                "CAPTCHA_PROVIDER": "",
            },
        ):
            response = self.fetch_messages({})
            self.assertEqual(response.code, 403)
            data = json.loads(response.body)
            self.assertEqual(data["err"], "captcha.required")
            self.assertEqual(data["scene"], "crawl")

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
                first = self.fetch_messages({})
                self.assertEqual(first.code, 200)
                self.assertNotEqual(json.loads(first.body).get("err"), "captcha.required")
                cookies = self.response_cookies(first)
                self.assertIn("crawl_allowance", cookies)
                second = self.fetch_messages({}, cookies=cookies)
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
                first = self.fetch_messages({})
                cookies = self.response_cookies(first)
                self.assertIn("crawl_allowance", cookies)
            with mock.patch(
                "webserver.handlers.captcha.check_captcha",
                side_effect=AssertionError("should not re-run captcha for allowance holder"),
            ):
                second = self.fetch_messages({}, cookies=cookies)
                self.assertEqual(second.code, 200)

    def test_monitor_allows_request_without_captcha(self):
        with mock.patch.dict(self.conf, {"SECURITY_CRAWL_ENABLED": True, "SECURITY_CRAWL_MODE": "monitor"}):
            response = self.fetch_messages({})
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
