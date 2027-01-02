#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""数据导出接口的集成测试（需要 Calibre 测试书库）。

纯渲染/采集逻辑测试见 tests/test_admin_export_render.py（不依赖 Calibre）。
"""

import io
import json
import threading
import unittest
import zipfile
from unittest import mock

from tests.test_main import TestWithAdminUser, get_db
from tests.test_main import setUpModule as init


def setUpModule():
    init()


from webserver import models  # noqa: E402
from webserver.handlers import admin_export  # noqa: E402
from webserver.handlers.base import BaseHandler  # noqa: E402
from webserver.services import data_export  # noqa: E402
from webserver.services.data_export import (  # noqa: E402
    EXPORT_COLUMNS,
    NOTES_TABLE,
    SENSITIVE_COLUMN_MARKERS,
    export_columns,
    release_export,
    try_acquire_export,
)


XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def all_table_names():
    return [table_name for table_name, _columns in export_columns()] + [NOTES_TABLE]


class TestExportParamValidation(TestWithAdminUser):
    def test_invalid_format_is_rejected(self):
        d = self.json("/api/admin/export?format=pdf")
        self.assertEqual(d["err"], "params.invalid")

    def test_missing_format_is_rejected(self):
        d = self.json("/api/admin/export")
        self.assertEqual(d["err"], "params.invalid")

    def test_unsupported_format_is_rejected(self):
        d = self.json("/api/admin/export?format=yaml")
        self.assertEqual(d["err"], "params.invalid")


class TestExportPermission(TestWithAdminUser):
    reader_id = 745001

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        session = get_db()
        session.query(models.Reader).filter(models.Reader.id == cls.reader_id).delete(synchronize_session=False)
        session.add(
            models.Reader(
                id=cls.reader_id,
                username="tb745_reader",
                name="TB745 Reader",
                email="tb745_reader@example.com",
                active=True,
                admin=False,
                permission="",
            )
        )
        session.commit()

    @classmethod
    def tearDownClass(cls):
        session = get_db()
        session.query(models.Reader).filter(models.Reader.id == cls.reader_id).delete(synchronize_session=False)
        session.commit()
        super().tearDownClass()

    def test_regular_user_cannot_export(self):
        # TestWithUserLogin/TestWithAdminUser 把 user_id mock 成 1（管理员），
        # 这里必须切到真实存在的非管理员读者，才能真正验证管理员闸门。
        with (
            mock.patch.object(BaseHandler, "user_id", return_value=self.reader_id),
            mock.patch.object(admin_export, "collect_export_data") as collect,
        ):
            d = self.json("/api/admin/export?format=xlsx")
        self.assertEqual(d["err"], "permission.not_admin")
        self.assertTrue(d.get("msg"))
        collect.assert_not_called()

    def test_visitor_cannot_export(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=None):
            d = self.json("/api/admin/export?format=xlsx")
        self.assertEqual(d["err"], "user.need_login")

    def test_admin_can_export_both_formats(self):
        # 正例：避免闸门方向写反时无人发现。
        for fmt, content_type in (("xlsx", XLSX_CONTENT_TYPE), ("csv", "application/zip")):
            response = self.fetch("/api/admin/export?format=%s" % fmt)
            self.assertEqual(response.code, 200)
            self.assertIn(content_type, response.headers.get("Content-Type", ""))
            self.assertTrue(response.body.startswith(b"PK"))


class TestAdminExportFiles(TestWithAdminUser):
    def _xlsx(self):
        from openpyxl import load_workbook

        response = self.fetch("/api/admin/export?format=xlsx")
        self.assertEqual(response.code, 200)
        return response, load_workbook(io.BytesIO(response.body))

    def _csv_zip(self):
        response = self.fetch("/api/admin/export?format=csv")
        self.assertEqual(response.code, 200)
        return response, zipfile.ZipFile(io.BytesIO(response.body))

    def test_xlsx_export_response_headers(self):
        response, _workbook = self._xlsx()
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertIn("attachment", response.headers.get("Content-Disposition", ""))
        self.assertIn(".xlsx", response.headers.get("Content-Disposition", ""))

    def test_csv_export_response_headers(self):
        response, _archive = self._csv_zip()
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertIn("attachment", response.headers.get("Content-Disposition", ""))
        self.assertIn(".zip", response.headers.get("Content-Disposition", ""))

    def test_xlsx_export_has_one_sheet_per_table_and_expected_columns(self):
        _response, workbook = self._xlsx()
        self.assertEqual(workbook.sheetnames, [name[:31] for name in all_table_names()])
        book_headers = [cell.value for cell in workbook["书籍元数据"][1]]
        for column in EXPORT_COLUMNS[0][1]:
            self.assertIn(column, book_headers)
        for column in ("collector_id", "scope", "book_type", "media_type", "create_time"):
            self.assertIn(column, book_headers)
        for column in ("publisher", "pubdate", "isbn", "comments"):
            self.assertIn(column, book_headers)
        user_headers = [cell.value for cell in workbook["用户"][1]]
        self.assertEqual(user_headers, dict(EXPORT_COLUMNS)["用户"])
        notes = {row[0].value: row[1].value for row in workbook[NOTES_TABLE].iter_rows(min_row=2) if row and row[0].value}
        self.assertIn("导出时间", notes)
        self.assertIn("站点时区", notes)
        self.assertEqual(notes["每表行数上限"], str(data_export.MAX_EXPORT_ROWS))
        self.assertEqual(notes["单元格长度上限"], str(data_export.MAX_CELL_LENGTH))
        self.assertIn("Calibre 自定义列", notes)
        self.assertEqual(notes["书籍元数据 行数"], str(workbook["书籍元数据"].max_row - 1))

    def test_csv_export_zip_has_one_bom_csv_per_table(self):
        _response, archive = self._csv_zip()
        names = set(archive.namelist())
        expected = {"%s.csv" % name for name in all_table_names()}
        self.assertEqual(names, expected)
        expected_columns = dict(export_columns())
        expected_columns[NOTES_TABLE] = ["项目", "内容"]
        for name in names:
            raw = archive.read(name)
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "%s 缺少 UTF-8 BOM" % name)
            table_name = name[: -len(".csv")]
            header = raw.decode("utf-8-sig").splitlines()[0]
            self.assertEqual(header.split(","), expected_columns[table_name])
        book_header = archive.read("书籍元数据.csv").decode("utf-8-sig").splitlines()[0]
        for column in ("scope", "collector_id", "publisher", "pubdate", "isbn", "comments"):
            self.assertIn(column, book_header.split(","))
        user_text = archive.read("用户.csv").decode("utf-8-sig")
        self.assertEqual(user_text.splitlines()[0], ",".join(expected_columns["用户"]))
        self.assertIn("username", user_text.splitlines()[0].split(","))
        self.assertIn("update_time", user_text.splitlines()[0].split(","))

    def test_export_excludes_sensitive_columns(self):
        _response, workbook = self._xlsx()
        headers = []
        for sheet_name in workbook.sheetnames:
            headers.extend(str(cell.value or "") for cell in workbook[sheet_name][1])
        _csv_response, archive = self._csv_zip()
        for name in archive.namelist():
            header = archive.read(name).decode("utf-8-sig").splitlines()[0]
            headers.extend(header.split(","))
        for header in headers:
            lowered = header.lower()
            for marker in SENSITIVE_COLUMN_MARKERS:
                self.assertNotIn(marker, lowered, header)
        for secret in ("password", "salt", "session_version", "share_token", "api_key"):
            self.assertNotIn(secret, [header.lower() for header in headers])

    def test_empty_library_returns_200_with_header_only_tables(self):
        from openpyxl import load_workbook

        empty = data_export.collect_export_data(None, None)
        with mock.patch.object(admin_export, "_collect_in_thread", return_value=empty):
            response = self.fetch("/api/admin/export?format=xlsx")
        self.assertEqual(response.code, 200)
        workbook = load_workbook(io.BytesIO(response.body))
        self.assertEqual(workbook.sheetnames, [name[:31] for name in all_table_names()])
        for sheet_name in workbook.sheetnames:
            self.assertGreaterEqual(workbook[sheet_name].max_row, 1)
            self.assertGreaterEqual(workbook[sheet_name].max_column, 1)
        for table_name in ("书籍元数据", "用户", "阅读状态", "批注与书评", "书单", "书单条目"):
            self.assertEqual(workbook[table_name].max_row, 1)

    def test_concurrent_export_is_rejected_and_lock_released(self):
        self.assertTrue(try_acquire_export())
        try:
            d = self.json("/api/admin/export?format=xlsx")
        finally:
            release_export()
        self.assertEqual(d["err"], "export.busy")
        # 释放后可以再次导出。
        response = self.fetch("/api/admin/export?format=xlsx")
        self.assertEqual(response.code, 200)
        self.assertTrue(response.body.startswith(b"PK"))

    def test_collect_failure_returns_structured_error_and_releases_lock(self):
        with mock.patch.object(admin_export, "_collect_in_thread", side_effect=RuntimeError("boom")):
            response = self.fetch("/api/admin/export?format=xlsx")
        self.assertEqual(response.code, 200)
        self.assertIn("application/json", response.headers.get("Content-Type", ""))
        self.assertFalse(response.body.startswith(b"PK"))
        body = json.loads(response.body)
        self.assertEqual(body["err"], "export.failed")
        self.assertTrue(body.get("msg"))
        self.assertTrue(try_acquire_export())
        release_export()

    def test_render_failure_returns_structured_error_and_releases_lock(self):
        with mock.patch.object(admin_export, "render_export", side_effect=RuntimeError("boom")):
            response = self.fetch("/api/admin/export?format=csv")
        self.assertEqual(response.code, 200)
        self.assertIn("application/json", response.headers.get("Content-Type", ""))
        body = json.loads(response.body)
        self.assertEqual(body["err"], "export.failed")
        self.assertTrue(try_acquire_export())
        release_export()

    def test_collect_and_render_run_off_the_event_loop_thread(self):
        main_ident = threading.get_ident()
        seen = {"handler": None, "collect": [], "render": [], "acquire": 0}
        original_acquire = data_export.try_acquire_export
        original_collect = admin_export._collect_in_thread
        original_render = admin_export.render_export

        def acquire_wrapper():
            seen["handler"] = threading.get_ident()
            seen["acquire"] += 1
            return original_acquire()

        def collect_wrapper(settings, db):
            seen["collect"].append(threading.get_ident())
            return original_collect(settings, db)

        def render_wrapper(fmt, data, columns):
            seen["render"].append(threading.get_ident())
            return original_render(fmt, data, columns)

        with (
            mock.patch.object(admin_export, "try_acquire_export", side_effect=acquire_wrapper),
            mock.patch.object(admin_export, "_collect_in_thread", side_effect=collect_wrapper),
            mock.patch.object(admin_export, "render_export", side_effect=render_wrapper),
        ):
            response = self.fetch("/api/admin/export?format=xlsx")
        self.assertEqual(response.code, 200)
        self.assertEqual(len(seen["collect"]), 1)
        self.assertEqual(len(seen["render"]), 1)
        self.assertEqual(seen["acquire"], 1)
        self.assertNotEqual(seen["collect"][0], seen["handler"])
        self.assertNotEqual(seen["render"][0], seen["handler"])
        # 事件循环线程即测试主线程（AsyncHTTPTestCase 在当前线程跑 IOLoop）。
        if seen["handler"] == main_ident:
            self.assertNotEqual(seen["collect"][0], main_ident)
            self.assertNotEqual(seen["render"][0], main_ident)


if __name__ == "__main__":
    unittest.main()
