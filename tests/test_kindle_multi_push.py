#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Kindle 多目标推送接口回归测试。"""

import json
from unittest import mock

from tests.test_main import (
    BID_EPUB,
    TestWithUserLogin,
    get_db,
    temporary_push_user_state,
)
from tests.test_main import setUpModule as init_test_app
from webserver.handlers.base import BaseHandler
from webserver.handlers.book import CONF, MAX_KINDLE_PUSH_TARGETS
from webserver.models import Item


def setUpModule():
    init_test_app()


class KindleMultiPushTest(TestWithUserLogin):
    def post_push(self, payload):
        return self.json(
            "/api/book/%d/send_to_device" % BID_EPUB,
            method="POST",
            body=json.dumps(payload),
        )

    def test_single_mailbox_remains_compatible_and_reports_results(self):
        with mock.patch("webserver.services.mail.MailService.send_book", return_value=None) as send_book:
            result = self.post_push({"device_type": "kindle", "mailbox": "  reader@kindle.com  "})

        self.assertEqual(result["err"], "ok")
        self.assertEqual(result["msg"], "服务器后台正在推送。您可关闭此窗口，继续浏览其他书籍。")
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(result["results"][0]["target"], "reader@kindle.com")
        self.assertEqual(result["results"][0]["status"], "queued")
        send_book.assert_called_once()
        self.assertEqual(send_book.call_args.args[3], "reader@kindle.com")

    def test_batch_pushes_each_mailbox_and_returns_queued_results(self):
        emails = ["one@kindle.com", "two@kindle.com", "three@kindle.com"]
        with mock.patch("webserver.services.mail.MailService.send_book", return_value=None) as send_book:
            result = self.post_push({"device_type": "kindle", "mailboxes": emails})

        self.assertEqual(result["err"], "ok")
        self.assertEqual([item["target"] for item in result["results"]], emails)
        self.assertEqual([item["status"] for item in result["results"]], ["queued"] * 3)
        self.assertEqual([call.args[3] for call in send_book.call_args_list], emails)

    def test_batch_deduplicates_targets_after_trimming(self):
        with mock.patch("webserver.services.mail.MailService.send_book", return_value=None) as send_book:
            result = self.post_push(
                {
                    "device_type": "kindle",
                    "mailboxes": ["one@kindle.com", " One@Kindle.com ", "two@kindle.com"],
                }
            )

        self.assertEqual(result["err"], "ok")
        self.assertEqual([item["target"] for item in result["results"]], ["one@kindle.com", "two@kindle.com"])
        self.assertEqual(send_book.call_count, 2)

    def test_partial_failure_keeps_other_targets_and_reports_per_target_errors(self):
        def send_book(_user_id, _site_url, _book, mail_to, _fmt, _path):
            if mail_to == "broken@kindle.com":
                raise RuntimeError("smtp rejected recipient")
            return None

        with mock.patch("webserver.services.mail.MailService.send_book", side_effect=send_book) as send:
            result = self.post_push(
                {
                    "device_type": "kindle",
                    "mailboxes": ["ok1@kindle.com", "broken@kindle.com", "ok2@kindle.com"],
                }
            )

        self.assertEqual(result["err"], "partial")
        results = {item["target"]: item for item in result["results"]}
        self.assertEqual(results["ok1@kindle.com"]["status"], "queued")
        self.assertEqual(results["ok2@kindle.com"]["status"], "queued")
        self.assertEqual(results["broken@kindle.com"]["status"], "failed")
        self.assertEqual(results["broken@kindle.com"]["err"], "upload.error")
        self.assertEqual([call.args[3] for call in send.call_args_list], [
            "ok1@kindle.com",
            "broken@kindle.com",
            "ok2@kindle.com",
        ])

    def test_invalid_mailbox_in_batch_is_rejected_per_target_while_valid_ones_send(self):
        with mock.patch("webserver.services.mail.MailService.send_book", return_value=None) as send_book:
            result = self.post_push(
                {
                    "device_type": "kindle",
                    "mailboxes": ["good@kindle.com", "not-an-email", "  "],
                }
            )

        self.assertEqual(result["err"], "partial")
        results = result["results"]
        self.assertEqual(results[0]["target"], "good@kindle.com")
        self.assertEqual(results[0]["status"], "queued")
        self.assertEqual((results[1]["target"], results[1]["err"]), ("not-an-email", "email.invalid"))
        self.assertEqual((results[2]["target"], results[2]["err"]), ("", "params.missing"))
        send_book.assert_called_once()

    def test_all_invalid_mailboxes_are_rejected_without_sending(self):
        with mock.patch("webserver.services.mail.MailService.send_book", return_value=None) as send_book:
            result = self.post_push({"device_type": "kindle", "mailboxes": ["bad", "also@bad"]})

        self.assertEqual(result["err"], "email.invalid")
        self.assertEqual([item["status"] for item in result["results"]], ["failed", "failed"])
        send_book.assert_not_called()

    def test_batch_limit_rejects_too_many_targets_before_any_send(self):
        emails = ["reader%d@kindle.com" % index for index in range(MAX_KINDLE_PUSH_TARGETS + 1)]
        with mock.patch("webserver.services.mail.MailService.send_book", return_value=None) as send_book:
            result = self.post_push({"device_type": "kindle", "mailboxes": emails})

        self.assertEqual(result["err"], "params.too_many")
        self.assertNotIn("results", result)
        send_book.assert_not_called()

    def test_batch_requires_list_of_strings_and_non_empty_targets(self):
        cases = (
            ({"device_type": "kindle", "mailboxes": "reader@kindle.com"}, "params.invalid"),
            ({"device_type": "kindle", "mailboxes": [123]}, "params.invalid"),
            ({"device_type": "kindle", "mailboxes": []}, "params.missing"),
        )
        with mock.patch("webserver.services.mail.MailService.send_book", return_value=None) as send_book:
            for payload, expected in cases:
                with self.subTest(payload=payload):
                    result = self.post_push(payload)
                    self.assertEqual(result["err"], expected)
        send_book.assert_not_called()

    def test_batch_permission_and_activation_checks_apply_to_entire_request(self):
        payload = {"device_type": "kindle", "mailboxes": ["one@kindle.com", "two@kindle.com"]}
        with mock.patch("webserver.services.mail.MailService.send_book", return_value=None) as send_book:
            with temporary_push_user_state(permission="P", active=True):
                self.assertEqual(self.post_push(payload)["err"], "permission")
            with temporary_push_user_state(permission="p", active=False):
                self.assertEqual(self.post_push(payload)["err"], "user.activation_required")
        send_book.assert_not_called()

    def test_guest_batch_respects_allow_guest_push_switch(self):
        payload = {"device_type": "kindle", "mailboxes": ["one@kindle.com", "two@kindle.com"]}
        with mock.patch.object(BaseHandler, "user_id", return_value=None):
            with mock.patch("webserver.services.mail.MailService.send_book", return_value=None) as send_book:
                with mock.patch.dict(CONF, {"ALLOW_GUEST_PUSH": False}):
                    result = self.post_push(payload)
                    self.assertEqual(result["err"], "user.need_login")
                    send_book.assert_not_called()

                with mock.patch.dict(CONF, {"ALLOW_GUEST_PUSH": True}):
                    result = self.post_push(payload)
                    self.assertEqual(result["err"], "ok")
                    self.assertEqual(len(result["results"]), 2)
                    self.assertEqual(send_book.call_count, 2)

    def test_batch_counts_one_push_not_one_per_target(self):
        session = get_db()
        before = session.query(Item).filter(Item.book_id == BID_EPUB).one().count_download

        with mock.patch("webserver.services.mail.MailService.send_book", return_value=None):
            result = self.post_push(
                {
                    "device_type": "kindle",
                    "mailboxes": ["one@kindle.com", "two@kindle.com", "three@kindle.com"],
                }
            )

        self.assertEqual(result["err"], "ok")
        session = get_db()
        after = session.query(Item).filter(Item.book_id == BID_EPUB).one()
        self.assertEqual(after.count_download, before + 1)
