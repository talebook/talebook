# -*- coding: utf-8 -*-
"""格式精简核心逻辑单测（standalone，不依赖 calibre）。"""

import unittest
from unittest import mock

from webserver.models import Message
from webserver.plugins.tool.format_pruning.provider import FORMAT_GROUP_KEYS, normalize_groups
from webserver.services import AsyncService
from webserver.services.background_service import BackgroundService, BackgroundTask
from webserver.services.format_pruning import FormatPruningService


class FakeMetadata:
    def __init__(self, formats):
        self.formats = list(formats)
        self.title = "Original Title"
        self.authors = ["Original Author"]


class FakeDb:
    def __init__(self, formats_by_book, errors=None):
        self.formats_by_book = dict(formats_by_book)
        self.errors = set(errors or ())

    def all_book_ids(self):
        return list(self.formats_by_book)

    def has_id(self, book_id):
        try:
            return int(book_id) in self.formats_by_book
        except (TypeError, ValueError):
            return False

    def get_metadata(self, book_id, index_is_id=False):
        if book_id in self.errors:
            raise RuntimeError("metadata unavailable for %s" % book_id)
        # 与真实 Calibre 保持一致：未知 ID 返回空 Metadata，而不是 None。
        return FakeMetadata(self.formats_by_book.get(book_id, []))


class FakeSession:
    def __init__(self):
        self.added = []
        self.commits = 0
        self.closed = 0

    def add(self, item):
        self.added.append(item)

    def commit(self):
        self.commits += 1

    def close(self):
        self.closed += 1


class TestFormatPruningService(unittest.TestCase):
    def setUp(self):
        self.service = FormatPruningService()
        self.service.is_running = False
        self.service.task_id = None
        self.service._total = 0
        self.service.checked = 0
        self.service.cleaned = 0
        self.service.deleted_formats = 0
        self.service.protected = 0
        self.service.skipped = 0
        self.service.failed = 0
        self.service.errors = []
        self.service.last_message = ""
        self.session = FakeSession()
        self.fake_db = FakeDb(
            {
                1: ["EPUB", "PDF", "TXT"],
                2: ["AZW3"],
                3: ["PDF"],
                4: ["EPUB", "AZW3", "MOBI"],
            }
        )
        self._previous_async_db = AsyncService().db
        self._previous_async_session_maker = AsyncService().session_maker
        AsyncService().setup(self.fake_db, lambda: self.session)
        self.async_patch = mock.patch.object(AsyncService, "async_mode", return_value=False)
        self.async_patch.start()
        self.remove_patch = mock.patch("webserver.services.format_pruning.remove_formats_preserving_external_files")
        self.remove = self.remove_patch.start()
        self.removed_calls = []
        self.remove.side_effect = self._remove_formats
        self.background = BackgroundService()
        self.created_task_ids = []

    def tearDown(self):
        self.remove_patch.stop()
        self.async_patch.stop()
        for task_id in self.created_task_ids:
            self.background._tasks.pop(task_id, None)
        self.service.task_id = None
        self.service.close_session()
        # 恢复其他测试模块依赖的全局 Calibre 书库配置，避免单测把 AsyncService.db 置空。
        AsyncService().setup(self._previous_async_db, self._previous_async_session_maker)

    def _remove_formats(self, db, session, book_id, formats):
        self.removed_calls.append((book_id, list(formats)))
        formats_set = set(formats)
        self.fake_db.formats_by_book[book_id] = [
            fmt for fmt in self.fake_db.formats_by_book[book_id] if fmt not in formats_set
        ]

    def run_start(self, groups, idlist=None, dry_run=False):
        self.service.start(1, groups, idlist, dry_run)
        task_id = self.service.status().get("task_id")
        if task_id:
            self.created_task_ids.append(task_id)

    def messages(self):
        return [item for item in self.session.added if isinstance(item, Message)]

    def test_empty_scope_never_enumerates_library(self):
        with mock.patch.object(self.fake_db, "all_book_ids") as enumerate_books:
            self.run_start(["pdf"], idlist=[])
        enumerate_books.assert_not_called()
        self.remove.assert_not_called()

    def test_enumeration_failure_releases_registered_task(self):
        def fail():
            self.assertIsNotNone(self.service.task_id)
            raise RuntimeError("enumeration failed")

        with mock.patch.object(self.fake_db, "all_book_ids", side_effect=fail):
            self.run_start(["pdf"])
        self.assertIn("enumeration failed", self.service.last_message)
        self.assertFalse(self.service.is_running)
        self.remove.assert_not_called()

    def test_all_groups_still_rejected_by_service(self):
        with self.assertRaises(Exception) as ctx:
            self.run_start(list(FORMAT_GROUP_KEYS))
        self.assertIn("全部格式", str(ctx.exception))
        self.assertEqual(self.remove.call_count, 0)
        self.assertFalse(self.service.is_running)

    def test_only_prunes_redundant_formats_saves_stats_and_notifies(self):
        self.run_start(["pdf", "kindle"], idlist=[1, 2, 3, 4])
        # 书 1 只删 PDF（剩余 EPUB/TXT）；书 2 只有 AZW3 保留；
        # 书 3 只有 PDF 保留；书 4 有 EPUB/AZW3/MOBI，删除 AZW3 和 MOBI。
        self.assertEqual(self.remove.call_count, 2)
        self.assertEqual(self.fake_db.formats_by_book[1], ["EPUB", "TXT"])
        self.assertEqual(self.fake_db.formats_by_book[2], ["AZW3"])
        self.assertEqual(self.fake_db.formats_by_book[3], ["PDF"])
        self.assertEqual(self.fake_db.formats_by_book[4], ["EPUB"])

        status = self.service.status()
        self.assertFalse(status["is_running"])
        self.assertEqual(status["total"], 4)
        self.assertEqual(status["checked"], 4)
        self.assertEqual(status["cleaned"], 2)
        self.assertEqual(status["deleted_formats"], 3)
        self.assertEqual(status["protected"], 2)
        self.assertEqual(status["skipped"], 0)
        self.assertEqual(status["failed"], 0)
        self.assertEqual(status["task"]["status"], BackgroundTask.STATUS_COMPLETED)
        self.assertEqual(status["task"]["progress"], 100)
        self.assertEqual(status["task"]["progress_data"]["cleaned"], 2)
        self.assertEqual(status["task"]["progress_data"]["protected"], 2)

        messages = self.messages()
        self.assertGreaterEqual(len(messages), 2)
        self.assertEqual(messages[0].status, "success")
        self.assertIn("任务已启动", messages[0].data["message"])
        self.assertEqual(messages[-1].status, "warning")
        self.assertIn("格式精简任务已完成", messages[-1].data["message"])
        self.assertIn("删除 3 个格式", messages[-1].data["message"])
        self.assertIn("保留 2 本", messages[-1].data["message"])

    def test_skips_books_without_target_format(self):
        self.run_start(["pdf"], idlist=[2, 4])
        self.assertEqual(self.remove.call_count, 0)
        status = self.service.status()
        self.assertEqual(status["skipped"], 2)
        self.assertEqual(status["cleaned"], 0)
        self.assertEqual(status["protected"], 0)
        self.assertEqual(self.messages()[-1].status, "success")

    def test_dry_run_reports_without_deleting(self):
        self.run_start(["pdf"], idlist=[1, 3], dry_run=True)
        self.assertEqual(self.remove.call_count, 0)
        self.assertEqual(self.fake_db.formats_by_book[1], ["EPUB", "PDF", "TXT"])
        self.assertEqual(self.fake_db.formats_by_book[3], ["PDF"])
        status = self.service.status()
        self.assertEqual(status["checked"], 2)
        self.assertEqual(status["cleaned"], 1)
        self.assertEqual(status["deleted_formats"], 1)
        self.assertEqual(status["protected"], 1)
        self.assertTrue(status["dry_run"])
        self.assertIn("检查 1 本书", self.messages()[-1].data["message"])

    def test_missing_book_id_is_recorded_as_failed(self):
        self.assertFalse(self.fake_db.has_id(99))
        self.assertEqual(self.fake_db.get_metadata(99, index_is_id=True).formats, [])
        self.run_start(["pdf"], idlist=[1, 99])
        self.assertEqual(self.remove.call_count, 1)
        status = self.service.status()
        self.assertEqual(status["checked"], 2)
        self.assertEqual(status["cleaned"], 1)
        self.assertEqual(status["failed"], 1)
        self.assertEqual(status["skipped"], 0)
        self.assertEqual(status["errors"], [{"book_id": 99, "error": "书籍不存在"}])
        self.assertEqual(self.messages()[-1].status, "warning")
        self.assertIn("失败 1 本", self.messages()[-1].data["message"])

    def test_failure_is_isolated_and_reported(self):
        self.fake_db.errors.add(2)
        self.run_start(["pdf"], idlist=[1, 2, 3])
        self.assertEqual(self.remove.call_count, 1)
        status = self.service.status()
        self.assertEqual(status["checked"], 3)
        self.assertEqual(status["cleaned"], 1)
        self.assertEqual(status["protected"], 1)
        self.assertEqual(status["failed"], 1)
        self.assertEqual(status["errors"], [{"book_id": 2, "error": "metadata unavailable for 2"}])
        self.assertEqual(status["task"]["status"], BackgroundTask.STATUS_COMPLETED)
        self.assertEqual(self.messages()[-1].status, "warning")
        self.assertIn("失败 1 本", self.messages()[-1].data["message"])

    def test_second_start_rejected_while_running(self):
        self.service.is_running = True
        with self.assertRaises(Exception) as ctx:
            self.service.start(1, ["pdf"], None, False)
        self.assertIn("正在运行", str(ctx.exception))
        self.assertEqual(self.remove.call_count, 0)

    def test_cancellation_stops_between_books(self):
        calls = {"count": 0}

        def cancel_on_second_check(service):
            calls["count"] += 1
            if calls["count"] == 1:
                return False
            self.background.cancel_task(service.task_id)
            return True

        with mock.patch.object(FormatPruningService, "_cancelled", cancel_on_second_check):
            self.run_start(["pdf"], idlist=[1, 3, 4])
        task_id = self.service.task_id
        self.assertEqual(self.remove.call_count, 1)
        self.assertEqual(self.fake_db.formats_by_book[1], ["EPUB", "TXT"])
        self.assertEqual(self.fake_db.formats_by_book[3], ["PDF"])
        status = self.service.status()
        self.assertFalse(status["is_running"])
        self.assertEqual(status["checked"], 1)
        self.assertEqual(status["cleaned"], 1)
        task = self.background.get_task(task_id)
        self.assertEqual(task["status"], BackgroundTask.STATUS_CANCELLED)
        self.assertEqual(self.messages()[-1].status, "warning")
        self.assertIn("已取消", self.messages()[-1].data["message"])

    def test_cancellation_during_last_book_still_marks_task_cancelled(self):
        original_process = self.service._process_book

        def process_and_cancel(book_id, target_formats):
            original_process(book_id, target_formats)
            self.background.cancel_task(self.service.task_id)

        with mock.patch.object(self.service, "_process_book", side_effect=process_and_cancel):
            self.run_start(["pdf"], idlist=[1])
        task_id = self.service.task_id
        status = self.service.status()
        self.assertFalse(status["is_running"])
        self.assertEqual(self.remove.call_count, 1)
        self.assertEqual(status["checked"], 1)
        self.assertEqual(status["cleaned"], 1)
        task = self.background.get_task(task_id)
        self.assertEqual(task["status"], BackgroundTask.STATUS_CANCELLED)
        # 已取消的任务不能被后续收尾覆盖为 completed。
        self.assertTrue(self.background.complete_task(task_id))
        self.assertEqual(self.background.get_task(task_id)["status"], BackgroundTask.STATUS_CANCELLED)
        self.assertEqual(self.messages()[-1].status, "warning")
        self.assertIn("已取消", self.messages()[-1].data["message"])

    def test_normalize_groups_returns_ordered_unique_keys(self):
        self.assertEqual(normalize_groups(["PDF", "kindle", "pdf", "txt"]), ["pdf", "kindle", "txt"])


if __name__ == "__main__":
    unittest.main()
