# -*- coding: utf-8 -*-
"""EPUB 结构修复的 HTTP 与权限集成测试（需要 Calibre 测试环境）。"""

import json
from unittest import mock

from tests.test_main import BID_EPUB, BID_TXT, TestApp
from tests.test_main import setUpModule as init_main
from webserver.handlers.base import BaseHandler
from webserver.plugins.runtime import ToolReport
from webserver.plugins.tool.epub_repair.repair_lib import EpubRepairError
from webserver.services.background_service import BackgroundTask
from webserver.services.epub_repair import EpubRepairService


def setUpModule():
    init_main()


class TestEpubRepairToolHttp(TestApp):
    @mock.patch("webserver.handlers.plugin_booktools.overwrite_format", return_value="/tmp/backup.epub")
    @mock.patch("webserver.handlers.plugin_booktools.import_as_new_book", return_value=9501)
    @mock.patch("webserver.plugins.tool.epub_repair.provider.repair_epub")
    def test_run_requires_admin(self, m_repair, _m_import, _m_overwrite):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            d = self.json(
                "/api/plugins/talebook.tool.epub-repair/exec/tool.run",
                method="POST",
                body=json.dumps({"book_id": BID_EPUB, "output_mode": "new", "params": {}}),
            )
        self.assertEqual(d["err"], "permission.not_admin")
        self.assertFalse(m_repair.called)

    def test_tool_actions_include_epub_repair_for_epub_only(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            epub = self.json("/api/plugins/tools/book-actions?book_id=%s" % BID_EPUB)
            txt = self.json("/api/plugins/tools/book-actions?book_id=%s" % BID_TXT)
        self.assertEqual(epub["err"], "ok")
        self.assertIn("talebook.tool.epub-repair", {action["plugin_key"] for action in epub["actions"]})
        self.assertNotIn("talebook.tool.epub-repair", {action["plugin_key"] for action in txt["actions"]})

    def test_describe_requires_admin(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            d = self.json(
                "/api/plugins/talebook.tool.epub-repair/exec/tool.describe",
                method="POST",
                body="{}",
            )
        self.assertEqual(d["err"], "permission.not_admin")

    def test_describe_reports_options_and_modes(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.epub-repair/exec/tool.describe",
                method="POST",
                body="{}",
            )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["plugin_key"], "talebook.tool.epub-repair")
        self.assertEqual(d["formats"], ["EPUB"])
        self.assertEqual(set(d["output_modes"]), {"new", "overwrite"})
        self.assertIn("force_reconvert_available", d["options"])
        self.assertEqual(d["options"]["new_book_suffix"], "（结构修复版）")

    def test_preview_requires_admin(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            d = self.json(
                "/api/plugins/talebook.tool.epub-repair/exec/tool.preview",
                method="POST",
                body=json.dumps({"book_id": BID_EPUB}),
            )
        self.assertEqual(d["err"], "permission.not_admin")

    @mock.patch("webserver.handlers.plugin_booktools.require_book_captcha")
    @mock.patch("webserver.handlers.plugin_booktools.PluginRuntime.read")
    def test_preview_returns_structure_report_without_captcha(self, m_read, m_captcha):
        m_read.return_value = ToolReport.from_dict(
            {
                "ok": True,
                "rejected": False,
                "can_repair": True,
                "issues": [{"code": "broken_toc", "path": "OEBPS/toc.ncx", "message": "目录链接失效"}],
                "counts": {"broken_toc_links": 1, "total_issues": 1},
                "metadata": {"title": "测试书", "authors": ["测试作者"]},
            }
        )
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.epub-repair/exec/tool.preview",
                method="POST",
                body=json.dumps({"book_id": BID_EPUB, "params": {}}),
            )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["book_id"], BID_EPUB)
        self.assertEqual(d["issues"][0]["code"], "broken_toc")
        self.assertEqual(d["metadata"]["title"], "测试书")
        self.assertEqual(m_read.call_args.kwargs["timeout"], 120)
        self.assertFalse(m_captcha.called)

    @mock.patch("webserver.handlers.plugin_booktools.import_as_new_book", return_value=9502)
    @mock.patch("webserver.plugins.tool.epub_repair.provider.repair_epub")
    def test_run_save_as_new_book(self, m_repair, m_import):
        def fake_repair(src, out, force_reconvert=False):
            with open(out, "wb") as handle:
                handle.write(b"repaired epub bytes")
            return {
                "ok": True,
                "repaired": True,
                "reconverted": False,
                "metadata": {"title": "测试书"},
                "stats": {"fixed_toc": 2},
            }

        m_repair.side_effect = fake_repair
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.epub-repair/exec/tool.run",
                method="POST",
                body=json.dumps({"book_id": BID_EPUB, "output_mode": "new", "params": {"force_reconvert": False}}),
            )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["output_mode"], "new")
        self.assertEqual(d["book_id"], 9502)
        self.assertTrue(d["repaired"])
        self.assertEqual(d["stats"]["fixed_toc"], 2)
        self.assertFalse(m_repair.call_args.kwargs["force_reconvert"])
        self.assertEqual(m_import.call_args.kwargs["title_suffix"], "（结构修复版）")
        self.assertNotIn("path", d)

    @mock.patch("webserver.handlers.plugin_booktools.overwrite_format", return_value="/tmp/backup.epub")
    @mock.patch("webserver.handlers.plugin_booktools._sync_book_meta")
    @mock.patch("webserver.plugins.tool.epub_repair.provider.repair_epub")
    def test_run_overwrite_passes_force_reconvert_and_syncs_empty_meta(self, m_repair, m_sync, m_overwrite):
        def fake_repair(src, out, force_reconvert=False):
            with open(out, "wb") as handle:
                handle.write(b"repaired epub bytes")
            return {"ok": True, "repaired": True, "reconverted": True, "metadata": {}, "stats": {"reconverted": 1}}

        m_repair.side_effect = fake_repair
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.epub-repair/exec/tool.run",
                method="POST",
                body=json.dumps({"book_id": BID_EPUB, "output_mode": "overwrite", "params": {"force_reconvert": True}}),
            )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["output_mode"], "overwrite")
        self.assertEqual(d["book_id"], BID_EPUB)
        # exec/tool.run 按契约剥离内部临时路径与备份路径，不向客户端暴露。
        self.assertNotIn("backup_path", d)
        self.assertNotIn("path", d)
        self.assertTrue(d["reconverted"])
        self.assertTrue(m_repair.call_args.kwargs["force_reconvert"])
        # 写回后的元数据同步由平台无条件调用；结构修复不修改元数据，因此传入空更新。
        m_sync.assert_called_once_with(mock.ANY, BID_EPUB, {})

    @mock.patch("webserver.plugins.tool.epub_repair.provider.repair_epub")
    def test_run_rejects_encrypted_epub_with_clear_error(self, m_repair):
        m_repair.side_effect = EpubRepairError("加密 EPUB 不支持结构修复", code="encrypted")
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.epub-repair/exec/tool.run",
                method="POST",
                body=json.dumps({"book_id": BID_EPUB, "output_mode": "new", "params": {}}),
            )
        self.assertEqual(d["err"], "booktools.failed")
        self.assertIn("加密", d["msg"])


class TestEpubRepairBatchHttp(TestApp):
    def test_admin_endpoints_require_admin(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            for method, url, body in (
                ("GET", "/api/admin/book/epub-repair", None),
                ("POST", "/api/admin/book/epub-repair", json.dumps({"mode": "detect"})),
                ("POST", "/api/admin/book/epub-repair/cancel", json.dumps({"task_id": 1})),
            ):
                with self.subTest(url=url, method=method):
                    if method == "GET":
                        d = self.json(url)
                    else:
                        d = self.json(url, method=method, body=body)
                    self.assertEqual(d["err"], "permission.not_admin")

    @mock.patch("webserver.handlers.epub_repair.reconverter_available", return_value=False)
    @mock.patch.object(EpubRepairService, "status")
    def test_get_reports_status_and_options(self, m_status, _m_reconv):
        m_status.return_value = {
            "is_running": True,
            "task_id": 3,
            "mode": "repair",
            "save_mode": "overwrite",
            "total": 2,
            "checked": 1,
            "repaired": 1,
            "errors": [],
            "backups": [],
            "new_book_ids": [],
            "task": {"id": 3, "status": "running", "progress": 50},
        }
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json("/api/admin/book/epub-repair")
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["status"]["task_id"], 3)
        self.assertTrue(d["status"]["is_running"])
        self.assertEqual(d["options"]["modes"], ["detect", "repair"])
        self.assertEqual(d["options"]["save_modes"], ["overwrite", "new"])
        self.assertFalse(d["options"]["force_reconvert_available"])

    def test_start_validates_parameters(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            invalid_json = self.json("/api/admin/book/epub-repair", method="POST", body="{not json")
            bad_mode = self.json("/api/admin/book/epub-repair", method="POST", body=json.dumps({"mode": "bogus"}))
            bad_save = self.json(
                "/api/admin/book/epub-repair",
                method="POST",
                body=json.dumps({"mode": "repair", "save_mode": "replace"}),
            )
            bad_ids = self.json(
                "/api/admin/book/epub-repair",
                method="POST",
                body=json.dumps({"mode": "detect", "idlist": ["1"]}),
            )
        self.assertEqual(invalid_json["err"], "params.invalid")
        self.assertEqual(bad_mode["err"], "params.mode.invalid")
        self.assertEqual(bad_save["err"], "params.save_mode.invalid")
        self.assertEqual(bad_ids["err"], "params.error.idlist")

    @mock.patch.object(EpubRepairService, "status")
    @mock.patch.object(EpubRepairService, "start", return_value=77)
    def test_start_dispatches_batch_repair(self, m_start, m_status):
        m_status.return_value = {"is_running": True, "task_id": 77, "mode": "repair", "save_mode": "new"}
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/admin/book/epub-repair",
                method="POST",
                body=json.dumps({"mode": "repair", "save_mode": "new", "force_reconvert": True, "idlist": [1, 2]}),
            )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["task_id"], 77)
        self.assertIn("已启动", d["msg"])
        self.assertEqual(m_start.call_args.args[0], 1)
        self.assertEqual(m_start.call_args.args[1:5], ("repair", [1, 2], "new", True))

    @mock.patch.object(EpubRepairService, "status", return_value={"is_running": True, "task_id": 77})
    @mock.patch.object(EpubRepairService, "start")
    def test_start_returns_task_running(self, m_start, _m_status):
        m_start.side_effect = EpubRepairError("A task is already running", code="task.running")
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json("/api/admin/book/epub-repair", method="POST", body=json.dumps({"mode": "detect"}))
        self.assertEqual(d["err"], "task.running")

    @mock.patch("webserver.handlers.epub_repair.BackgroundService.cancel_task", return_value=True)
    @mock.patch("webserver.handlers.epub_repair.BackgroundService.get_task")
    def test_cancel_requires_running_epub_repair_task(self, m_get_task, m_cancel):
        m_get_task.return_value = {
            "id": 77,
            "status": BackgroundTask.STATUS_RUNNING,
            "service_type": BackgroundTask.SERVICE_TYPE_EPUB_REPAIR,
        }
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/admin/book/epub-repair/cancel",
                method="POST",
                body=json.dumps({"task_id": 77}),
            )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["task_id"], 77)
        self.assertIn("取消", d["msg"])
        m_cancel.assert_called_once_with(77)

        m_get_task.return_value = {
            "id": 77,
            "status": BackgroundTask.STATUS_COMPLETED,
            "service_type": BackgroundTask.SERVICE_TYPE_EPUB_REPAIR,
        }
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            ended = self.json(
                "/api/admin/book/epub-repair/cancel",
                method="POST",
                body=json.dumps({"task_id": 77}),
            )
        self.assertEqual(ended["err"], "task.not_running")

        m_get_task.return_value = None
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            missing = self.json(
                "/api/admin/book/epub-repair/cancel",
                method="POST",
                body=json.dumps({"task_id": 404}),
            )
        self.assertEqual(missing["err"], "task.not_found")
