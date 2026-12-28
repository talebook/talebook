# -*- coding: utf-8 -*-
"""格式精简：插件校验、管理员接口、后台任务统计/通知与取消。"""

import contextlib
import json
import os
import tempfile
from unittest import mock

from tests.test_main import BID_AZW3, BID_EPUB, TestWithUserLogin, get_db
from tests.test_main import setUpModule as init
from webserver.models import Message, Reader
from webserver.plugins.tool.format_pruning.provider import (
    FORMAT_GROUP_KEYS,
    FormatPruningError,
    normalize_groups,
)
from webserver.services.background_service import BackgroundService, BackgroundTask
from webserver.services.format_pruning import FormatPruningService
from webserver.services.plugin_runtime import install_builtin


BASE_URL = "/api/admin/book/format-pruning"


def setUpModule():
    init()
    session = get_db()
    install_builtin(session, "talebook.tool.format-pruning", installed_by=1)
    session.commit()


@contextlib.contextmanager
def temporary_formats(db, book_id, formats):
    """给测试书籍临时添加格式文件，结束后移除，避免污染共享测试书库。"""
    with tempfile.TemporaryDirectory() as directory:
        for fmt in formats:
            path = os.path.join(directory, "sample.%s" % fmt.lower())
            with open(path, "wb") as handle:
                handle.write(("%s sample" % fmt).encode("utf-8"))
            db.add_format(book_id, fmt, path, index_is_id=True, replace=False)
        try:
            yield
        finally:
            current = {str(item).upper() for item in db.new_api.formats(book_id)}
            removable = [fmt for fmt in formats if fmt in current]
            if removable:
                db.new_api.remove_formats({book_id: removable})


class FormatPruningAdminCase(TestWithUserLogin):
    def set_admin(self, is_admin):
        session = get_db()
        user = session.query(Reader).filter(Reader.id == 1).first()
        original = user.admin
        user.admin = is_admin
        session.commit()
        return session, user, original

    def restore_admin(self, session, user, original):
        session.rollback()
        user.admin = original
        session.commit()

    def latest_message(self):
        session = get_db()
        return session.query(Message).filter(Message.reader_id == 1).order_by(Message.id.desc()).first()


class TestFormatPruningProvider(FormatPruningAdminCase):
    def test_normalize_groups_validates_all_formats_guard(self):
        self.assertEqual(normalize_groups(["PDF", "kindle", "pdf"]), ["pdf", "kindle"])
        with self.assertRaises(FormatPruningError) as ctx:
            normalize_groups(list(FORMAT_GROUP_KEYS))
        self.assertIn("全部格式", str(ctx.exception))
        with self.assertRaises(FormatPruningError):
            normalize_groups([])
        with self.assertRaises(FormatPruningError):
            normalize_groups(["unknown"])


class TestFormatPruningApi(FormatPruningAdminCase):
    def test_requires_admin(self):
        session, user, original = self.set_admin(False)
        try:
            self.assertEqual(self.json(BASE_URL)["err"], "permission.not_admin")
            response = self.json(BASE_URL, method="POST", body=json.dumps({"groups": ["pdf"]}))
            self.assertEqual(response["err"], "permission.not_admin")
        finally:
            self.restore_admin(session, user, original)

    def test_rejects_all_groups_and_invalid_params(self):
        response = self.json(BASE_URL, method="POST", body=json.dumps({"groups": list(FORMAT_GROUP_KEYS)}))
        self.assertEqual(response["err"], "params.groups.all")
        self.assertIn("全部格式", response["msg"])

        empty = self.json(BASE_URL, method="POST", body=json.dumps({"groups": []}))
        self.assertEqual(empty["err"], "params.groups.empty")

        unknown = self.json(BASE_URL, method="POST", body=json.dumps({"groups": ["mobi"]}))
        self.assertEqual(unknown["err"], "params.groups.invalid")

        invalid = self.json(BASE_URL, method="POST", body="not-json")
        self.assertEqual(invalid["err"], "params.invalid")

        bad_ids = self.json(
            BASE_URL,
            method="POST",
            body=json.dumps({"groups": ["pdf"], "idlist": [1, "bad"]}),
        )
        self.assertEqual(bad_ids["err"], "params.error.idlist")
        self.assertFalse(FormatPruningService().status()["is_running"])

    def test_disabled_and_empty_scope(self):
        with mock.patch("webserver.handlers.format_pruning.PluginRuntime.enabled_providers", return_value=[]):
            response = self.json(BASE_URL, method="POST", body=json.dumps({"groups": ["pdf"]}))
            self.assertEqual(response["err"], "plugin.disabled")
        with mock.patch.object(FormatPruningService, "start") as start:
            response = self.json(BASE_URL, method="POST", body=json.dumps({"groups": ["pdf"], "idlist": []}))
            self.assertEqual(response["err"], "ok")
            self.assertEqual(start.call_args.args[2], [])
            response = self.json(BASE_URL, method="POST", body=json.dumps({"groups": ["pdf"], "idlist": None}))
            self.assertEqual(response["err"], "params.error.idlist")
            start.assert_called_once()

    def test_dry_run_does_not_delete_formats(self):
        with temporary_formats(self._app.settings["legacy"], BID_EPUB, ["PDF"]):
            response = self.json(
                BASE_URL,
                method="POST",
                body=json.dumps({"groups": ["pdf"], "idlist": [BID_EPUB], "dry_run": True}),
            )
            self.assertEqual(response["err"], "ok")
            status = response["status"]
            self.assertEqual(status["checked"], 1)
            self.assertEqual(status["cleaned"], 1)
            self.assertEqual(status["deleted_formats"], 1)
            self.assertTrue(status["dry_run"])
            formats = {str(item).upper() for item in self._app.settings["legacy"].new_api.formats(BID_EPUB)}
            self.assertIn("PDF", formats)
            self.assertIn("EPUB", formats)

    def test_prunes_only_redundant_formats_and_notifies(self):
        # 书 1 有 EPUB + PDF + TXT；书 4 只有 AZW3。选择 TXT + AZW3/MOBI 组后：
        # 书 1 只删 TXT 并保留 EPUB；书 4 因删除后无剩余格式必须保留 AZW3。
        with temporary_formats(self._app.settings["legacy"], BID_EPUB, ["PDF", "TXT"]):
            db = self._app.settings["legacy"]
            before_meta = db.get_metadata(BID_EPUB, index_is_id=True)
            before_title = before_meta.title
            before_authors = list(before_meta.authors)

            response = self.json(
                BASE_URL,
                method="POST",
                body=json.dumps({"groups": ["txt", "kindle"], "idlist": [BID_EPUB, BID_AZW3]}),
            )
            self.assertEqual(response["err"], "ok")
            self.assertTrue(response["status"]["is_running"] is False)
            status = self.json(BASE_URL)
            self.assertEqual(status["err"], "ok")
            self.assertEqual([group["key"] for group in status["groups"]], list(FORMAT_GROUP_KEYS))

            current = status["status"]
            self.assertEqual(current["checked"], 2)
            self.assertEqual(current["cleaned"], 1)
            self.assertEqual(current["deleted_formats"], 1)
            self.assertEqual(current["protected"], 1)
            self.assertEqual(current["skipped"], 0)
            self.assertEqual(current["failed"], 0)
            self.assertEqual(current["task"]["status"], BackgroundTask.STATUS_COMPLETED)
            self.assertEqual(current["task"]["progress"], 100)
            self.assertEqual(current["task"]["progress_data"]["checked"], 2)

            book1_formats = {str(item).upper() for item in db.new_api.formats(BID_EPUB)}
            self.assertEqual(book1_formats, {"EPUB", "PDF"})
            book4_formats = {str(item).upper() for item in db.new_api.formats(BID_AZW3)}
            self.assertEqual(book4_formats, {"AZW3"})

            after_meta = db.get_metadata(BID_EPUB, index_is_id=True)
            self.assertEqual(after_meta.title, before_title)
            self.assertEqual(list(after_meta.authors), before_authors)

            message = self.latest_message()
            self.assertIsNotNone(message)
            self.assertEqual(message.status, "warning")
            self.assertIn("格式精简任务已完成", message.data["message"])
            self.assertIn("保留 1 本", message.data["message"])

    def test_failure_is_isolated_per_book(self):
        with temporary_formats(self._app.settings["legacy"], BID_EPUB, ["PDF"]):
            response = self.json(
                BASE_URL,
                method="POST",
                body=json.dumps({"groups": ["pdf"], "idlist": [BID_EPUB, 999999]}),
            )
            self.assertEqual(response["err"], "ok")
            status = response["status"]
            self.assertEqual(status["checked"], 2)
            self.assertEqual(status["cleaned"], 1)
            self.assertEqual(status["failed"], 1)
            self.assertEqual(status["errors"][0]["book_id"], 999999)
            self.assertEqual(status["task"]["status"], BackgroundTask.STATUS_COMPLETED)
            message = self.latest_message()
            self.assertEqual(message.status, "warning")
            self.assertIn("失败 1 本", message.data["message"])

    def test_rejects_second_task_while_running(self):
        service = FormatPruningService()
        with mock.patch.object(service, "is_running", True):
            response = self.json(BASE_URL, method="POST", body=json.dumps({"groups": ["pdf"]}))
        self.assertEqual(response["err"], "task.running")

    def test_cancel_running_task_and_service_stops(self):
        background = BackgroundService()
        task = background.update_task(
            service_type=BackgroundTask.SERVICE_TYPE_FORMAT_PRUNE,
            service_item="格式精简",
            progress=0,
        )
        try:
            running = self.json(BASE_URL + "/cancel", method="POST", body=json.dumps({"task_id": task.id}))
            self.assertEqual(running["err"], "ok")
            self.assertEqual(background.get_task(task.id)["status"], BackgroundTask.STATUS_CANCELLED)
            again = self.json(BASE_URL + "/cancel", method="POST", body=json.dumps({"task_id": task.id}))
            self.assertEqual(again["err"], "task.not_running")
            missing = self.json(BASE_URL + "/cancel", method="POST", body=json.dumps({"task_id": 99999999}))
            self.assertEqual(missing["err"], "task.not_found")
        finally:
            background._tasks.pop(task.id, None)

        with temporary_formats(self._app.settings["legacy"], BID_EPUB, ["PDF"]):
            original_cancelled = FormatPruningService._cancelled
            checks = {"count": 0}

            def cancel_on_second_check(service):
                checks["count"] += 1
                if checks["count"] == 2:
                    background.cancel_task(service.task_id)
                return original_cancelled(service)

            with mock.patch.object(FormatPruningService, "_cancelled", cancel_on_second_check):
                FormatPruningService().start(1, ["pdf"], [BID_EPUB, BID_AZW3], False)
            status = FormatPruningService().status()
            self.assertFalse(status["is_running"])
            self.assertEqual(status["checked"], 1)
            self.assertEqual(status["cleaned"], 1)
            self.assertEqual(status["task"]["status"], BackgroundTask.STATUS_CANCELLED)
            message = self.latest_message()
            self.assertEqual(message.status, "warning")
            self.assertIn("已取消", message.data["message"])
